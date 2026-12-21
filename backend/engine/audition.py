"""Model audition: which model should sit in which seat?

Every candidate model does the same seat task on the same framed idea. Answers get two scores:
- rules (free, no extra calls): specific reasoning, a cheap test, evidence, ties to the ledger,
  concrete numbers, severity; near-duplicate points inside one answer count once;
- judges (one call per judge per seat): anonymous ranking of all answers for that seat.
Then each seat gets the best-scoring model with one model family per seat, and the next-best
models of other families become its backups. The chairman is auditioned on the synthesis task
when a session with a finished critique round is given.

One idea and one run per model is a small sample: the scores show clear gaps, not fine ones.
"""

from __future__ import annotations

import asyncio
import math
import random
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from ..council_config import ModelRole, model_family
from ..llm.limits import BudgetExceeded
from . import prompts
from .context import Ctx
from .novelty import similarity
from .schemas import SEVERITY_RANK, CritiqueOut, PointDraft, RoundRecord, Session, SynthesisOut
from .synthesis import build_inputs

DUPLICATE_SIM = 0.6  # same point twice inside one answer
UNIQUE_SIM = 0.45  # a point no other candidate made
TOP_POINTS = 5  # the critique prompt asks for 2-5 points


class RankComment(BaseModel):
    label: str
    strength: str = ""
    weakness: str = ""


class RankOut(BaseModel):
    ranking: list[str]
    comments: list[RankComment] = Field(default_factory=list)


RANK_EXAMPLE = """{
  "ranking": ["C3", "C1", "C2"],
  "comments": [{"label": "C3", "strength": "specific, checkable", "weakness": "misses cost"}]
}"""


@dataclass
class Entry:
    task: str  # seat id, or "chairman"
    model: str
    family: str
    ok: bool = False
    error: str | None = None
    points: list[PointDraft] = field(default_factory=list)
    synthesis: SynthesisOut | None = None
    rule: float = 0.0
    judge: float | None = None
    judge_votes: list[float] = field(default_factory=list)
    unique: int = 0
    comments: list[str] = field(default_factory=list)
    cost: float = 0.0
    latency_ms: int = 0

    @property
    def score(self) -> float:
        if not self.ok:
            return 0.0
        return round(self.rule if self.judge is None else 0.5 * self.rule + 0.5 * self.judge, 3)


# ------------------------------------------------------------------ rule scores


def point_quality(p: PointDraft, ledger_ids: set[str]) -> float:
    words = len(p.reasoning.split())
    q = 0.25 * min(words / 60, 1.0)  # reasoning spelled out
    q += 0.2 if len(p.cheapest_test.split()) >= 8 else 0.0  # checkable within a week
    q += 0.1 if p.evidence.strip() else 0.0
    q += 0.15 if any(t in ledger_ids for t in p.targets) else 0.0  # tied to the idea's claims
    q += 0.15 if SEVERITY_RANK[p.severity] >= 1 else 0.0
    q += 0.15 if re.search(r"\d", p.claim + p.reasoning) else 0.0  # concrete figures
    return round(q, 3)


def critique_rule_score(points: list[PointDraft], ledger_ids: set[str]) -> float:
    kept: list[PointDraft] = []
    for p in points:
        if all(similarity(p.claim, k.claim) < DUPLICATE_SIM for k in kept):
            kept.append(p)
    qs = sorted((point_quality(p, ledger_ids) for p in kept), reverse=True)[:TOP_POINTS]
    return round(sum(qs) / TOP_POINTS, 3)


def synthesis_rule_score(out: SynthesisOut, point_ids: set[str]) -> float:
    words = len(out.revised_proposal.split())
    q = 0.25 if 60 <= words <= 400 else 0.1
    risks = out.top_risks
    q += 0.2 * min(len(risks) / 3, 1.0)
    q += 0.2 * (sum(1 for r in risks if r.label in point_ids) / len(risks) if risks else 0.0)
    q += 0.15 if out.change_summary else 0.0
    q += 0.1 if out.verdict_rationale.strip() else 0.0
    q += 0.1 if out.ledger_updates else 0.0
    return round(q, 3)


def mark_unique(entries: list[Entry], ledger_ids: set[str]) -> None:
    """Count each answer's good points that no other candidate for the same seat made."""
    for e in entries:
        others = [p for o in entries if o is not e and o.ok for p in o.points]
        e.unique = sum(
            1 for p in e.points
            if point_quality(p, ledger_ids) >= 0.5 and all(similarity(p.claim, q.claim) < UNIQUE_SIM for q in others)
        )


# ------------------------------------------------------------------ judging


