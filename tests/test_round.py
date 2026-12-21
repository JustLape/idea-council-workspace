"""Phase 3: one full round (framing, critique, review, novelty, evidence, synthesis) on the mock."""

from backend.engine.critique import run_framing
from backend.engine.round import new_round, run_round
from backend.llm.mock import MockLLM


async def test_framing_builds_neutral_idea_and_ledger(make_ctx):
    c = make_ctx()
    await run_framing(c)
    s = c.session
    assert s.idea_neutral.startswith("A student proposes")
    assert [i.id for i in s.ledger.items] == ["C1", "C2", "A1", "A2"]
    assert s.proposals[0].version == 1


async def test_one_round_structure(make_ctx):
    c = make_ctx()
    await run_framing(c)
    rnd = await run_round(c, new_round(c))
    s = c.session
    assert rnd.status == "complete"
    seats = [x.id for x in c.cfg.active_seats()]
    assert set(rnd.critiques) == set(seats) and set(rnd.reviews) == set(seats)
    # every critique point has the required fields
    for pid in rnd.candidate_ids:
        p = s.points[pid]
        assert p.claim and p.severity in ("low", "medium", "high", "fatal") and 0 <= p.confidence <= 1
    # anonymous review labels map to this round's points
    assert set(rnd.labels.values()) <= set(rnd.candidate_ids)
    assert any(p.peer_score is not None for p in s.points.values())
    # high/fatal points were challenged by a different seat and judged
    assert rnd.challenges and all(ch.challenger_seat != s.points[ch.point_id].seat_id for ch in rnd.challenges)
    assert {j.verdict for j in rnd.judgments} <= {"confirmed", "refuted", "unresolved"}
    # synthesis produced v2 with a diff
    assert rnd.synthesis.verdict in ("kill", "pivot", "pursue")
    assert s.proposals[-1].version == 2 and s.proposals[-1].diff.startswith("--- v1")
    assert rnd.calls == c.gw.session_calls - 1  # minus the framing call


async def test_model_sources_are_never_trusted_as_verified(make_ctx):
    c = make_ctx()
    await run_framing(c)
    await run_round(c, new_round(c))
    for p in c.session.points.values():
        assert not any(src.verified for src in p.sources)
        if p.evidence_type == "source":
            assert p.verification == "unverified"


async def test_garbage_json_triggers_one_repair_call(make_ctx):
    mock = MockLLM(fail_plan={("critique", "skeptic", 1): ["garbage"]})
    c = make_ctx(mock=mock)
    await run_framing(c)
    rnd = await run_round(c, new_round(c))
    recs = [r for r in c.gw.records if r.seat == "skeptic" and r.stage == "critique"]
    assert [r.status for r in recs] == ["invalid_json", "repaired"]
    assert recs[1].json_repair == "llm"
    assert rnd.critiques["skeptic"].status == "ok"


async def test_failed_seat_is_visible_and_round_continues(make_ctx):
    c = make_ctx()
    seat = c.cfg.seat("target_user")
    mock = MockLLM(fail_models={m for m, _, _ in seat.chain()})  # every model it may use
    c = make_ctx(mock=mock)
    await run_framing(c)
    rnd = await run_round(c, new_round(c))
    assert rnd.critiques["target_user"].status == "failed"
    assert "server" in rnd.critiques["target_user"].error
    assert any(e["type"] == "role_failed" for e in c.events)
    assert rnd.status == "complete"


async def test_chairman_cannot_overrule_evidence_status(make_ctx):
    from backend.engine.schemas import SynthesisOut, TopRisk
    from backend.engine.synthesis import apply_synthesis
    from backend.engine.critique import run_critique

    c = make_ctx()
    await run_framing(c)
    rnd = new_round(c)
    await run_critique(c, rnd)
    pid = next(iter(c.session.points))
    c.session.points[pid].status = "refuted"
    out = SynthesisOut(verdict="pivot", confidence=0.5, verdict_rationale="x", strongest_case="y",
                       revised_proposal="z", top_risks=[TopRisk(label=pid, risk="r", status="confirmed")])
    apply_synthesis(c, rnd, out)
    assert rnd.synthesis.top_risks[0].status == "refuted"
    assert any("kept the evidence-pass ruling" in n for n in rnd.notes)
