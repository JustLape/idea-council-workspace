"""Novelty detection and severity grading: keep only materially new points, graded independently.

1. Lexical pre-filter (free): near-identical wording to an earlier or better candidate
   point is a duplicate without asking a model.
2. Peer votes: a majority of reviewers marking a point as a duplicate settles it.
3. LLM judge (one call per round, the Researcher's model) decides the rest:
   a new mechanism, risk, evidence or alternative is new; a rephrasing is not.
If the judge fails, undecided points are accepted as new and the round is marked degraded.

The same judge call also grades each point's severity. The judge does not see the critic's
own severity; it says what changes if the point is true and picks the kind of change, and
CHANGE_SEVERITY turns that into a grade (asked for a grade directly, a model wrote "a different
product" and still said medium). The lower of the two grades counts: critics told that only
high points matter label nearly everything high. A point the judge did not grade keeps the critic's severity.
"""

from __future__ import annotations

import re

from . import prompts
from .context import Ctx
from .critique import peer_duplicate_target
from .labels import assign_labels, normalize_label
from .schemas import SEVERITY_RANK, NoveltyDecision, NoveltyOut, Point, RoundRecord

LEXICAL_DUPLICATE = 0.8   # >= this: duplicate without a model call
CHANGE_SEVERITY = {"idea": "fatal", "verdict": "high", "goal": "high", "target_user": "high", "core_plan": "high",
                   "one_part": "medium", "detail": "low", "nothing": "low"}
CLOSE_FOR_JUDGE = 0.3     # earlier points at least this similar are shown to the judge

_STOP = set(
    "a an the and or but if then than that this these those of to in on for with by from at as is are was "
    "were be been being it its it's they them their there here will would can could may might should must "
    "not no do does did have has had so such very more most less many much any some all each every into "
    "about over under also just only which who whom what when where why how idea app users user".split()
)


