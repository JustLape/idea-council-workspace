"""A flaw counts as confirmed only after another model has looked at its reason alone."""

import asyncio
from math import ceil
from typing import get_args

import pytest

from backend.council_config import estimate_round_calls, load_config
from backend.engine import prompts
from backend.engine.critique import run_framing
from backend.engine.evidence import run_evidence
from backend.engine.outputs import Ground
from backend.engine.round import new_round
from backend.engine.schemas import JudgmentRecord, Point
from backend.engine.second_look import TAKEN_BACK, taken_back
from backend.engine.synthesis import build_inputs, plan_unlockers
from backend.llm.limits import BudgetExceeded
from backend.llm.mock import MockLLM

WEEKS, CITY, OWNER = "The weeks add up to 14, not 8.", "The city will not pay for it.", "The plan names no owner for the bars."
GROUNDS = {CITY: "people_or_world", OWNER: "left_out"}


class Agrees(MockLLM):
    """A researcher who calls every objection a flaw; `cites` goes into its rulings, `found` is what the web search returned."""

    def __init__(self, cites=(), found=(), **kw):
        super().__init__(**{"grounds": GROUNDS, **kw})
        self.cites, self.found = list(cites), list(found)

    async def complete(self, req):
        reply = await super().complete(req)
        reply.annotations = self.found if req.meta["stage"] == "judge" else []
        return reply

    def _answer(self, stage, seat, rnd, text, req):
        if stage != "judge":
            return super()._answer(stage, seat, rnd, text, req)
        claims = {f"Objection {i}": why for i, why in enumerate((WEEKS, CITY, OWNER), 1)}
        return {"judgments": [
            {"label": line[1:line.index("]")], "finding": "flaw", "rationale": "The objection holds.", "sources": self.cites,
             "if_built_as_written": next(why for claim, why in claims.items() if line.endswith(claim))}
            for line in text.splitlines() if line.startswith("[Y")]}


async def _looked(make_ctx, points=(1, 2, 3), kind="risk", web=False, **kw):
    c = make_ctx(mock=Agrees(**kw), max_challenges_per_round=9)
    c.cfg.web_search.enabled = web
    await run_framing(c)
    rnd = new_round(c)
    for i in points:
        c.session.points[f"P{i:03}"] = Point(id=f"P{i:03}", round=1, seat_id="skeptic", claim=f"Objection {i}",
                                             severity="high", novelty="new", type=kind)
        rnd.new_point_ids.append(f"P{i:03}")
    await run_evidence(c, rnd)
    return c, rnd


def _request(c):
    return [r for r in c.mock.requests if r.meta["stage"] == "second_look"]


async def test_only_a_reason_that_stands_on_the_plan_or_a_rule_confirms(make_ctx):
    c, rnd = await _looked(make_ctx)
    p1, p2, p3 = (c.session.points[f"P00{i}"] for i in (1, 2, 3))
    assert (p1.status, p2.status, p3.status) == ("confirmed", "unresolved", "suggestion")
    assert [(j.finding, j.stands_on) for j in sorted(rnd.judgments, key=lambda j: j.point_id)] == [
        ("flaw", "plan"), ("undecided", "people_or_world"), ("missing_detail", "left_out")]
    assert p1.judgment.startswith(WEEKS)  # what fails is shown first
    assert p2.judgment.startswith("First ruled a flaw, but the reason is a guess") and p2.needs_real_world_data
    assert CITY in p2.judgment and OWNER in p3.judgment  # the author must see which guess to check
    assert p2.what_would_settle_it == p2.cheapest_test == "Put the two steps of the plan next to each other."
    assert p3.judgment.startswith("First ruled a flaw, but the plan only leaves this out")
    rnd.number = 4  # a late round: neither a guess nor a missing detail opens the locked plan
    assert plan_unlockers(c, rnd) == ["P001"]


async def test_the_second_model_gets_only_what_fails(make_ctx):
    c, rnd = await _looked(make_ctx)
    (req,) = _request(c)
    (msg,) = req.messages
    assert req.model == c.cfg.chairman.model != c.cfg.researcher.model
    assert all(why in msg["content"] for why in (WEEKS, CITY, OWNER))
    for hidden in ("Objection 1", "The objection holds.", "P001", "skeptic", "high", c.session.proposals[0].text, "CURRENT PROPOSAL"):
        assert hidden not in msg["content"]
    assert rnd.second_look_call["status"] == "ok"


async def test_the_chairman_learns_what_was_taken_back(make_ctx):
    c, rnd = await _looked(make_ctx)
    _, evidence = build_inputs(c, rnd)
    assert "P001 CONFIRMED" in evidence and "P002 UNRESOLVED" in evidence and "P003 MISSING DETAIL" in evidence
    assert evidence.count("second look: First ruled a flaw") == 2
    assert "UNRESOLVED or open ones are guesses" in prompts.synthesis(c.session, 1, "", evidence)[1]["content"]


