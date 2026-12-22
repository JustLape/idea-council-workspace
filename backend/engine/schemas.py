"""Pydantic models: what models must return (lenient on input) and what a session stores."""

from __future__ import annotations

import re
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field, computed_field, field_validator

from ..llm.types import utcnow

Severity = Literal["low", "medium", "high", "fatal"]
PointType = Literal["risk", "opportunity", "alternative", "question"]
EvidenceType = Literal["reasoning", "calculation", "source", "experiment"]
ChangeKind = Literal["idea", "verdict", "goal", "target_user", "core_plan", "one_part", "detail", "nothing"]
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
        if isinstance(x, str) and x.startswith("http"):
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

    _lists = field_validator("claims", "assumptions", mode="before")(lambda cls, v: _to_list(v))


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
    verdict: Literal["confirmed", "refuted", "unresolved"]
    rationale: str = ""
    evidence_type: EvidenceType = "reasoning"
    evidence: str = ""
    sources: list[Source] = Field(default_factory=list)
    what_would_settle_it: str = ""
    settleable_by_desk_research: bool = False

    @field_validator("verdict", mode="before")
    @classmethod
    def _v(cls, v):
        s = str(v).lower()
        if s.startswith("confirm") or s in ("true", "valid", "upheld"):
            return "confirmed"
        if s.startswith("refut") or s in ("false", "rejected", "disproved"):
            return "refuted"
        return "unresolved"

    _e = field_validator("evidence_type", mode="before")(
        lambda cls, v: _norm_enum("evidence_type", v, ("reasoning", "calculation", "source", "experiment"), "reasoning")
    )
    _s = field_validator("sources", mode="before")(lambda cls, v: _parse_sources(v))


class JudgmentsOut(BaseModel):
    judgments: list[Judgment]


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


class SynthesisOut(BaseModel):
    verdict: Literal["kill", "pivot", "pursue"]
    confidence: float = 0.5
    verdict_rationale: str = ""
    top_risks: list[TopRisk] = Field(default_factory=list)
    strongest_case: str = ""
    refuted_objections: list[RefutedObjection] = Field(default_factory=list)
    ledger_updates: list[LedgerUpdate] = Field(default_factory=list)
    new_assumptions: list[str] = Field(default_factory=list)
    revised_proposal: str
    change_summary: list[str] = Field(default_factory=list)
    questions_for_user: list[str] = Field(default_factory=list)

    @field_validator("verdict", mode="before")
    @classmethod
    def _v(cls, v):
        s = str(v).lower()
        return "kill" if "kill" in s or "stop" in s else ("pivot" if "pivot" in s else "pursue")

    _c = field_validator("confidence", mode="before")(lambda cls, v: _to_confidence(v))
    _l = field_validator("new_assumptions", "change_summary", mode="before")(lambda cls, v: _to_list(v))

    @field_validator("questions_for_user", mode="before")
    @classmethod
    def _q(cls, v):
        return _to_list(v)[:5]


# ============================================================ stored state


class LedgerItem(BaseModel):
    id: str  # C1 claim, A1 assumption, F1 user fact
    kind: Literal["claim", "assumption", "user_fact"]
    text: str
    status: Literal["open", "validated", "invalidated"] = "open"
    note: str = ""
    round_added: int = 0
    history: list[str] = Field(default_factory=list)


class Ledger(BaseModel):
    goal: str = ""
    target_user: str = ""
    items: list[LedgerItem] = Field(default_factory=list)

    def next_id(self, prefix: str) -> str:
        nums = [int(i.id[1:]) for i in self.items if i.id.startswith(prefix) and i.id[1:].isdigit()]
        return f"{prefix}{max(nums, default=0) + 1}"

    def get(self, item_id: str) -> LedgerItem | None:
        return next((i for i in self.items if i.id == item_id), None)


class Point(PointDraft):
    id: str
    round: int
    seat_id: str
    origin: Literal["critique", "review"] = "critique"
    claimed_severity: Severity | None = None  # the critic's own severity, when the grader lowered it
    novelty: Literal["pending", "new", "duplicate"] = "pending"
    duplicate_of: str | None = None
    novelty_reason: str = ""
    peer_score: float | None = None
    rank_votes: int = 0
    duplicate_votes: int = 0
    weak_evidence_votes: int = 0
    status: Literal["open", "confirmed", "refuted", "unresolved"] = "open"
    evidence_attempts: int = 0
    challenge: str = ""
    judgment: str = ""
    what_would_settle_it: str = ""
    settleable_by_desk_research: bool = False
    needs_real_world_data: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def verification(self) -> str:
        """verified (real source), reasoned (argument/arithmetic shown), experiment, or unverified."""
        if any(s.verified for s in self.sources):
            return "verified"
        if self.evidence_type == "source" or not self.evidence.strip():
            return "unverified"
        if self.evidence_type == "experiment":
            return "experiment"
        return "reasoned"