def _answer_text(e: Entry) -> str:
    if e.synthesis is not None:
        s = e.synthesis
        risks = "\n".join(f"  - {r.label}: {r.risk} ({r.status})" for r in s.top_risks) or "  (none)"
        return (f"Verdict: {s.verdict} - {s.verdict_rationale}\nTop risks:\n{risks}\n"
                f"Revised proposal: {s.revised_proposal}\nChanges: {'; '.join(s.change_summary)}")
    return "\n".join(
        f"- [{p.type}/{p.severity}] {p.claim}\n  Reasoning: {p.reasoning[:500]}\n"
        f"  Evidence ({p.evidence_type}): {p.evidence[:200] or '(none)'}\n  Cheapest test: {p.cheapest_test or '(none)'}"
        for p in e.points
    )


def judge_messages(s: Session, task: str, role_prompt: str, labelled: list[tuple[str, Entry]]) -> list[dict]:
    job = ("the CHAIRMAN, who turns the panel's points into a verdict and a revised proposal"
           if task == "chairman" else f"this panel seat:\n{role_prompt.strip()}")
    listing = "\n\n".join(f"[{label}]\n{_answer_text(e)}" for label, e in labelled)
    return [
        prompts.sys_msg("You compare anonymous answers from different AI models doing the same job. "
                        "You are strict and fair; length and confident tone earn nothing by themselves."),
        prompts.user_msg(
            f"{prompts.context(s, 1)}\n\nTHE JOB\nEach answer below was written for {job}\n\n"
            f"ANSWERS (anonymous)\n{listing}\n\nTASK\nRank ALL answers from most to least useful for this job. "
            "Reward: specific and checkable points, sound reasoning, staying in role, points that matter for "
            "this idea. Penalise: generic advice, repetition, invented facts or figures stated as certain.\n"
            f"Use the labels exactly as given. Return JSON shaped like:\n{RANK_EXAMPLE}"
        ),
    ]


def apply_ranking(out: RankOut, labels: dict[str, Entry]) -> None:
    order: list[Entry] = []
    for raw in out.ranking:
        e = labels.get(raw.strip().strip("[]").upper())
        if e is not None and e not in order:
            order.append(e)
    order.extend(e for e in labels.values() if e not in order)  # unranked = last
    n = len(order)
    for pos, e in enumerate(order):
        e.judge_votes.append(1.0 if n == 1 else round(1 - pos / (n - 1), 3))
    for c in out.comments:
        e = labels.get(c.label.strip().strip("[]").upper())
        if e is not None and (c.strength or c.weakness):
            e.comments.append(f"+ {c.strength}".strip() + (f" / - {c.weakness}" if c.weakness else ""))


# ------------------------------------------------------------------ seating


def assign_seats(seats: list[str], score: dict[tuple[str, str], float], families: dict[str, str]
                 ) -> dict[str, str]:
    """Best total score with one family per seat (exhaustive search with a bound; seats <= ~8).
    If there are fewer families than seats, families may repeat."""
    options = {s: sorted(((m, v) for (t, m), v in score.items() if t == s and v > 0), key=lambda x: -x[1])
               for s in seats}
    seats = [s for s in seats if options[s]]
    best: dict[str, Any] = {"total": -1.0, "pick": {}}
    bound = [sum(options[s][0][1] for s in seats[i:]) for i in range(len(seats))] + [0.0]
    n_fams = len({families[m] for s in seats for m, _ in options[s]})
    cap = max(1, math.ceil(len(seats) / max(n_fams, 1)))  # 1 when there are enough families

    def dfs(i: int, used: dict[str, int], total: float, pick: dict[str, str]) -> None:
        if total + bound[i] <= best["total"]:
            return
        if i == len(seats):
            best["total"], best["pick"] = total, dict(pick)
            return
        for m, v in options[seats[i]]:
            fam = families[m]
            if used.get(fam, 0) >= cap:
                continue
            pick[seats[i]] = m
            dfs(i + 1, {**used, fam: used.get(fam, 0) + 1}, total + v, pick)
            del pick[seats[i]]

    dfs(0, {}, 0.0, {})
    return best["pick"]


def backups_for(task: str, chosen: str, score: dict[tuple[str, str], float], families: dict[str, str],
                n: int = 2) -> list[str]:
    ranked = sorted(((m, v) for (t, m), v in score.items() if t == task and v > 0 and m != chosen),
                    key=lambda x: -x[1])
    out: list[str] = []
    for m, _ in ranked:
        if families[m] != families[chosen] and all(families[m] != families[o] for o in out):
            out.append(m)
        if len(out) == n:
            break
    return out


# ------------------------------------------------------------------ running


def solo(role: ModelRole, model: str, provider: str) -> ModelRole:
    """The role with only this model: no backups, so a failure is the candidate's own."""
    return role.model_copy(update={"model": model, "provider": provider, "backup_model": None, "fallbacks": []})


