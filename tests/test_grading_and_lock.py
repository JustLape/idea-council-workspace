"""Independent severity grading, and the plan lock in late rounds."""

from typing import get_args

import pytest

from backend.engine import prompts
from backend.engine.critique import run_framing
from backend.engine.novelty import CHANGE_SEVERITY, run_novelty
from backend.engine.round import new_round, run_round
from backend.engine.schemas import ChangeKind, JudgmentRecord, NoveltyJudgment, Point, RoundRecord, SynthesisOut, UserInput
from backend.engine.synthesis import apply_synthesis, plan_unlockers
from backend.llm.mock import MockLLM
from backend.report import render_report

CLAIMS = {"P001": ("Knurling on the bar is not recorded", "high"),
          "P002": ("Coaches need capacity per park rather than single bars", "high"),
          "P003": ("Gate opening times differ on public holidays", "medium")}


async def _graded(make_ctx, grades, **mock_kw):
    c = make_ctx(mock=MockLLM(grades=grades, **mock_kw))
    await run_framing(c)
    rnd = new_round(c)
    rnd.number = 4  # a late round: the bar is high
    for pid, (claim, sev) in CLAIMS.items():
        c.session.points[pid] = Point(id=pid, round=4, seat_id="skeptic", claim=claim, severity=sev, evidence="x")
        rnd.candidate_ids.append(pid)
    await run_novelty(c, rnd)
    return c, rnd


async def test_the_lower_grade_counts_and_is_shown(make_ctx):
    c, rnd = await _graded(make_ctx, {"Knurling": "low", "Gate": "fatal"})
    pts = c.session.points
    assert (pts["P001"].severity, pts["P001"].claimed_severity) == ("low", "high")
    assert (pts["P002"].severity, pts["P002"].claimed_severity) == ("high", None)
    assert pts["P003"].severity == "medium"  # a grader cannot raise a point
    assert (rnd.min_severity, rnd.new_medium_plus) == ("high", 1)
    assert any("lowered the severity of 1 of 3" in n and "P001 high -> low" in n for n in rnd.notes)
    assert "severity **low** (critic said high)" in render_report(c.session)


async def test_grader_does_not_see_the_critics_severity(make_ctx):
    c, _ = await _graded(make_ctx, {})
    text = next(r for r in c.mock.requests if r.meta["stage"] == "novelty").messages[-1]["content"]
    listing = text.split("CANDIDATE POINTS\n")[1].split("\n\nTASK")[0]
    assert "Knurling" in listing and "[risk]" in listing
    assert not any(word in listing for word in ("/high", "/medium", "/low", "/fatal"))
    assert prompts.CHANGE_KINDS in text and "CURRENT PROPOSAL" in text


async def test_missing_grades_keep_the_critics_severity_and_say_so(make_ctx):
    c, rnd = await _graded(make_ctx, {"Knurling": None, "Coaches": "no idea"})
    assert c.session.points["P001"].severity == "high" and rnd.new_medium_plus == 2
    assert any("No independent severity grade for P001, P002;" in n for n in rnd.notes)
    c, rnd = await _graded(make_ctx, {}, fail_plan={("novelty", "researcher", 4): ["auth"]})
    assert rnd.new_medium_plus == 2  # a failed grader never makes a round look quiet
    assert any("No independent severity grade" in n for n in rnd.notes)


def test_grade_parsing():
    def kind(**kw):
        return NoveltyJudgment(label="N01", verdict="new", **kw).change_kind
    assert kind(change_kind="Core plan") == "core_plan" and kind(change_kind="target-user") == "target_user"
    assert kind(change_kind="?") is None and kind(change_kind=None) is None and kind() is None
    assert set(CHANGE_SEVERITY) == set(get_args(ChangeKind))  # every kind has a grade
    assert all(f"- {k}: " in prompts.CHANGE_KINDS for k in CHANGE_SEVERITY)  # and is explained to the judge


def _late(c, *judged):
    """A round-4 record with (severity, verdict) evidence rulings."""
    rnd = RoundRecord(number=4, proposal_version=1)
    for i, (sev, verdict) in enumerate(judged, 1):
        pid = f"P{i:03d}"
        c.session.points[pid] = Point(id=pid, round=4, seat_id="skeptic", claim=pid, severity=sev, status=verdict)
        rnd.judgments.append(JudgmentRecord(point_id=pid, label="Y01", verdict=verdict))
    c.session.rounds.append(rnd)
    return rnd


