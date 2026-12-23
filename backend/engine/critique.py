"""R0 framing, R1 independent critique, R2 anonymous peer review."""

from __future__ import annotations

import random
import re
from collections import Counter, defaultdict

from . import prompts
from .context import Ctx, EngineError, run_all
from .labels import assign_labels, normalize_label
from .schemas import (
    CritiqueOut, FramingOut, LedgerItem, Point, PointDraft, Proposal, ReviewOut, ReviewRecord,
    RoundRecord, SeatResult,
)


def _sanitize(draft: PointDraft) -> dict:
    """Model-supplied sources are never trusted as verified."""
    data = draft.model_dump()
    for src in data.get("sources", []):
        src["verified"] = False
    return data


# ------------------------------------------------------------------ R0


def lost_numbers(original: str, kept: str) -> list[str]:
    """Numbers of the author's text that its summary dropped. List markers and single digits do not count."""
    def digits(n: str) -> str:
        return re.sub(r"\D", "", n)
    kept = re.sub(r"(?i)(\d[\d.,]*)\s?(?:k|thousand)\b", lambda m: digits(m[1]) + "000", kept)  # "100k" is 100,000
    have = {digits(n) for n in re.findall(r"\d[\d.,]*", kept)}
    wrote = re.findall(r"\d[\d.,]*\d", re.sub(r"(?m)^\s*\d+[.)]\s", "", original))
    return [n for n in dict.fromkeys(wrote) if not any(digits(n) in h for h in have)]


async def run_framing(c: Ctx) -> None:
    s = c.session
    c.stage_event(0, "framing", "start")
    c.seat_event(0, "framing", "chairman", "thinking")
    res = await c.gw.call(
        c.cfg.chairman, prompts.framing(s.idea_original), FramingOut,
        c.call_ctx(0, "framing", "chairman"), example=prompts.FRAMING_EXAMPLE,
    )
    c.seat_event(0, "framing", "chairman", "done" if res.ok else "failed", res)
    if not res.ok:
        raise EngineError(f"Framing failed on every model: {res.error}")
    f: FramingOut = res.obj
    s.title = f.title.strip()[:70] or s.title
    s.idea_neutral = f.neutral_idea.strip()
    s.ledger.goal = f.goal.strip()
    s.ledger.target_user = f.target_user.strip()
    for text in f.claims:
        s.ledger.items.append(LedgerItem(id=s.ledger.next_id("C"), kind="claim", text=text))
    for text in f.assumptions:
        s.ledger.items.append(LedgerItem(id=s.ledger.next_id("A"), kind="assumption", text=text))
    for text in f.facts:
        s.ledger.items.append(LedgerItem(id=s.ledger.next_id("F"), kind="user_fact", text=text, status="validated"))
    s.author_questions = f.questions
    lost = lost_numbers(s.idea_original, " ".join([f.neutral_idea, f.goal, f.target_user, *f.claims, *f.assumptions,
                                                   *f.facts, *f.questions]))
    if lost:
        s.warnings.append(f"The council's summary leaves out these numbers from your text: {', '.join(lost)}. The critics "
                          "do not see them. If they matter, use Step mode and enter them under 'Facts to add'.")
    s.proposals.append(Proposal(version=1, text=s.idea_neutral, round_created=0))
    c.stage_event(0, "framing", "done")
    c.save()


# ------------------------------------------------------------------ R1


async def run_critique(c: Ctx, rnd: RoundRecord) -> None:
    s = c.session
    c.stage_event(rnd.number, "critique", "start")
    seats = c.cfg.active_seats()

    async def one(seat):
        c.seat_event(rnd.number, "critique", seat.id, "thinking")
        res = await c.gw.call(
            seat, prompts.critique(s, rnd.number, seat.role_prompt, late=c.cfg.stop.is_late(rnd.number)), CritiqueOut,
            c.call_ctx(rnd.number, "critique", seat.id), example=prompts.CRITIQUE_EXAMPLE,
        )
        c.seat_event(rnd.number, "critique", seat.id, "done" if res.ok else "failed", res)
        return seat, res

    results = await run_all([one(seat) for seat in seats])
    drafts: list[tuple[str, PointDraft]] = []
    for seat, res in results:
        summary = res.summary()
        rnd.critiques[seat.id] = SeatResult(
            status="ok" if res.ok else "failed", requested_model=summary["requested_model"],
            answered_model=summary["answered_model"], provider=summary["provider"],
            substituted=summary["substituted"], error=summary["error"], attempts=summary["attempts"],
        )
        if res.ok:
            drafts.extend((seat.id, p) for p in res.obj.points)

    if not drafts:
        raise EngineError("Every seat failed in the critique stage; see the call log for each error.")
    # Shuffle before numbering so point IDs do not reveal which seat wrote them.
    random.Random(f"{s.id}:{rnd.number}:ids").shuffle(drafts)
    for seat_id, draft in drafts:
        pid = s.next_point_id()
        s.points[pid] = Point(id=pid, round=rnd.number, seat_id=seat_id, origin="critique", **_sanitize(draft))
        rnd.critiques[seat_id].point_ids.append(pid)
        rnd.candidate_ids.append(pid)
    c.stage_event(rnd.number, "critique", "done", points=len(drafts))
    c.save()


