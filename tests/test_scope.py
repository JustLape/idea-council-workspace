"""The council stays on the author's idea: drifted revisions are dropped and become a question."""

import pytest
from pydantic import ValidationError

from backend.engine import prompts
from backend.engine.critique import run_framing
from backend.engine.loop import Runner, apply_user_input
from backend.engine.round import new_round, run_round
from backend.engine.schemas import (
    Direction, JudgmentRecord, Point, Proposal, RoundRecord, ScopeOut, Session, SynthesisOut, UserInput,
)
from backend.engine.scope import direction_question
from backend.engine.synthesis import plan_unlockers
from backend.llm.limits import BudgetExceeded
from backend.llm.mock import MockLLM


async def _round_one(make_ctx, **mock_kw):
    c = make_ctx(mock=MockLLM(**mock_kw))
    await run_framing(c)
    return c, await run_round(c, new_round(c))


def _prompts(c, stage, rnd):
    return [r.messages[-1]["content"] for r in c.mock.requests if r.meta["stage"] == stage and r.meta["round"] == rnd]


async def test_a_revision_that_is_another_business_is_not_adopted(make_ctx):
    c, rnd = await _round_one(make_ctx, drift={1: "different_user"})
    s = c.session
    dropped = s.proposals[-1]
    assert s.current_proposal().version == 1
    assert (dropped.version, dropped.decision, dropped.scope_note) == (2, "rejected", "It now sells adverts to gyms.")
    assert any("v2 was not adopted" in n and "different user" in n and "stays at v1" in n for n in rnd.notes)
    assert not any(i.text == "One city can be seeded by hand" for i in s.ledger.items)  # the dropped plan's assumption
    assert "An advertising network for gyms" in s.open_questions[0] and len(s.open_questions) <= 5

    # the next round works on the author's idea again, and the chairman knows why its revision was dropped
    r2 = await run_round(c, new_round(c))
    assert r2.proposal_version == 1
    syn = _prompts(c, "synthesis", 2)[0]
    assert "Your last revision (v2) was dropped" in syn and "It now sells adverts to gyms." in syn
    assert s.current_proposal().version == 3  # this one is the author's idea again


async def test_a_smaller_version_of_the_idea_is_adopted(make_ctx):
    c, rnd = await _round_one(make_ctx)
    assert rnd.scope.scope == "same_idea" and rnd.scope_call["status"] == "ok"
    assert (c.session.current_proposal().version, c.session.proposals[-1].scope_note) == (2, "")
    assert not any("adopted" in n or "Nobody checked" in n for n in rnd.notes)
    (asked,) = _prompts(c, "synthesis", 1)
    assert "You may not turn it into another product" in asked and "nor add one beside it as a second track" in asked


async def test_the_check_always_compares_with_the_authors_own_words(make_ctx):
    c, _ = await _round_one(make_ctx)
    s = c.session
    apply_user_input(s, UserInput(after_round=1, facts=["I only care about parks in Vilnius"]))
    await run_round(c, new_round(c))
    v1, v2, v3 = (p.text for p in s.proposals)
    text = _prompts(c, "scope", 2)[0]
    assert v1 in text and v3 in text and v2 not in text and "parks in Vilnius" in text
    # from the second version on, every seat sees the author's idea next to the current proposal
    assert not any("THE AUTHOR'S IDEA" in p for p in _prompts(c, "critique", 1))
    assert all(f"THE AUTHOR'S IDEA (v1)\n{v1}" in p for p in _prompts(c, "critique", 2) + _prompts(c, "synthesis", 2))


async def test_a_failed_check_is_said_and_keeps_the_revision(make_ctx):
    c, rnd = await _round_one(make_ctx, fail_plan={("scope", "researcher", 1): ["auth"]})
    assert rnd.scope is None and c.session.current_proposal().version == 2
    assert any("Nobody checked whether v2 is still your idea: the scope check failed" in n for n in rnd.notes)


async def test_a_full_budget_during_the_check_does_not_lose_the_chairmans_answer(make_ctx):
    class LastCall(MockLLM):
        async def complete(self, req):
            if req.meta["stage"] == "synthesis":
                c.cfg.budgets.max_calls_per_session = c.gw.session_calls
            return await super().complete(req)

    c = make_ctx(mock=LastCall())
    await run_framing(c)
    rnd = new_round(c)
    with pytest.raises(BudgetExceeded):
        await run_round(c, rnd)
    assert rnd.synthesis.verdict == "pivot" and c.session.current_proposal().version == 2
    assert any("the scope check did not run" in n for n in rnd.notes)


async def test_no_check_is_paid_for_when_the_plan_stays(make_ctx):
    c = make_ctx()
    c.cfg.stop.late_from_round = 1
    await run_framing(c)
    rnd = new_round(c)
    c.cfg.budgets.max_challenges_per_round = 0  # nothing can be confirmed, so the plan is locked
    await run_round(c, rnd)
    assert rnd.plan_lock == [] and rnd.synthesis and not _prompts(c, "scope", 1)
    assert not any("Nobody checked" in n for n in rnd.notes)


