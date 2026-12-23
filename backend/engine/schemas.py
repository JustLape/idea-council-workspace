"""What a session stores. The shapes models must return are in outputs.py and re-exported here."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, computed_field

from ..llm.types import utcnow
from .outputs import (  # noqa: F401 - re-exported: the engine imports every shape from here
    SEVERITY_RANK, ChallengeOut, ChangeKind, CritiqueOut, DuplicateMark, EvidenceType, FramingOut, Ground, GroundsOut, Judgment,
    JudgmentsOut, LedgerUpdate, NoveltyJudgment, NoveltyOut, PointDraft, PointType, RefutedObjection, ReviewOut,
    ScopeOut, Severity, Source, SynthesisOut, TopRisk, Verdict,
)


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
    status: Literal["open", "confirmed", "refuted", "unresolved", "suggestion"] = "open"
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
    verdict: Literal["confirmed", "refuted", "unresolved", "suggestion"]
    stands_on: str = ""  # second look: what the reason of a flaw stands on; "" = not asked, or no usable answer
    check: str = ""  # second look: the quickest way to find out whether the reason is true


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
    second_look_call: dict[str, Any] | None = None  # None = nothing was confirmed
    synthesis: SynthesisOut | None = None
    synthesis_call: dict[str, Any] | None = None
    scope: ScopeOut | None = None  # is this round's revision still the author's idea? None = not checked
    scope_call: dict[str, Any] | None = None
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
    scope_note: str = ""  # why it was dropped, when it was no longer the author's idea


class Direction(BaseModel):
    """Another product, user or business the council suggested. Only the author can choose it."""

    round: int
    text: str


class AnsweredQuestion(BaseModel):
    question: str
    answer: str = ""  # empty: the chairman has not answered it
    round: int = 0


class VerdictOn(BaseModel):
    """A chairman's verdict together with the proposal version it is about."""

    round: int
    version: int
    verdict: Verdict
    confidence: float
    rationale: str
    basis: str = ""  # written by code: which of the points it names were confirmed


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
    paid_ok: bool = False  # a person agreed to spend real money on this run, up to its cap
    max_rounds: int = 6
    idea_original: str
    idea_neutral: str = ""
    ledger: Ledger = Field(default_factory=Ledger)
    author_questions: list[str] = Field(default_factory=list)  # what the author wants decided (Q1, Q2 ...)
    points: dict[str, Point] = Field(default_factory=dict)
    rounds: list[RoundRecord] = Field(default_factory=list)
    proposals: list[Proposal] = Field(default_factory=list)
    user_inputs: list[UserInput] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    other_directions: list[Direction] = Field(default_factory=list)  # newest first
    state: SessionState = "created"
    stop_reason: str | None = None
    stop_evidence: str | None = None
    error: str | None = None
    calls_used: int = 0
    cost_usd: float = 0.0  # money spent (paid models); free models cost 0
    cost_estimated_usd: float = 0.0  # part of cost_usd: the most that calls which never answered can cost
    failures: int = 0
    substitutions: int = 0
    warnings: list[str] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def answers(self) -> list[AnsweredQuestion]:
        """The author's questions, each with the chairman's latest answer."""
        out = []
        for n, question in enumerate(self.author_questions, 1):
            found = ((r.number, a.answer) for r in reversed(self.rounds) if r.synthesis
                     for a in r.synthesis.answers if a.id == f"Q{n}")
            round_no, answer = next(found, (0, ""))
            out.append(AnsweredQuestion(question=question, answer=answer, round=round_no))
        return out

    @computed_field  # type: ignore[prop-decorator]
    @property
    def idea_verdict(self) -> VerdictOn | None:
        """The latest verdict on the author's own idea (v1)."""
        for r in reversed(self.rounds):
            syn = r.synthesis
            if syn and r.proposal_version == 1:
                return VerdictOn(round=r.number, version=1, verdict=syn.verdict, confidence=syn.confidence,
                                 rationale=syn.verdict_rationale, basis=self._basis(syn.verdict_rationale, 1))
            if syn and syn.idea_verdict:
                return VerdictOn(round=r.number, version=1, verdict=syn.idea_verdict, confidence=syn.idea_confidence,
                                 rationale=syn.idea_rationale, basis=self._basis(syn.idea_rationale, 1))
        return None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def plan_verdict(self) -> VerdictOn | None:
        """The latest verdict, when it is about the council's version of the idea (v2 or later)."""
        r = next((r for r in reversed(self.rounds) if r.synthesis), None)
        if r is None or r.synthesis is None or r.proposal_version == 1:
            return None
        why = r.synthesis.verdict_rationale
        return VerdictOn(round=r.number, version=r.proposal_version, verdict=r.synthesis.verdict,
                         confidence=r.synthesis.confidence, rationale=why, basis=self._basis(why, r.proposal_version))

    def _basis(self, why: str, version: int) -> str:
        """What the council's own rulings say about the points a verdict names. The chairman is told to call only
        confirmed points confirmed, and in three of four real runs it did so with others; so the code checks."""
        ruled = {j.point_id: (j.verdict, r.proposal_version) for r in self.rounds for j in r.judgments}
        named = sorted(set(re.findall(r"\bP\d{3,}\b", why)) & self.points.keys())
        confirmed = {p: ruled[p][1] for p in named if ruled.get(p, ("", 0))[0] == "confirmed"}
        elsewhere = ("the council's versions, not for your idea" if version == 1 else
                     "an earlier version, which this one may already answer")
        groups = (("Not confirmed", [p for p in named if p not in confirmed]),
                  ("Confirmed", [p for p, v in confirmed.items() if v == version]),
                  (f"Confirmed for {elsewhere}", [f"{p} (v{v})" for p, v in confirmed.items() if v != version]))
        return " ".join(f"{what}: {', '.join(points)}." for what, points in groups if points)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def proposal_notes(self) -> list[str]:
        """What to know about the current proposal before relying on it."""
        cur = self.current_proposal()
        if cur is None or cur.version == 1:
            return []
        notes = []
        if all(r.proposal_version != cur.version for r in self.rounds):
            notes.append(f"v{cur.version} was written at the end of round {cur.round_created}: no critic has checked it yet.")
        if not any(r.number == cur.round_created and r.scope for r in self.rounds):
            notes.append(f"Nobody checked whether v{cur.version} is still your idea.")
        return notes

    def current_proposal(self) -> Proposal | None:
        accepted = [p for p in self.proposals if p.decision != "rejected"]
        return accepted[-1] if accepted else None

    def next_point_id(self) -> str:
        return f"P{len(self.points) + 1:03d}"

    def accepted_points(self) -> list[Point]:
        return [p for p in self.points.values() if p.novelty == "new"]
