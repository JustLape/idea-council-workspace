"""What a model must return at each step. Lenient on input: synonyms, loose lists and percentages are accepted."""

from __future__ import annotations

import re
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field, field_validator

Severity = Literal["low", "medium", "high", "fatal"]
PointType = Literal["risk", "opportunity", "alternative", "question"]
EvidenceType = Literal["reasoning", "calculation", "source", "experiment"]
ChangeKind = Literal["idea", "verdict", "goal", "target_user", "core_plan", "one_part", "detail", "nothing"]
Finding = Literal["flaw", "missing_detail", "suggestion", "false", "undecided"]
SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2, "fatal": 3}

_SYNONYMS: dict[str, dict[str, str]] = {
    "severity": {"critical": "fatal", "blocker": "fatal", "severe": "high", "major": "high",
                 "moderate": "medium", "med": "medium", "minor": "low", "trivial": "low"},
    "type": {"threat": "risk", "weakness": "risk", "concern": "risk", "problem": "risk",
             "strength": "opportunity", "upside": "opportunity", "idea": "alternative",
             "option": "alternative", "pivot": "alternative", "open question": "question"},
    "evidence_type": {"logic": "reasoning", "argument": "reasoning", "analysis": "reasoning",
                      "math": "calculation", "arithmetic": "calculation", "estimate": "calculation",
                      "citation": "source", "reference": "source", "web": "source", "data": "source",
                      "test": "experiment", "user test": "experiment"},
    # "confirmed" is left out on purpose: a flaw has to be called one.
    "finding": {"refuted": "false", "wrong": "false", "unresolved": "undecided", "unknown": "undecided",
                "unclear": "undecided", "missing": "missing_detail", "omission": "missing_detail",
                "detail": "missing_detail", "improvement": "suggestion", "alternative": "suggestion"},
}


def _norm_enum(kind: str, v: Any, allowed: tuple[str, ...], default: str) -> str:
    s = str(v or "").strip().lower()
    s = _SYNONYMS.get(kind, {}).get(s, s)
    return s if s in allowed else default


def _to_list(v: Any) -> list:
    if v is None:
        return []
    if isinstance(v, str):
        return [x.strip() for x in re.split(r"[,;\n]", v) if x.strip()]
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _to_texts(v: Any) -> list[str]:
    """A list of sentences: a lone string is one sentence (not split at commas), an object is joined."""
    items = [] if v is None else [v] if isinstance(v, (str, dict)) else list(v)
    texts = [" - ".join(str(y).strip() for y in x.values() if y) if isinstance(x, dict) else str(x).strip() for x in items]
    return [t for t in texts if not re.fullmatch(r"\W*(none|n/?a|nothing)?\W*", t, re.I)]


def _to_sentences(v: Any) -> list[str]:
    return [t for t in _to_texts(v) if not re.match(r"(none|n/?a|no other)\b", t, re.I)]


def _to_confidence(v: Any) -> float:
    try:
        if isinstance(v, str):
            v = v.strip().rstrip("%")
        x = float(v)
    except (TypeError, ValueError):
        return 0.5
    if x > 1:
        x = x / 100
    return min(1.0, max(0.0, x))


def _parse_sources(v: Any) -> list[dict]:
    out = []
    for x in _to_list(v):
        if isinstance(x, Source):  # already parsed, e.g. when a ruling is stored
            out.append(x.model_dump())
        elif isinstance(x, str) and x.startswith("http"):
            out.append({"url": x})
        elif isinstance(x, dict) and x.get("url"):
            out.append({"url": str(x["url"]), "quote": str(x.get("quote", ""))[:300],
                        "title": str(x.get("title", "")), "verified": bool(x.get("verified", False))})
    return out


class Source(BaseModel):
    url: str
    quote: str = ""
    title: str = ""
    verified: bool = False  # True only if the URL came back from a real web search


# ============================================================ model outputs


class FramingOut(BaseModel):
    title: str = Field(description="3-6 word title")
    neutral_idea: str = Field(description="the idea rewritten neutrally in the third person")
    goal: str
    target_user: str
    claims: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    facts: list[str] = Field(default_factory=list)  # what the author states as known; critics may not argue it away
    questions: list[str] = Field(default_factory=list)  # what the author wants decided

    _lists = field_validator("claims", "assumptions", mode="before")(lambda cls, v: _to_list(v))
    _own = field_validator("facts", "questions", mode="before")(lambda cls, v: _to_texts(v))


