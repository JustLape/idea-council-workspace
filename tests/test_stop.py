"""The exhaustion stop condition, table-driven on hand-built sessions."""

from backend.council_config import StopRule
from backend.engine import prompts
from backend.engine.loop import blocking_points, check_exhausted
from backend.engine.schemas import ChallengeRecord, JudgmentRecord, Point, RoundRecord, Session
from backend.report import render_report


def _session(rounds: list[tuple[int, str]], points: list[dict] | None = None) -> Session:
    s = Session(id="t", config_id="lean", idea_original="x")
    s.rounds = [RoundRecord(number=i + 1, proposal_version=1, status=st, new_medium_plus=n)
                for i, (n, st) in enumerate(rounds)]
    for i, kw in enumerate(points or [], 1):
        base = dict(id=f"P{i:03d}", round=1, seat_id="s", claim="c", novelty="new")
        s.points[base["id"]] = Point(**{**base, **kw})
    return s


def ex(s):
    return check_exhausted(s, StopRule(), max_attempts=2)


def test_two_quiet_rounds_and_nothing_open_is_exhausted():
    done, why = ex(_session([(5, "complete"), (0, "complete"), (0, "complete")]))
    assert done and "rounds 2-3 produced 0 new points" in why


def test_one_quiet_round_is_not_enough():
    done, why = ex(_session([(5, "complete"), (0, "complete")]))
    assert not done and "round 1 still produced 5" in why


def test_loud_last_round_blocks():
    done, why = ex(_session([(5, "complete"), (0, "complete"), (1, "complete")]))
    assert not done and "round 3" in why


def test_partial_round_breaks_the_chain():
    done, _ = ex(_session([(5, "complete"), (0, "partial"), (0, "complete")]))
    assert not done


def test_open_high_point_blocks_until_attempts_used():
    s = _session([(5, "complete"), (0, "complete"), (0, "complete")],
                 [dict(severity="high", status="open", evidence_attempts=1)])
    done, why = ex(s)
    assert not done and "P001" in why
    s.points["P001"].evidence_attempts = 2  # attempts exhausted -> reported, not blocking
    assert ex(s)[0]


def test_unresolved_needing_real_world_data_does_not_block():
    s = _session([(3, "complete"), (0, "complete"), (0, "complete")],
                 [dict(severity="fatal", status="unresolved", needs_real_world_data=True, evidence_attempts=1)])
    done, why = ex(s)
    assert done and "need real-world data (P001)" in why


def test_unresolved_settleable_blocks():
    s = _session([(3, "complete"), (0, "complete"), (0, "complete")],
                 [dict(severity="high", status="unresolved", settleable_by_desk_research=True, evidence_attempts=1)])
    assert not ex(s)[0]
    assert [p.id for p in blocking_points(s, 2)] == ["P001"]


def test_low_and_duplicate_points_never_block():
    s = _session([(3, "complete"), (0, "complete"), (0, "complete")],
                 [dict(severity="low", status="open"), dict(severity="fatal", status="open", novelty="duplicate")])
    assert ex(s)[0]


# ------------------------------------------------- late rounds: only confirmed points count


def _late(*rounds: dict) -> Session:
    """Rounds 1-3 are loud; each dict is a later round: {point id: (severity, ruling or None)}.
    A ruling of None = never challenged; "failed" = challenged, but the researcher gave no verdict."""
    s = _session([(5, "complete")] * 3)
    for n, pts in enumerate(rounds, 4):
        r = RoundRecord(number=n, proposal_version=1, status="complete", min_severity="high")
        for pid, (sev, ruling) in pts.items():
            status = ruling if ruling not in (None, "failed") else "open"
            s.points[pid] = Point(id=pid, round=n, seat_id="s", claim="c", novelty="new", severity=sev, status=status,
                                  evidence_attempts=int(ruling is not None))
            r.new_point_ids.append(pid)
            r.new_medium_plus += sev in ("high", "fatal")
            if ruling:
                r.challenges.append(ChallengeRecord(point_id=pid, challenger_seat="x"))
            if ruling and ruling != "failed":
                r.judgments.append(JudgmentRecord(point_id=pid, label="Y01", verdict=ruling))
        s.rounds.append(r)
    return s


def test_late_rounds_with_only_refuted_points_are_quiet_and_name_what_was_not_checked():
    s = _late({"P401": ("high", "refuted"), "P402": ("high", None)}, {"P501": ("fatal", "unresolved")})
    done, why = ex(s)
    assert done, why
    assert "rounds 4-5 raised 3 new point(s) of severity >= high, but the evidence pass confirmed none" in why
    assert "2 tested: 1 refuted, 1 unresolved" in why
    assert "1 high/fatal point(s) were NOT checked, so they may still be right: P402" in why
    report = render_report(s)
    assert "**Not checked** (1)" in report and "**P402**" in report.split("**Not checked**")[1]


def test_a_confirmed_serious_point_keeps_the_council_going():
    done, why = ex(_late({"P401": ("high", "refuted")}, {"P501": ("high", "confirmed")}))
    assert not done and "confirmed P501" in why
    # a confirmed medium point is below the late bar
    assert ex(_late({"P401": ("high", "refuted")}, {"P501": ("medium", "confirmed")}))[0]


def test_missing_rulings_never_make_a_late_round_quiet():
    done, why = ex(_late({"P401": ("high", "refuted")}, {"P501": ("high", "refuted"), "P502": ("high", "failed")}))
    assert not done and "gave no ruling on P502" in why
    done, why = ex(_late({"P401": ("high", "refuted")}, {"P501": ("high", None)}))
    assert not done and "none of them was checked" in why


def test_rounds_three_and_four_can_be_the_quiet_pair():
    s = _late({"P401": ("high", "refuted")})
    s.rounds[2].new_medium_plus = 0
    assert ex(s)[0]
    s.rounds[2].new_medium_plus = 1  # early rounds keep the old rule
    done, why = ex(s)
    assert not done and "round 3 still produced 1" in why


def test_an_unresolved_point_that_research_could_settle_still_blocks():
    s = _late({"P401": ("high", "refuted")}, {"P501": ("high", "unresolved")})
    s.points["P501"].settleable_by_desk_research = True
    done, why = ex(s)
    assert not done and "P501" in why


def test_the_researcher_judges_the_proposal_as_written():
    """The stop rule trusts 'confirmed', so a true but fixable objection must not be ruled refuted."""
    text = prompts.judge(_session([]), 4, [("Y01", Point(id="P001", round=4, seat_id="s", claim="c"), "fix it")], False)[1]["content"]
    assert prompts.RULINGS in text and "the challenge wins" not in text
    assert "confirmed when the challenge offers a good fix" in prompts.RULINGS