@pytest.mark.parametrize("found, status", [([], "unresolved"), ([{"url": "https://city.example/budget/"}], "confirmed")])
async def test_only_a_page_the_web_search_returned_can_show_a_fact(make_ctx, found, status):
    cites = [{"url": "https://city.example/budget", "verified": True}]
    c, rnd = await _looked(make_ctx, points=[2], web=True, cites=cites, found=found)
    assert c.session.points["P002"].status == status
    assert [src.verified for src in rnd.judgments[0].sources] == [bool(found)]  # the evidence table shows it too


@pytest.mark.parametrize("found, looked_up", [([], False), ([{"url": "https://law.example/odbl"}], True)])
async def test_a_rule_that_nobody_looked_up_is_named(make_ctx, found, looked_up):
    c, _ = await _looked(make_ctx, points=[2], web=True, cites=["https://law.example/odbl"], found=found, grounds={"": "rule"})
    p = c.session.points["P002"]
    assert p.status == "confirmed" and ("a rule that nobody has looked up. To check it: Put the" in p.judgment) != looked_up


@pytest.mark.parametrize("kw, why", [(dict(fail_plan={("second_look", "chairman", 1): ["auth"] * 4}), "auth"),
                                     (dict(grounds={"": "no idea"}), "no usable answer")])
async def test_without_a_second_look_the_ruling_stands_and_the_round_says_so(make_ctx, kw, why):
    c, rnd = await _looked(make_ctx, **kw)
    assert {p.status for p in c.session.points.values()} == {"confirmed"}
    (note,) = [n for n in rnd.notes if n.startswith("No second look at P00")]
    assert why in note and "confirmed by one model only" in note
    assert c.session.failures == (1 if why == "auth" else 0)


@pytest.mark.parametrize("stop", [BudgetExceeded("session", "full"), asyncio.CancelledError()])
async def test_a_stop_during_the_second_look_does_not_lose_the_paid_rulings(make_ctx, stop):
    class Stops(Agrees):
        async def complete(self, req):
            if req.meta["stage"] == "second_look":
                raise stop
            return await super().complete(req)

    c = make_ctx(mock=Stops(), max_challenges_per_round=9)
    await run_framing(c)
    rnd = new_round(c)
    c.session.points["P001"] = Point(id="P001", round=1, seat_id="skeptic", claim="Objection 1", severity="high", novelty="new")
    rnd.new_point_ids.append("P001")
    with pytest.raises(type(stop)):
        await run_evidence(c, rnd)
    assert [j.verdict for j in rnd.judgments] == ["confirmed"] and c.session.points["P001"].status == "confirmed"
    assert any("No second look at P001 (the run stopped first)" in n for n in rnd.notes)


async def test_no_call_when_nothing_is_confirmed(make_ctx):
    c, rnd = await _looked(make_ctx, kind="alternative")  # another way is never a flaw, whatever the researcher says
    assert {p.status for p in c.session.points.values()} == {"suggestion"}
    assert c.session.points["P001"].judgment.startswith("Another way, not a failure")
    assert not _request(c) and rnd.second_look_call is None


def test_every_ground_is_explained_and_parsed_leniently():
    kinds = {k for a in get_args(Ground.model_fields["stands_on"].annotation) for k in get_args(a)}
    assert kinds == {"plan", "rule", *TAKEN_BACK} and all(f'\n- "{k}": ' in prompts.SECOND_LOOK for k in kinds)
    parsed = {"Plan": "plan", "left out": "left_out", "LEFT-OUT": "left_out", "people or world": "people_or_world",
              "people/world": "people_or_world", "world": "people_or_world", '"rule"': "rule",
              "plan | rule | left_out | people_or_world": None, "both": None, "": None}
    assert {v: Ground(label="Z01", stands_on=v).stands_on for v in parsed} == parsed
    assert prompts.SECOND_LOOK_EXAMPLE.index('"check"') < prompts.SECOND_LOOK_EXAMPLE.index('"stands_on"')


def test_it_counts_in_the_estimates_and_older_sessions_still_load():
    cfg = load_config("lean")
    cfg.budgets.max_challenges_per_round = 1  # so that the worst case has no more challenges than the expected one
    est = estimate_round_calls(cfg, False)
    assert est["breakdown"]["second_look"] == 1
    assert est["worst_case"] == est["expected"] * 2 + ceil(est["expected"] * 0.1) * (cfg.budgets.max_retries + 1)
    old = JudgmentRecord(point_id="P001", label="Y01", verdict="confirmed")
    assert (old.stands_on, taken_back(old)) == ("", "")