class PointDraft(BaseModel):
    type: PointType = "risk"
    claim: str
    reasoning: str = ""
    severity: Severity = "medium"
    confidence: float = 0.5
    targets: list[str] = Field(default_factory=list)
    evidence_type: EvidenceType = "reasoning"
    evidence: str = ""
    cheapest_test: str = ""
    sources: list[Source] = Field(default_factory=list)

    @field_validator("type", mode="before")
    @classmethod
    def _t(cls, v):
        return _norm_enum("type", v, ("risk", "opportunity", "alternative", "question"), "risk")

    @field_validator("severity", mode="before")
    @classmethod
    def _s(cls, v):
        return _norm_enum("severity", v, ("low", "medium", "high", "fatal"), "medium")

    @field_validator("evidence_type", mode="before")
    @classmethod
    def _e(cls, v):
        return _norm_enum("evidence_type", v, ("reasoning", "calculation", "source", "experiment"), "reasoning")

    @field_validator("confidence", mode="before")
    @classmethod
    def _c(cls, v):
        return _to_confidence(v)

    @field_validator("targets", mode="before")
    @classmethod
    def _targets(cls, v):
        return [str(x).strip().upper() for x in _to_list(v)]

    @field_validator("sources", mode="before")
    @classmethod
    def _sources(cls, v):
        return _parse_sources(v)

    @field_validator("claim", "reasoning", "evidence", "cheapest_test", mode="before")
    @classmethod
    def _text(cls, v):
        return "" if v is None else (v if isinstance(v, str) else str(v))


class CritiqueOut(BaseModel):
    points: list[PointDraft]

    @field_validator("points")
    @classmethod
    def _cap(cls, v):
        v = [p for p in v if p.claim.strip()]
        if not v:
            raise ValueError("at least one point with a claim is required")
        return v[:8]


class DuplicateMark(BaseModel):
    label: str
    duplicate_of: str


class ReviewOut(BaseModel):
    ranking: list[str]
    duplicates: list[DuplicateMark] = Field(default_factory=list)
    weak_evidence: list[str] = Field(default_factory=list)
    new_points: list[PointDraft] = Field(default_factory=list)

    @field_validator("ranking", "weak_evidence", mode="before")
    @classmethod
    def _labels(cls, v):
        return [str(x).strip().strip("[]").upper() for x in _to_list(v)]

    @field_validator("duplicates", mode="before")
    @classmethod
    def _dups(cls, v):
        out = []
        for x in _to_list(v):
            if isinstance(x, dict):
                a = x.get("label") or x.get("point")
                b = x.get("duplicate_of") or x.get("of") or x.get("original")
                if a and b:
                    out.append({"label": str(a).strip("[] ").upper(), "duplicate_of": str(b).strip("[] ").upper()})
            elif isinstance(x, (list, tuple)) and len(x) == 2:
                out.append({"label": str(x[0]).upper(), "duplicate_of": str(x[1]).upper()})
        return out

    @field_validator("new_points")
    @classmethod
    def _cap(cls, v):
        return [p for p in v if p.claim.strip()][:2]


class NoveltyJudgment(BaseModel):
    label: str
    verdict: Literal["new", "duplicate"]
    duplicate_of: str | None = None
    reason: str = ""
    what_changes: str = ""  # asked first, so the kind has to match it
    change_kind: ChangeKind | None = None  # novelty.CHANGE_SEVERITY turns it into a grade; None = unusable

    _k = field_validator("change_kind", mode="before")(lambda cls, v: _norm_enum(
        "change_kind", re.sub(r"[\s-]+", "_", str(v or "").strip()), get_args(ChangeKind), "") or None)

    @field_validator("verdict", mode="before")
    @classmethod
    def _v(cls, v):
        s = str(v).lower()
        return "duplicate" if ("dup" in s or "rephras" in s or "same" in s) else "new"


class NoveltyOut(BaseModel):
    judgments: list[NoveltyJudgment]


class ChallengeOut(BaseModel):
    strongest_case: str = Field(description="the strongest serious attempt to show it CAN be done")
    how: str = ""
    conditions: str = ""
    confidence_it_can_be_done: float = 0.5

    @field_validator("confidence_it_can_be_done", mode="before")
    @classmethod
    def _c(cls, v):
        return _to_confidence(v)


class Judgment(BaseModel):
    label: str
    if_built_as_written: str = ""  # this and the evidence are asked first, so the finding has to match them
    evidence_type: EvidenceType = "reasoning"
    evidence: str = ""
    finding: Finding | None = None  # evidence.ruling() turns it into a verdict; None = unusable
    rationale: str = ""
    sources: list[Source] = Field(default_factory=list)
    what_would_settle_it: str = ""
    settleable_by_desk_research: bool = False

    _f = field_validator("finding", mode="before")(lambda cls, v: _norm_enum(
        "finding", re.sub(r"[\s-]+", "_", str("" if v is None else v).strip()), get_args(Finding), "") or None)
    _e = field_validator("evidence_type", mode="before")(
        lambda cls, v: _norm_enum("evidence_type", v, ("reasoning", "calculation", "source", "experiment"), "reasoning")
    )
    _s = field_validator("sources", mode="before")(lambda cls, v: _parse_sources(v))