class SeatResult(BaseModel):
    status: Literal["ok", "failed", "skipped"] = "ok"
    requested_model: str = ""
    answered_model: str | None = None
    provider: str = ""
    substituted: bool = False
    error: str | None = None
    point_ids: list[str] = Field(default_factory=list)
    attempts: int = 0


class ReviewRecord(SeatResult):
    ranking: list[str] = Field(default_factory=list)  # point ids, best first
    duplicates: list[list[str]] = Field(default_factory=list)
    weak_evidence: list[str] = Field(default_factory=list)


class ChallengeRecord(BaseModel):
    point_id: str
    challenger_seat: str
    status: Literal["ok", "failed"] = "ok"
    strongest_case: str = ""
    how: str = ""
    conditions: str = ""
    confidence_it_can_be_done: float | None = None
    model: str | None = None
    substituted: bool = False
    error: str | None = None


class JudgmentRecord(Judgment):
    point_id: str


class NoveltyDecision(BaseModel):
    point_id: str
    verdict: Literal["new", "duplicate"]
    duplicate_of: str | None = None
    method: Literal["lexical", "llm", "peer_votes", "fallback", "user"] = "llm"
    similarity: float | None = None
    reason: str = ""
    severity: Severity | None = None  # the independent grade
    severity_reason: str = ""


class RoundRecord(BaseModel):
    number: int
    proposal_version: int
    status: Literal["running", "complete", "partial"] = "running"
    started_at: str = Field(default_factory=utcnow)
    finished_at: str | None = None
    critiques: dict[str, SeatResult] = Field(default_factory=dict)
    reviews: dict[str, ReviewRecord] = Field(default_factory=dict)
    labels: dict[str, str] = Field(default_factory=dict)  # anonymous label -> point id
    novelty: list[NoveltyDecision] = Field(default_factory=list)
    novelty_call: dict[str, Any] | None = None
    challenges: list[ChallengeRecord] = Field(default_factory=list)
    judgments: list[JudgmentRecord] = Field(default_factory=list)
    researcher_call: dict[str, Any] | None = None
    synthesis: SynthesisOut | None = None
    synthesis_call: dict[str, Any] | None = None
    candidate_ids: list[str] = Field(default_factory=list)
    new_point_ids: list[str] = Field(default_factory=list)
    new_medium_plus: int = 0  # new points at or above this round's severity bar (min_severity)
    min_severity: str | None = None  # the bar this round used (it rises in late rounds)
    plan_lock: list[str] | None = None  # late rounds: what unlocked the plan ([] = locked); None = early round
    calls: int = 0
    notes: list[str] = Field(default_factory=list)


class Proposal(BaseModel):
    version: int
    text: str
    round_created: int
    diff: str = ""
    change_summary: list[str] = Field(default_factory=list)
    decision: Literal["pending", "accepted", "rejected"] = "accepted"


class UserInput(BaseModel):
    after_round: int
    answers: list[dict[str, str]] = Field(default_factory=list)
    facts: list[str] = Field(default_factory=list)
    proposal_decision: Literal["accept", "reject"] | None = None
    notes: str = ""
    ts: str = Field(default_factory=utcnow)


SessionState = Literal[
    "created", "running", "awaiting_input", "exhausted", "stopped", "budget", "max_rounds",
    "error", "interrupted",
]


class Session(BaseModel):
    id: str
    title: str = "New idea"
    created_at: str = Field(default_factory=utcnow)
    updated_at: str = Field(default_factory=utcnow)
    config_id: str
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    mode: Literal["auto", "step"] = "auto"
    mock: bool = False  # True = fake LLM, no API calls (demo / tests)
    max_rounds: int = 6
    idea_original: str
    idea_neutral: str = ""
    ledger: Ledger = Field(default_factory=Ledger)
    points: dict[str, Point] = Field(default_factory=dict)
    rounds: list[RoundRecord] = Field(default_factory=list)
    proposals: list[Proposal] = Field(default_factory=list)
    user_inputs: list[UserInput] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    state: SessionState = "created"
    stop_reason: str | None = None
    stop_evidence: str | None = None
    error: str | None = None
    calls_used: int = 0
    cost_usd: float = 0.0  # money spent (paid models); free models cost 0
    failures: int = 0
    substitutions: int = 0
    warnings: list[str] = Field(default_factory=list)

    def current_proposal(self) -> Proposal | None:
        accepted = [p for p in self.proposals if p.decision != "rejected"]
        return accepted[-1] if accepted else None

    def next_point_id(self) -> str:
        return f"P{len(self.points) + 1:03d}"

    def accepted_points(self) -> list[Point]:
        return [p for p in self.points.values() if p.novelty == "new"]