def test_points_behind_a_dropped_revision_still_unlock_the_plan(make_ctx):
    c = make_ctx()
    s = c.session
    s.points["P001"] = Point(id="P001", round=4, seat_id="s", claim="c", severity="high", status="confirmed")
    r4 = RoundRecord(number=4, proposal_version=1, synthesis=SynthesisOut(verdict="pivot", revised_proposal="x"),
                     judgments=[JudgmentRecord(point_id="P001", label="Y01", verdict="confirmed")])
    r5 = RoundRecord(number=5, proposal_version=1)
    s.rounds = [r4, r5]
    assert plan_unlockers(c, r5) == []  # answered by round 4's revision
    r4.scope = ScopeOut(scope="different_product")
    assert plan_unlockers(c, r5) == ["P001"]
    s.proposals = [Proposal(version=1, text="v1", round_created=0),
                   Proposal(version=2, text="v2", round_created=4, decision="rejected", scope_note="Now a shop.")]
    assert "was dropped" in prompts.synthesis(s, 5, "", "", plan_lock=["P001"])[1]["content"]
    assert "was dropped" not in prompts.synthesis(s, 5, "", "", plan_lock=[])[1]["content"]  # nothing to rewrite
    s.user_inputs.append(UserInput(after_round=4, facts=["I do want the shop"]))
    assert "was dropped" not in prompts.synthesis(s, 5, "", "", plan_lock=["P001"])[1]["content"]


def _s(*rounds):
    s = Session(id="t", config_id="lean", idea_original="x")
    for n, (version, verdict, idea) in enumerate(rounds, 1):
        syn = SynthesisOut(verdict=verdict, idea_verdict=idea, idea_rationale=f"idea r{n}", verdict_rationale=f"plan r{n}",
                           revised_proposal="p") if verdict else None
        s.rounds.append(RoundRecord(number=n, proposal_version=version, synthesis=syn))
    return s


def test_the_idea_keeps_its_own_verdict():
    def got(*rounds):
        v = _s(*rounds).idea_verdict
        return v and (v.verdict, v.round, v.rationale)

    assert got() is None and got((1, None, None)) is None
    assert got((1, "pivot", "kill")) == ("pivot", 1, "plan r1")  # round 1 judges the idea itself
    # the council's own version is killed later: that says nothing about the author's idea
    assert got((1, "pivot", None), (2, "pivot", None), (6, "kill", None)) == ("pivot", 1, "plan r1")
    assert got((1, "pivot", None), (2, "kill", "pursue")) == ("pursue", 2, "idea r2")
    assert got((1, "pivot", None), (2, "kill", "pursue"), (1, "kill", None)) == ("kill", 3, "plan r3")
    assert Session.model_validate_json(_s((1, "pivot", None)).model_dump_json()).idea_verdict.verdict == "pivot"


def test_other_directions_become_one_question_until_the_author_answers():
    s = _s((1, "pivot", None))
    assert direction_question(s) is None
    s.other_directions = [Direction(round=2, text="An advertising network that gyms pay for."),
                          Direction(round=1, text="A yearly safety inspection of outdoor bars, sold to city councils")]
    q = direction_question(s)
    assert "(1) An advertising network that gyms pay for; (2) A yearly safety inspection" in q
    s.user_inputs.append(UserInput(after_round=1, answers=[{"question": q, "answer": " "}]))
    assert direction_question(s) == q  # left empty is not an answer
    s.user_inputs.append(UserInput(after_round=1, answers=[{"question": q, "answer": "No, neither"}]))
    s.other_directions.insert(0, Direction(round=2, text="Safety inspection of outdoor bars that city councils pay for yearly"))
    assert direction_question(s) is None  # the same direction in other words is not asked again
    s.other_directions.insert(0, Direction(round=2, text="A printed guide book for tourists"))
    assert direction_question(s).endswith("also sees: A printed guide book for tourists.")


async def test_the_question_comes_first_and_five_is_the_limit(make_ctx):
    class Chatty(MockLLM):
        def _answer(self, stage, *a):
            out = super()._answer(stage, *a)
            return {**out, "questions_for_user": [f"Question {i}?" for i in range(5)]} if stage == "synthesis" else out

    c = make_ctx(mock=Chatty())
    await run_framing(c)
    await run_round(c, new_round(c))
    qs = c.session.open_questions
    assert len(qs) == 5 and "safety inspection" in qs[0] and qs[1:] == [f"Question {i}?" for i in range(4)]
    assert [(d.round, d.text[:8]) for d in c.session.other_directions] == [(1, "A yearly")]


async def test_a_full_run_that_keeps_drifting_ends_on_the_authors_idea(make_ctx):
    c = make_ctx(mock=MockLLM(drift=dict.fromkeys(range(1, 9), "different_product")))
    await Runner(c).run()
    s = c.session
    assert s.state == "exhausted" and s.current_proposal().version == 1
    assert {r.proposal_version for r in s.rounds} == {1}
    assert len(s.other_directions) == 2  # the same drift in every round is one direction


def test_parsing_of_verdicts_scopes_and_directions():
    def syn(**kw):
        return SynthesisOut(**{"verdict": "pivot", "revised_proposal": "p", **kw})

    assert syn(verdict="PIVOT, do not kill it").verdict == "pivot" and syn(verdict="Stop").verdict == "kill"
    with pytest.raises(ValidationError):  # never guessed: the gateway asks the model to repair it
        syn(verdict="maybe")
    assert syn(idea_verdict="maybe").idea_verdict is None and syn(idea_verdict="Pursue it").idea_verdict == "pursue"
    assert syn(other_directions="Sell it to cities, clubs, and schools").other_directions == ["Sell it to cities, clubs, and schools"]
    assert syn(other_directions=["None.", "", {"what": "A book", "for_whom": "tourists"}]).other_directions == ["A book - tourists"]
    assert syn(other_directions=None).other_directions == []
    assert ScopeOut(scope="Different user").scope == "different_user" and ScopeOut(scope="same-idea").scope == "same_idea"
    with pytest.raises(ValidationError):
        ScopeOut(scope="yes")