# ------------------------------------------------------------------ R2


async def run_review(c: Ctx, rnd: RoundRecord) -> None:
    s = c.session
    seats = c.cfg.active_seats()
    ids = list(rnd.candidate_ids)
    if len(ids) < 2 or len(seats) < 2:
        rnd.notes.append("Peer review skipped: needs at least 2 points and 2 seats.")
        return
    c.stage_event(rnd.number, "review", "start")
    rnd.labels = assign_labels(ids, seed=f"{s.id}:{rnd.number}:labels")
    labelled = list(rnd.labels.items())

    late = c.cfg.stop.is_late(rnd.number)

    async def one(seat):
        order = list(labelled)
        random.Random(f"{s.id}:{rnd.number}:{seat.id}").shuffle(order)  # vary position per reviewer
        c.seat_event(rnd.number, "review", seat.id, "thinking")
        res = await c.gw.call(
            seat, prompts.review(s, rnd.number, seat.role_prompt, [(lb, s.points[pid]) for lb, pid in order], late),
            ReviewOut, c.call_ctx(rnd.number, "review", seat.id), example=prompts.REVIEW_EXAMPLE,
        )
        c.seat_event(rnd.number, "review", seat.id, "done" if res.ok else "failed", res)
        return seat, res

    results = await run_all([one(seat) for seat in seats])

    scores: dict[str, list[float]] = defaultdict(list)
    dup_votes: dict[str, Counter] = defaultdict(Counter)
    weak: Counter = Counter()
    new_drafts: list[tuple[str, PointDraft]] = []
    for seat, res in results:
        summary = res.summary()
        rec = ReviewRecord(
            status="ok" if res.ok else "failed", requested_model=summary["requested_model"],
            answered_model=summary["answered_model"], provider=summary["provider"],
            substituted=summary["substituted"], error=summary["error"], attempts=summary["attempts"],
        )
        if res.ok:
            out: ReviewOut = res.obj
            ranking: list[str] = []
            for raw in out.ranking:
                label = normalize_label(raw, rnd.labels)
                if label and rnd.labels[label] not in ranking:
                    ranking.append(rnd.labels[label])
            n = len(ranking)
            for pos, pid in enumerate(ranking):
                scores[pid].append(1.0 if n == 1 else 1 - pos / (n - 1))
            rec.ranking = ranking
            for d in out.duplicates:
                a, b = normalize_label(d.label, rnd.labels), normalize_label(d.duplicate_of, rnd.labels)
                if a and b and a != b:
                    dup_votes[rnd.labels[a]][rnd.labels[b]] += 1
                    rec.duplicates.append([rnd.labels[a], rnd.labels[b]])
            for raw in out.weak_evidence:
                label = normalize_label(raw, rnd.labels)
                if label:
                    weak[rnd.labels[label]] += 1
                    rec.weak_evidence.append(rnd.labels[label])
            new_drafts.extend((seat.id, p) for p in out.new_points)
        rnd.reviews[seat.id] = rec

    for pid in ids:
        p = s.points[pid]
        if scores[pid]:
            p.peer_score = round(sum(scores[pid]) / len(scores[pid]), 3)
            p.rank_votes = len(scores[pid])
        p.duplicate_votes = sum(dup_votes[pid].values())
        p.weak_evidence_votes = weak[pid]
    rnd.notes.extend(
        f"Peer votes: {pid} marked as duplicate of {target} by {n} reviewer(s)."
        for pid, counter in dup_votes.items() for target, n in counter.most_common(1)
    )
    for seat_id, draft in new_drafts:
        pid = s.next_point_id()
        s.points[pid] = Point(id=pid, round=rnd.number, seat_id=seat_id, origin="review", **_sanitize(draft))
        rnd.reviews[seat_id].point_ids.append(pid)
        rnd.candidate_ids.append(pid)
    c.stage_event(rnd.number, "review", "done", new_points=len(new_drafts))
    c.save()


def peer_duplicate_target(rnd: RoundRecord, pid: str, reviewers: int) -> str | None:
    """A point is a peer-voted duplicate if a majority (>=2) of reviewers say so."""
    votes = Counter()
    for rec in rnd.reviews.values():
        for a, b in rec.duplicates:
            if a == pid:
                votes[b] += 1
    if not votes:
        return None
    target, n = votes.most_common(1)[0]
    return target if n >= max(2, (reviewers + 1) // 2) else None
