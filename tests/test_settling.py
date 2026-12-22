"""The council settles: late rounds count only plan-changing points; slow roles get more time."""

from backend.audition import slow_models
from backend.council_config import StopRule, diversity_warnings, load_config
from backend.engine import prompts
from backend.engine.audition import Entry
from backend.engine.loop import check_exhausted
from backend.engine.novelty import apply_decisions
from backend.engine.schemas import NoveltyDecision, Point, RoundRecord


def test_severity_bar_rises_in_late_rounds():
    rule = StopRule()
    assert [rule.severity_for(n) for n in (1, 2, 3, 4, 6)] == ["medium", "medium", "medium", "high", "high"]
    assert StopRule(late_min_severity=None).severity_for(9) == "medium"
    # the late bar never lowers a stricter base bar
    assert StopRule(min_severity="high", late_min_severity="medium").severity_for(5) == "high"
    assert StopRule(late_from_round=2).is_late(2) and not StopRule().is_late(3)


def _round_with(c, number, severities):
    s = c.session
    rnd = RoundRecord(number=number, proposal_version=number, status="complete")
    decisions = {}
    for i, sev in enumerate(severities):
        pid = f"P{number}{i:02d}"
        s.points[pid] = Point(id=pid, round=number, seat_id="skeptic", claim=f"claim {pid}", severity=sev)
        rnd.candidate_ids.append(pid)
        decisions[pid] = NoveltyDecision(point_id=pid, verdict="new", method="llm", reason="new")
    apply_decisions(c, rnd, decisions)
    s.rounds.append(rnd)
    return rnd


def test_late_rounds_count_only_high_points_and_the_council_can_stop(make_ctx):
    c = make_ctx("lean")
    r3 = _round_with(c, 3, ["medium", "low"])
    assert (r3.min_severity, r3.new_medium_plus) == ("medium", 1)
    r4 = _round_with(c, 4, ["medium", "medium", "low"])
    r5 = _round_with(c, 5, ["medium"])
    assert (r4.min_severity, r4.new_medium_plus) == ("high", 0)
    assert r5.new_medium_plus == 0
    done, why = check_exhausted(c.session, 2, "medium", 2)
    assert done, why
    assert "rounds 4-5 produced 0 new points of severity >= high" in why

    r6 = _round_with(c, 6, ["high"])
    assert r6.new_medium_plus == 1
    done, why = check_exhausted(c.session, 2, "medium", 2)
    assert not done and "severity >= high" in why


def test_prompts_define_severity_and_narrow_late_rounds(make_ctx):
    c = make_ctx("lean")
    s = c.session
    early = prompts.critique(s, 2, "role")[1]["content"]
    late = prompts.critique(s, 4, "role", late=True)[1]["content"]
    assert prompts.SEVERITY_SCALE in early and prompts.SEVERITY_SCALE in late
    assert prompts.LATE_ROUND not in early and prompts.LATE_ROUND in late
    assert prompts.LATE_ROUND in prompts.review(s, 4, "role", [], late=True)[1]["content"]
    syn_early = prompts.synthesis(s, 2, "", "")[1]["content"]
    syn_late = prompts.synthesis(s, 4, "", "", plan_lock=["P009"])[1]["content"]
    assert "Build notes" in syn_early and "PLAN LOCK" not in syn_early
    assert "PLAN LOCK" in syn_late and "P009" in syn_late


async def test_late_flag_reaches_the_models(make_ctx):
    from backend.engine.critique import run_framing
    from backend.engine.round import new_round, run_round

    c = make_ctx("lean")
    c.cfg.stop.late_from_round = 2
    await run_framing(c)
    await run_round(c, new_round(c))
    await run_round(c, new_round(c))
    by_round = {}
    for req in c.mock.requests:
        if req.meta.get("stage") in ("critique", "review", "synthesis"):
            by_round.setdefault(req.meta["round"], []).append(req.messages[-1]["content"])
    assert not any("This is a late round" in m for m in by_round[1])
    assert any(prompts.LATE_ROUND in m for m in by_round[2])
    assert c.session.rounds[1].min_severity == "high"


async def test_role_timeout_overrides_the_default(make_ctx):
    c = make_ctx("lean")
    c.cfg.chairman.timeout_s = 300
    from backend.engine.critique import run_framing
    await run_framing(c)
    chair = [r for r in c.mock.requests if r.meta.get("seat") == "chairman"]
    assert chair and all(r.timeout_s == 300 for r in chair)
    seat = c.cfg.active_seats()[0]
    assert seat.timeout_s is None  # seats keep budgets.call_timeout_s


def test_configs_give_the_chairman_more_time_and_drop_slow_seats():
    assert load_config("council").chairman.timeout_s == 300
    assert load_config("paid").chairman.timeout_s == 300  # inherited through extends
    aud = load_config("audited")
    assert aud.chairman.model == "nvidia/nemotron-3-ultra-550b-a55b"
    assert aud.chairman.backup_model == "qwen/qwen4-max"
    seats = aud.active_seats()
    assert all(s.model != "qwen/qwen4-max" and s.backup_model != "qwen/qwen4-max" for s in seats)
    assert aud.stop.late_min_severity == "high" and aud.stop.late_from_round == 4
    assert not diversity_warnings(aud)


def test_audition_flags_slow_models():
    def e(model, ms):
        return Entry(task="skeptic", model=model, family=model.split("/")[0], ok=True, latency_ms=ms)
    results = {"skeptic": [e("qwen/qwen4-max", 81_000), e("qwen/qwen4-max", 130_000), e("qwen/qwen4-max", 70_000),
                           e("z-ai/glm-5.3", 10_000)]}
    assert slow_models(results) == {"qwen/qwen4-max": 81.0}
