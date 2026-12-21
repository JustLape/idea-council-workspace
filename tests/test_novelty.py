"""Novelty dedup: rephrasings are rejected, genuinely new points kept."""

from backend.engine.novelty import _resolve_chains, lexical_pass, similarity
from backend.engine.schemas import NoveltyDecision, Point


def _p(pid, claim, severity="medium", score=None, rnd=2):
    return Point(id=pid, round=rnd, seat_id="s", claim=claim, severity=severity, peer_score=score)


def test_similarity_rephrasing_vs_new():
    a = "Most outdoor pull-up bars are already mapped in OpenStreetMap, so the map adds little."
    b = "Again, most outdoor pull-up bars are already mapped in OpenStreetMap so the map adds little too."
    c = "Photo uploads create privacy problems because children appear in park photos."
    assert similarity(a, b) >= 0.8
    assert similarity(a, c) < 0.3


def test_lexical_pass_rejects_rephrasing_of_earlier_point():
    prior = [_p("P001", "Users will not keep bar locations up to date without moderators.", rnd=1)]
    cands = [_p("P010", "Users will not keep the bar locations up to date without any moderators."),
             _p("P011", "Ad revenue cannot cover map API costs at small scale.")]
    d = lexical_pass(cands, prior)
    assert d["P010"].verdict == "duplicate" and d["P010"].duplicate_of == "P001"
    assert "P011" not in d  # left for the LLM judge


def test_within_round_keeps_the_stronger_point():
    cands = [_p("P010", "Cold start leaves new cities with an empty map.", severity="medium", score=0.2),
             _p("P011", "Cold start leaves new cities with an empty map!", severity="high", score=0.9)]
    d = lexical_pass(cands, [])
    assert d["P010"].verdict == "duplicate" and d["P010"].duplicate_of == "P011"


def test_duplicate_cycle_is_broken():
    d = {"A": NoveltyDecision(point_id="A", verdict="duplicate", duplicate_of="B"),
         "B": NoveltyDecision(point_id="B", verdict="duplicate", duplicate_of="A")}
    _resolve_chains(d, {"A", "B"})
    assert sorted(x.verdict for x in d.values()) == ["duplicate", "new"]


async def test_llm_judge_and_fallback(make_ctx):
    from backend.engine.critique import run_framing
    from backend.engine.round import new_round, run_round
    from backend.llm.mock import MockLLM

    c = make_ctx()
    await run_framing(c)
    await run_round(c, new_round(c))
    r2 = await run_round(c, new_round(c))
    # round 2 rephrases every round-1 point: none of them may be accepted again
    for pid in r2.candidate_ids:
        p = c.session.points[pid]
        if p.claim.startswith("Again,"):
            assert p.novelty == "duplicate", p.claim
    assert r2.new_medium_plus == 0

    # if the judge fails, undecided points are accepted and the round says it was degraded
    c2 = make_ctx(mock=MockLLM(fail_plan={("novelty", "researcher", 1): ["auth"]}))
    await run_framing(c2)
    r = await run_round(c2, new_round(c2))
    assert any("Novelty judge failed" in n for n in r.notes)