def _syn(text, **kw):
    return SynthesisOut(verdict="pivot", revised_proposal=text, **kw)


async def test_only_confirmed_serious_points_unlock_the_plan(make_ctx):
    c = make_ctx()
    rnd = _late(c, ("high", "confirmed"), ("high", "refuted"), ("fatal", "unresolved"), ("medium", "confirmed"))
    assert plan_unlockers(c, rnd) == ["P001"]
    rnd.number = 3
    assert plan_unlockers(c, rnd) is None  # early rounds are free


@pytest.mark.parametrize("ui, unlocks", [
    (dict(after_round=3, facts=["I live in Vilnius"]), True),
    (dict(after_round=3, answers=[{"question": "Where?", "answer": "Vilnius"}]), True),
    (dict(after_round=3, proposal_decision="reject"), True),
    (dict(after_round=3, proposal_decision="accept", answers=[{"question": "Where?", "answer": " "}]), False),
    (dict(after_round=1, facts=["old news"]), False),
])
async def test_new_author_input_unlocks_the_plan(make_ctx, ui, unlocks):
    c = make_ctx()
    rnd = _late(c)
    c.session.user_inputs.append(UserInput(**ui))
    assert bool(plan_unlockers(c, rnd)) is unlocks


async def test_a_failed_chairman_leaves_the_point_for_the_next_round(make_ctx):
    c = make_ctx()
    _late(c, ("high", "confirmed"))  # round 4 got no synthesis
    r5 = RoundRecord(number=5, proposal_version=1)
    c.session.rounds.append(r5)
    assert plan_unlockers(c, r5) == ["P001"]
    c.session.rounds[0].synthesis = _syn("done")
    assert plan_unlockers(c, r5) == []


async def test_locked_plan_survives_a_rewrite(make_ctx):
    c = make_ctx()
    await run_framing(c)
    before = c.session.current_proposal()
    rnd = _late(c)
    rnd.plan_lock = plan_unlockers(c, rnd)
    apply_synthesis(c, rnd, _syn("Now with Google sign-in", change_summary=["sign-in"], new_assumptions=["new one"]))
    assert c.session.current_proposal() is before
    assert rnd.synthesis.revised_proposal == before.text and rnd.synthesis.change_summary == []
    assert not any(i.text == "new one" for i in c.session.ledger.items)
    assert any("Plan locked" in n and "rewrite was discarded" in n for n in rnd.notes)
    # obeying the lock is not reported as a rewrite
    rnd.notes.clear()
    apply_synthesis(c, rnd, _syn('"UNCHANGED".'))
    assert c.session.current_proposal() is before
    assert "Plan locked" in rnd.notes[0] and "discarded" not in rnd.notes[0]


async def test_unlocked_plan_is_revised_and_unchanged_is_never_stored_as_a_proposal(make_ctx):
    c = make_ctx()
    await run_framing(c)
    rnd = _late(c, ("high", "confirmed"))
    rnd.plan_lock = plan_unlockers(c, rnd)
    apply_synthesis(c, rnd, _syn("Map parks, not single bars", change_summary=["P001: parks"]))
    assert c.session.current_proposal().text == "Map parks, not single bars"
    apply_synthesis(c, rnd, _syn("UNCHANGED"))
    assert c.session.current_proposal().text == "Map parks, not single bars"


async def test_the_lock_works_in_a_full_round(make_ctx):
    c = make_ctx()
    c.cfg.stop.late_from_round = 3
    await run_framing(c)
    for _ in range(3):
        await run_round(c, new_round(c))
    r3 = c.session.rounds[2]
    confirmed = [j.point_id for j in r3.judgments if j.verdict == "confirmed"]
    assert c.session.rounds[1].plan_lock is None and r3.plan_lock is not None
    prompt = [r for r in c.mock.requests if r.meta["stage"] == "synthesis"][-1].messages[-1]["content"]
    assert "PLAN LOCK" in prompt
    revised = any(p.round_created == 3 for p in c.session.proposals)
    assert revised == bool(r3.plan_lock)
    assert set(r3.plan_lock) <= set(confirmed)
