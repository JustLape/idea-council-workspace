"""The evidence pass confirms only what really fails; suggestions and missing details are kept apart."""

import json
import re
from typing import get_args

import pytest

from backend.engine import prompts
from backend.engine.critique import run_framing
from backend.engine.evidence import RULING, ruling, run_evidence, select_targets
from backend.engine.outputs import Finding
from backend.engine.round import new_round
from backend.engine.schemas import Judgment, JudgmentRecord, Point
from backend.engine.synthesis import build_inputs, plan_unlockers
from backend.llm.mock import MockLLM

FAILS = "The weeks add up to 14, not 8, so the student misses the semester."
CLAIMS = {
    "P001": ("The weeks do not add up", dict(finding="flaw", if_built_as_written=FAILS)),
    "P002": ("The proposal does not mention a licence", dict(finding="missing_detail", if_built_as_written="nothing")),
    "P003": ("QR stickers on the bars would be stronger", dict(finding="suggestion", if_built_as_written="nothing")),
    "P004": ("Pins are impossible without a paid map", dict(finding="false", if_built_as_written="nothing")),
    "P005": ("Google Maps already lists every bar", dict(finding="undecided", settleable_by_desk_research=True)),
    "P006": ("The city will refuse", dict(finding="undecided", what_would_settle_it="Ask the parks office")),
}


class Judge(MockLLM):
    """Rules on each claim the way CLAIMS (or `over`) says."""

    def __init__(self, over=None):
        super().__init__()
        self.by_claim = {claim: {**f, **(over or {}).get(pid, {})} for pid, (claim, f) in CLAIMS.items()}

    def _answer(self, stage, seat, rnd, text, req):
        if stage != "judge":
            return super()._answer(stage, seat, rnd, text, req)
        found = re.findall(r"^\[(Y\d+)\] Objection \(\w+\): (.+)$", text, re.M)
        return {"judgments": [{"label": lb, "rationale": "because", **self.by_claim[claim]} for lb, claim in found]}


async def _ruled(make_ctx, over=None, web=False):
    c = make_ctx(mock=Judge(over), max_challenges_per_round=9)
    c.cfg.web_search.enabled = web
    await run_framing(c)
    rnd = new_round(c)
    rnd.number = 4  # a late round: only confirmed points at the bar count
    for pid, (claim, _) in CLAIMS.items():
        c.session.points[pid] = Point(id=pid, round=4, seat_id="skeptic", claim=claim, severity="high", novelty="new")
        rnd.new_point_ids.append(pid)
    await run_evidence(c, rnd)
    return c, rnd


async def test_only_a_real_flaw_is_confirmed(make_ctx):
    c, rnd = await _ruled(make_ctx)
    pts = c.session.points
    assert {pid: p.status for pid, p in pts.items()} == {
        "P001": "confirmed", "P002": "suggestion", "P003": "suggestion", "P004": "refuted",
        "P005": "unresolved", "P006": "unresolved"}
    assert plan_unlockers(c, rnd) == ["P001"]  # a suggestion does not open the locked plan
    assert pts["P001"].judgment == f"{FAILS} because"  # what fails is shown first
    assert (pts["P005"].needs_real_world_data, pts["P006"].needs_real_world_data) == (False, True)
    assert pts["P006"].cheapest_test == "Ask the parks office"


async def test_the_chairman_can_tell_flaws_from_suggestions(make_ctx):
    c, rnd = await _ruled(make_ctx)
    _, evidence = build_inputs(c, rnd)
    assert "P001 CONFIRMED" in evidence and f"what fails: {FAILS}" in evidence
    assert "P002 MISSING DETAIL" in evidence and "P003 SUGGESTION" in evidence
    assert evidence.count("what fails:") == 1
    prompt = prompts.synthesis(c.session, 1, "", evidence)[1]["content"]
    assert "Items marked SUGGESTION or MISSING DETAIL are not flaws" in prompt