def _stem(w: str) -> str:
    for suf in ("ingly", "edly", "ing", "ies", "ied", "ed", "es", "ly", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {_stem(w) for w in words if w not in _STOP and len(w) > 1}


def similarity(a: str, b: str) -> float:
    """Overlap of content words; containment-weighted so a short rephrasing still matches."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    jaccard = inter / len(ta | tb)
    containment = inter / min(len(ta), len(tb))
    return round(max(jaccard, containment * 0.85) if min(len(ta), len(tb)) >= 4 else jaccard, 3)


def _rank_key(p: Point) -> tuple:
    return (SEVERITY_RANK[p.severity], p.peer_score or 0.0, -int(p.id[1:]))


def lexical_pass(cands: list[Point], prior: list[Point]) -> dict[str, NoveltyDecision]:
    decisions: dict[str, NoveltyDecision] = {}
    for p in cands:
        best = max(((similarity(p.claim, q.claim), q) for q in prior), default=(0.0, None), key=lambda x: x[0])
        if best[1] is not None and best[0] >= LEXICAL_DUPLICATE:
            decisions[p.id] = NoveltyDecision(
                point_id=p.id, verdict="duplicate", duplicate_of=best[1].id, method="lexical",
                similarity=best[0], reason="near-identical wording to an earlier point",
            )
    # within the round: keep the strongest of near-identical candidates
    ordered = sorted((p for p in cands if p.id not in decisions), key=_rank_key, reverse=True)
    kept: list[Point] = []
    for p in ordered:
        match = next((k for k in kept if similarity(p.claim, k.claim) >= LEXICAL_DUPLICATE), None)
        if match:
            decisions[p.id] = NoveltyDecision(
                point_id=p.id, verdict="duplicate", duplicate_of=match.id, method="lexical",
                similarity=similarity(p.claim, match.claim), reason="near-identical to a stronger point this round",
            )
        else:
            kept.append(p)
    return decisions


def _resolve_chains(decisions: dict[str, NoveltyDecision], cand_ids: set[str]) -> None:
    """A duplicate must point at a point that is kept. Break cycles by keeping one."""
    for pid, d in list(decisions.items()):
        seen = {pid}
        target = d.duplicate_of
        while target in cand_ids and decisions.get(target) and decisions[target].verdict == "duplicate":
            if target in seen:
                decisions[target] = decisions[target].model_copy(update={
                    "verdict": "new", "duplicate_of": None, "method": "fallback",
                    "reason": "kept to break a duplicate cycle"})
                break
            seen.add(target)
            target = decisions[target].duplicate_of
        if target != d.duplicate_of:
            d.duplicate_of = target


async def run_novelty(c: Ctx, rnd: RoundRecord) -> None:
    s = c.session
    cands = [s.points[pid] for pid in rnd.candidate_ids]
    prior = [p for p in s.accepted_points() if p.round < rnd.number]
    c.stage_event(rnd.number, "novelty", "start")
    decisions = lexical_pass(cands, prior)

    reviewers = sum(1 for r in rnd.reviews.values() if r.status == "ok")
    for p in cands:
        if p.id in decisions:
            continue
        target = peer_duplicate_target(rnd, p.id, reviewers)
        if target and target in s.points:
            decisions[p.id] = NoveltyDecision(
                point_id=p.id, verdict="duplicate", duplicate_of=target, method="peer_votes",
                reason="a majority of peer reviewers marked it as a duplicate",
            )

    undecided = [p for p in cands if p.id not in decisions]
    if undecided:
        labels = assign_labels([p.id for p in undecided], seed=f"{s.id}:{rnd.number}:novelty", prefix="N")
        items = []
        for label, pid in labels.items():
            p = s.points[pid]
            close = sorted(prior, key=lambda q: similarity(p.claim, q.claim), reverse=True)[:3]
            close = [q for q in close if similarity(p.claim, q.claim) >= CLOSE_FOR_JUDGE]
            items.append((label, p, close))
        c.seat_event(rnd.number, "novelty", "researcher", "thinking")
        res = await c.gw.call(
            c.cfg.researcher, prompts.novelty(s, prior, items), NoveltyOut,
            c.call_ctx(rnd.number, "novelty", "researcher"), example=prompts.NOVELTY_EXAMPLE,
        )
        c.seat_event(rnd.number, "novelty", "researcher", "done" if res.ok else "failed", res)
        rnd.novelty_call = res.summary()
        if res.ok:
            known = {p.id for p in prior} | set(labels.values())
            for j in res.obj.judgments:
                label = normalize_label(j.label, labels, prefix="N")
                if not label:
                    continue
                pid = labels[label]
                target = None
                grade = {"severity": CHANGE_SEVERITY.get(j.change_kind or ""),
                         "severity_reason": f"{j.change_kind or 'no kind given'}: {j.what_changes[:300]}"}
                if j.verdict == "duplicate" and j.duplicate_of:
                    raw = j.duplicate_of.strip().upper()
                    nl = normalize_label(raw, labels, prefix="N")
                    target = labels[nl] if nl else (raw if raw in known else None)
                if j.verdict == "duplicate" and target and target != pid:
                    decisions[pid] = NoveltyDecision(point_id=pid, verdict="duplicate", duplicate_of=target,
                                                     method="llm", reason=j.reason[:300], **grade)
                else:
                    decisions[pid] = NoveltyDecision(point_id=pid, verdict="new", method="llm",
                                                     reason=j.reason[:300], **grade)
        else:
            rnd.notes.append(f"Novelty judge failed ({res.error}); undecided points accepted as new (degraded).")

    for p in cands:
        decisions.setdefault(p.id, NoveltyDecision(
            point_id=p.id, verdict="new", method="fallback", reason="not judged; accepted as new",
        ))
    _resolve_chains(decisions, {p.id for p in cands})
    apply_decisions(c, rnd, decisions)
    c.stage_event(rnd.number, "novelty", "done", new=len(rnd.new_point_ids), duplicates=len(cands) - len(rnd.new_point_ids))
    c.save()


def apply_decisions(c: Ctx, rnd: RoundRecord, decisions: dict[str, NoveltyDecision]) -> None:
    s = c.session
    rnd.min_severity = c.cfg.stop.severity_for(rnd.number)
    min_rank = SEVERITY_RANK[rnd.min_severity]
    rnd.novelty = list(decisions.values())
    rnd.new_point_ids = []
    lowered, ungraded = [], []
    for pid in rnd.candidate_ids:
        d = decisions[pid]
        p = s.points[pid]
        p.novelty = d.verdict
        p.duplicate_of = d.duplicate_of
        p.novelty_reason = d.reason
        if d.verdict == "new":
            rnd.new_point_ids.append(pid)
            if d.severity is None:
                ungraded.append(pid)
            elif SEVERITY_RANK[d.severity] < SEVERITY_RANK[p.severity]:
                p.claimed_severity, p.severity = p.severity, d.severity
                lowered.append(f"{pid} {p.claimed_severity} -> {p.severity}")
    if lowered:
        rnd.notes.append(f"Independent grading lowered the severity of {len(lowered)} of {len(rnd.new_point_ids)} "
                         f"new points: {', '.join(lowered)}.")
    if ungraded:
        rnd.notes.append(f"No independent severity grade for {', '.join(ungraded)}; the critic's own severity counts.")
    rnd.new_medium_plus = sum(1 for pid in rnd.new_point_ids if SEVERITY_RANK[s.points[pid].severity] >= min_rank)
