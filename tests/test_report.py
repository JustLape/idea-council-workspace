"""The report and the session list put the author's own idea first."""

import json

from backend.engine.schemas import Direction, JudgmentRecord, Point, Proposal, RoundRecord, ScopeOut, Session, SynthesisOut
from backend.report import render_report
from backend.store import SessionStore

SID = "00000000-0000-4000-8000-000000000001"


def _syn(verdict, why, **kw):
    return SynthesisOut(verdict=verdict, confidence=0.8, verdict_rationale=why, revised_proposal="p", **kw)


def _session(**kw) -> Session:
    """Round 1 judged the idea, round 2 the council's v2; v3 was written last."""
    same = ScopeOut(scope="same_idea")
    s = Session(id=SID, config_id="lean", idea_original="x", title="Bars", state="max_rounds", **kw)
    s.proposals = [Proposal(version=1, text="A map of bars.", round_created=0),
                   Proposal(version=2, text="A web map of bars.", round_created=1),
                   Proposal(version=3, text="A web map of bars in one city.", round_created=2)]
    s.rounds = [RoundRecord(number=1, proposal_version=1, status="complete", scope=same, synthesis=_syn("pivot", "Start smaller.")),
                RoundRecord(number=2, proposal_version=2, status="complete", scope=same, synthesis=_syn("kill", "Too many cities."))]
    return s


def _order(text: str, *parts: str) -> None:
    at = [text.index(p) for p in parts]
    assert at == sorted(at), dict(zip(parts, at))


def test_the_verdict_on_the_idea_comes_first_and_the_other_one_says_what_it_is_about():
    s = _session()
    s.other_directions = [Direction(round=2, text="Inspections sold to cities")]
    s.open_questions = ["Do you want to switch?"]
    text = render_report(s)
    _order(text, "## Verdict on your idea", "**PIVOT** (confidence 0.80, round 1). Start smaller.",
           "## Verdict on the council's version (v2)", "**KILL** (confidence 0.80, round 2). Too many cities.",
           "## Final proposal (v3)", "> v3 was written at the end of round 2: no critic has checked it yet.",
           "A web map of bars in one city.", "(v1): A map of bars.", "## Other directions (your decision)",
           "- Inspections sold to cities (round 2)", "## Questions for you", "## Top risks")
    assert "Nobody checked" not in text


def test_a_plan_that_was_checked_carries_no_warning():
    s = _session()
    s.rounds.append(RoundRecord(number=3, proposal_version=3, status="complete", synthesis=_syn("pursue", "Small enough.")))
    assert s.proposal_notes == [] and "\n> " not in render_report(s)
    s.rounds[1].scope = None  # the scope check of the round that wrote v3 failed
    assert s.proposal_notes == ["Nobody checked whether v3 is still your idea."]


def test_only_the_idea_was_judged():
    s = _session()
    s.rounds, s.proposals = s.rounds[:1], s.proposals[:1]
    text = render_report(s)
    assert "## Verdict on your idea" in text and "council's version" not in text and s.proposal_notes == []


def test_suggestions_have_their_own_place_and_flaws_say_which_version():
    s = _session()
    for pid, status, finding in (("P001", "confirmed", "flaw"), ("P002", "suggestion", "missing_detail"),
                                 ("P003", "suggestion", "suggestion"), ("P004", "open", None)):
        s.points[pid] = Point(id=pid, round=1, seat_id="s", claim=f"claim {pid}", severity="high", novelty="new", status=status)
        s.rounds[0].new_point_ids.append(pid)
        if finding:
            s.rounds[0].judgments.append(JudgmentRecord(point_id=pid, label="Y01", verdict=status, finding=finding))
    text = render_report(s)
    risks = text.split("## Top risks")[1].split("\n## ")[0]
    assert "**P001**" in risks and "**P004**" in risks and "P002" not in risks and "P003" not in risks
    assert "status **confirmed** (judged on v1)" in risks and "status **open** ·" in risks
    extra = text.split("## Suggestions and missing details (not flaws)")[1].split("\n## ")[0]
    assert "status **missing detail** (judged on v1)" in extra and "status **suggestion** (judged on v1)" in extra
    assert "P001" not in extra


def test_a_verdict_says_which_of_its_points_were_confirmed_and_for_which_version():
    s = _session()
    for n in range(1, 5):
        s.points[f"P00{n}"] = Point(id=f"P00{n}", round=1, seat_id="s", claim="c", novelty="new")
    rulings = {0: [("P001", "confirmed")], 1: [("P002", "confirmed"), ("P003", "unresolved")]}
    for i, js in rulings.items():
        s.rounds[i].judgments = [JudgmentRecord(point_id=p, label="Y01", verdict=v) for p, v in js]
    says = "P001, P002, P003 and P004 are confirmed, and so is P999."
    s.rounds[1].synthesis = _syn("kill", says, idea_verdict="pivot", idea_rationale=says)
    assert s.idea_verdict.basis == ("Not confirmed: P003, P004. Confirmed: P001. "
                                    "Confirmed for the council's versions, not for your idea: P002 (v2).")
    assert s.plan_verdict.basis == ("Not confirmed: P003, P004. Confirmed: P002. "
                                    "Confirmed for an earlier version, which this one may already answer: P001 (v1).")
    text = render_report(s)
    _order(text, "## Verdict on your idea", s.idea_verdict.basis, "## Verdict on the council's version", s.plan_verdict.basis)
    s.rounds = s.rounds[:1]
    s.rounds[0].synthesis = _syn("pivot", "Only P001 matters.")  # the first round judges the idea itself
    assert s.idea_verdict.basis == "Confirmed: P001."
    assert _session().idea_verdict.basis == ""  # it names no point


def test_the_report_names_every_failed_attempt():
    s = _session()
    s.calls_used = 5
    def call(status, model="m/one", error=None, **kw):
        return {"round": 2, "seat": "business", "stage": "review", "requested_model": model, "status": status, "error": error, **kw}
    calls = [call("ok"), call("repaired"), call("error", error="truncated 200: no text"),
             call("error", error="truncated 200: no text", round=4, stage="critique"),
             call("invalid_json", "m/two", "invalid JSON after repair")]
    text = render_report(s, calls)
    assert "failed attempts: 3 (0 for good)" in text
    assert "- `m/one` ×2: truncated 200: no text (round 2 business review, round 4 business critique)" in text
    assert "- `m/two` ×1: invalid JSON after repair (round 2 business review)" in text
    assert "failed attempts: 0 (0 for good)" in render_report(s, calls[:2])


def test_the_session_list_shows_the_verdict_on_the_idea(tmp_path):
    store = SessionStore(tmp_path)
    s = _session()
    store.save(s)
    assert store.list()[0]["verdict"] == "pivot"
    s.rounds[1].synthesis.idea_verdict = "pursue"  # a later round looked at the idea again
    store.save(s)
    assert store.list()[0]["verdict"] == "pursue"
    old = json.loads(store.path(SID).read_text(encoding="utf-8"))  # files from before this field existed
    del old["idea_verdict"]
    store.path(SID).write_text(json.dumps(old), encoding="utf-8")
    assert store.list()[0]["verdict"] == "pivot"
    assert store.load(SID).idea_verdict.verdict == "pursue"  # opened in full, everything is known