async def test_an_unusable_ruling_leaves_the_point_open_and_says_so(make_ctx):
    c, rnd = await _ruled(make_ctx, {"P001": dict(if_built_as_written="Nothing fails."), "P004": dict(finding="confirmed")})
    assert (c.session.points["P001"].status, c.session.points["P004"].status) == ("open", "open")
    assert any("no usable ruling for P001, P004" in n for n in rnd.notes)
    assert {j.point_id for j in rnd.judgments} == {"P002", "P003", "P005", "P006"}


@pytest.mark.parametrize("web, attempts", [(False, 2), (True, 1)])
async def test_without_web_access_an_open_question_is_not_judged_twice(make_ctx, web, attempts):
    c, rnd = await _ruled(make_ctx, web=web)
    assert c.session.points["P005"].evidence_attempts == attempts
    assert c.session.points["P001"].evidence_attempts == 1
    rnd.number = 5
    assert [p.id for p in select_targets(c, rnd)[0]] == (["P005"] if web else [])


async def test_risks_are_checked_before_other_ways(make_ctx):
    c = make_ctx(max_challenges_per_round=2)
    rnd = new_round(c)
    for pid, kind, sev in (("P001", "alternative", "fatal"), ("P002", "opportunity", "high"),
                           ("P003", "question", "high"), ("P004", "risk", "high")):
        c.session.points[pid] = Point(id=pid, round=1, seat_id="s", claim="c", type=kind, severity=sev, novelty="new")
    now, later = select_targets(c, rnd)
    assert ([p.id for p in now], [p.id for p in later]) == (["P003", "P004"], ["P001", "P002"])


def test_every_finding_has_a_ruling_and_is_explained():
    assert set(RULING) == set(get_args(Finding))
    assert all(f"\n- {f}: " in prompts.RULINGS for f in RULING)
    assert "It stays a flaw when a good fix exists" in prompts.RULINGS
    assert '"The proposal does not mention X" is not a flaw by itself' in prompts.RULINGS
    # the sentences are asked before the label, in the example and in the schema
    keys = ["if_built_as_written", "evidence", "finding", "rationale"]
    example = [prompts.JUDGMENT_EXAMPLE.index(f'"{k}"') for k in keys]
    schema = [list(Judgment.model_fields).index(k) for k in keys]
    assert example == sorted(example) and schema == sorted(schema)


@pytest.mark.parametrize("kind", ["alternative", "opportunity"])
def test_another_way_is_never_a_flaw(kind):
    def got(finding):
        return ruling(Judgment(label="Y01", finding=finding, if_built_as_written="The map is empty."), kind)

    assert [got(f) for f in ("flaw", "false", "undecided", "suggestion")] == ["suggestion", "refuted", "unresolved", "suggestion"]
    assert ruling(Judgment(label="Y01", finding="flaw", if_built_as_written="Nothing."), kind) is None


def test_findings_are_parsed_leniently_but_never_guessed():
    def got(finding, fails="The map is empty."):
        return ruling(Judgment(label="Y01", finding=finding, if_built_as_written=fails))

    assert got("Flaw") == "confirmed" and got("missing detail") == got("Suggestion") == "suggestion"
    assert got(False) == got("refuted") == "refuted" and got("unresolved") == "unresolved"
    assert got("confirmed") is None and got(True) is None and got(None) is None and got("big problem") is None
    for empty in ("", "Nothing.", "nothing fails", "None", "N/A", "No concrete failure."):
        assert got("flaw", empty) is None and got("suggestion", empty) == "suggestion"
    assert got("flaw", "Nothing on the map is current after a month.") == "confirmed"


def test_rulings_of_older_sessions_still_load():
    old = json.dumps({"point_id": "P001", "label": "Y01", "verdict": "confirmed", "rationale": "r"})
    rec = JudgmentRecord.model_validate_json(old)
    assert (rec.verdict, rec.finding) == ("confirmed", None)