async def _call(c: Ctx, role: ModelRole, model: str, provider: str, messages: list[dict], out_cls, stage: str, task: str,
                example: str, round_no: int = 1) -> tuple[Any, str | None, float, int]:
    n0 = len(c.gw.records)
    who = f"{task}@{model}"
    res = await c.gw.call(solo(role, model, provider), messages, out_cls,
                          {"session_id": c.session.id, "round": round_no, "stage": stage, "seat": who},
                          example=example)
    recs = [r for r in c.gw.records[n0:] if r.seat == who and r.stage == stage]
    cost = sum(r.cost_usd or 0.0 for r in recs)
    latency = sum(r.latency_ms or 0 for r in recs)
    return (res.obj if res.ok else None), (None if res.ok else (res.error or "failed")), cost, latency


async def run_task(c: Ctx, task: str, models: dict[str, str], judges: dict[str, str], rnd: RoundRecord | None = None,
                   on_done=None, reuse: dict[str, Entry] | None = None) -> list[Entry]:
    """All candidates do one seat's task (or the chairman's synthesis), then the judges rank them.
    models and judges map model id -> provider name. Successful answers in `reuse` (model -> Entry,
    from an earlier audition) are not asked again, only judged again with the new ones."""
    s, cfg = c.session, c.cfg
    is_chair = task == "chairman"
    role: ModelRole = cfg.chairman if is_chair else next(x for x in cfg.seats if x.id == task)
    ledger_ids = {i.id for i in s.ledger.items}
    if is_chair:
        assert rnd is not None
        points_txt, evidence_txt = build_inputs(c, rnd)
        messages, out_cls, example = (prompts.synthesis(s, rnd.number, points_txt, evidence_txt), SynthesisOut,
                                      prompts.SYNTHESIS_EXAMPLE)
    else:
        messages, out_cls, example = (prompts.critique(s, 1, role.role_prompt), CritiqueOut,
                                      prompts.CRITIQUE_EXAMPLE)

    async def one(model: str, provider: str) -> Entry:
        e = Entry(task=task, model=model, family=model_family(model))
        obj, e.error, e.cost, e.latency_ms = await _call(
            c, role, model, provider, messages, out_cls, "synthesis" if is_chair else "critique", task, example,
            rnd.number if is_chair and rnd else 1)
        if obj is not None:
            e.ok = True
            if is_chair:
                e.synthesis = obj
                e.rule = synthesis_rule_score(obj, set(s.points))
            else:
                e.points = obj.points
                e.rule = critique_rule_score(obj.points, ledger_ids)
        if on_done:
            on_done(e)
        return e

    old = {m: e for m, e in (reuse or {}).items() if e.ok and m in models}
    for e in old.values():
        e.judge, e.judge_votes, e.comments = None, [], []
        e.rule = (synthesis_rule_score(e.synthesis, set(s.points)) if e.synthesis is not None
                  else critique_rule_score(e.points, ledger_ids))
    fresh = await gather_or_stop([one(m, p) for m, p in models.items() if m not in old])
    entries = [*old.values(), *fresh]
    if not is_chair:
        mark_unique(entries, ledger_ids)
    good = [e for e in entries if e.ok]
    if len(good) >= 2:
        for judge, jprov in judges.items():
            # A judge never ranks answers from its own family (no voting for itself or a sibling).
            order = [e for e in good if e.family != model_family(judge)]
            if len(order) < 2:
                continue
            random.Random(f"{s.id}:{task}:{judge}").shuffle(order)
            labels = {f"C{i + 1}": e for i, e in enumerate(order)}
            out, _err, _cost, _ = await _call(
                c, cfg.chairman, judge, jprov, judge_messages(s, task, "" if is_chair else role.role_prompt,
                                                       list(labels.items())),
                RankOut, "audition_judge", task, RANK_EXAMPLE, 0)
            if out is not None:
                apply_ranking(out, labels)
    for e in good:
        if e.judge_votes:
            e.judge = round(sum(e.judge_votes) / len(e.judge_votes), 3)
    return entries


async def gather_or_stop(coros: list) -> list:
    """Run in parallel; a budget stop cancels the rest and is re-raised (partial results are lost
    for this task only; earlier tasks are kept by the caller)."""
    tasks = [asyncio.ensure_future(co) for co in coros]
    try:
        return list(await asyncio.gather(*tasks))
    except BudgetExceeded:
        for t in tasks:
            t.cancel()
        raise


def framed_copy(s: Session) -> Session:
    """The framed idea only (no points), so every seat audition sees a clean round-1 context."""
    return Session(id=s.id, config_id=s.config_id, title=s.title, idea_original=s.idea_original,
                   idea_neutral=s.idea_neutral, ledger=s.ledger.model_copy(deep=True),
                   proposals=[p.model_copy() for p in s.proposals[:1]])


def chair_round(s: Session) -> RoundRecord | None:
    """The latest round whose new points a chairman could synthesise."""
    return next((r for r in reversed(s.rounds) if r.new_point_ids), None)