class JudgmentsOut(BaseModel):
    judgments: list[Judgment]


class Ground(BaseModel):
    label: str
    check: str = ""  # asked first, so the label has to match it
    stands_on: Literal["plan", "rule", "left_out", "people_or_world"] | None = None  # None = unusable

    @field_validator("stands_on", mode="before")
    @classmethod
    def _g(cls, v):
        s = re.sub(r"[^a-z]+", "_", str(v or "").lower()).strip("_")
        s = {"people": "people_or_world", "world": "people_or_world", "people_world": "people_or_world"}.get(s, s)
        return s if s in ("plan", "rule", "left_out", "people_or_world") else None


class GroundsOut(BaseModel):
    reasons: list[Ground]


class TopRisk(BaseModel):
    label: str | None = None
    risk: str
    evidence: str = ""
    status: str = "open"


class RefutedObjection(BaseModel):
    label: str | None = None
    objection: str = ""
    why_refuted: str = ""


class LedgerUpdate(BaseModel):
    id: str
    status: Literal["open", "validated", "invalidated"]
    note: str = ""

    @field_validator("status", mode="before")
    @classmethod
    def _s(cls, v):
        s = str(v).lower()
        if s.startswith("valid") or s in ("confirmed", "true"):
            return "validated"
        if s.startswith("invalid") or s in ("refuted", "false", "rejected"):
            return "invalidated"
        return "open"

    _id = field_validator("id", mode="before")(lambda cls, v: str(v).strip().upper())


Verdict = Literal["kill", "pivot", "pursue"]


class Answer(BaseModel):
    id: str  # Q1, Q2 ... in the order the author asked
    answer: str


def _to_answers(v: Any) -> list[dict]:
    """Models also send {"Q1": "..."}, or plain texts in the author's order."""
    items = [{"id": k, "answer": a} for k, a in v.items()] if isinstance(v, dict) else v if isinstance(v, list) else []
    out = []
    for n, x in enumerate(items, 1):
        x = x if isinstance(x, dict) else {"answer": x}
        number = re.search(r"\d+", str(x.get("id") or n))
        if number and x.get("answer"):
            out.append({"id": f"Q{number[0]}", "answer": str(x["answer"]).strip()})
    return out


class SynthesisOut(BaseModel):
    verdict: Verdict  # on the proposal this round critiqued
    confidence: float = 0.5
    verdict_rationale: str = ""
    # On the author's own idea (v1), once the council's version differs from it.
    idea_verdict: Verdict | None = None
    idea_confidence: float = 0.5
    idea_rationale: str = ""
    top_risks: list[TopRisk] = Field(default_factory=list)
    strongest_case: str = ""
    refuted_objections: list[RefutedObjection] = Field(default_factory=list)
    ledger_updates: list[LedgerUpdate] = Field(default_factory=list)
    new_assumptions: list[str] = Field(default_factory=list)
    revised_proposal: str
    change_summary: list[str] = Field(default_factory=list)
    other_directions: list[str] = Field(default_factory=list)  # a different product, user or business
    questions_for_user: list[str] = Field(default_factory=list)
    answers: list[Answer] = Field(default_factory=list)  # to the author's own questions

    @field_validator("verdict", "idea_verdict", mode="before")
    @classmethod
    def _v(cls, v, info):
        first = re.search("kill|stop|pivot|pursue", str(v or "").lower())  # "pivot, do not kill it" is a pivot
        if first is None:  # never guess a verdict: the main one is asked for again, the other one stays empty
            return None if info.field_name == "idea_verdict" else v
        return "kill" if first[0] == "stop" else first[0]

    _c = field_validator("confidence", "idea_confidence", mode="before")(lambda cls, v: _to_confidence(v))
    _d = field_validator("other_directions", mode="before")(lambda cls, v: _to_sentences(v)[:3])
    _a = field_validator("answers", mode="before")(lambda cls, v: _to_answers(v))
    _l = field_validator("new_assumptions", "change_summary", mode="before")(lambda cls, v: _to_list(v))

    @field_validator("questions_for_user", mode="before")
    @classmethod
    def _q(cls, v):
        return _to_list(v)[:5]


class ScopeOut(BaseModel):
    author_builds: str = ""  # the two descriptions are asked first, so the label has to match them
    revision_builds: str = ""
    difference: str = ""
    scope: Literal["same_idea", "different_user", "different_product", "different_goal"]

    _s = field_validator("scope", mode="before")(lambda cls, v: re.sub(r"[\s-]+", "_", str(v or "").strip().lower()))
