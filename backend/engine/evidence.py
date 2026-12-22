"""R3 evidence pass: impossibility challenges, then the Researcher's judgment.

Targets: points of severity high/fatal, and points claiming something is impossible /
won't work / can't be done, from this round plus earlier points still open. For each,
a different seat makes the strongest serious case that it CAN be done; the Researcher
then says what concretely fails if the proposal is built as written, what shows it, and what
kind of finding that is. RULING turns the finding into the verdict. Asked for a verdict
directly, a model confirmed 24 of 24 points, most because "the proposal does not mention" an idea
of the critic. Such points are now "suggestion": kept and shown, but no reason to go on or to change the plan.
Flaws get a second look by another model before they count as confirmed (second_look.py).

A source counts as verified only if its URL was returned by a real web search in this
call (OpenRouter url_citation annotations). Everything else is labelled unverified.
"""

from __future__ import annotations

import re

from . import prompts
from .context import Ctx, run_all
from .labels import assign_labels, normalize_label
from .schemas import (
    SEVERITY_RANK, ChallengeOut, ChallengeRecord, Judgment, JudgmentRecord, JudgmentsOut, Point, RoundRecord, Source,
)
from .second_look import second_look, taken_back

RULING = {"flaw": "confirmed", "missing_detail": "suggestion", "suggestion": "suggestion", "false": "refuted",
          "undecided": "unresolved"}
OTHER_WAYS = ("alternative", "opportunity")  # points of these types name something else to do, not a flaw
NO_FAILURE = re.compile(r"\W*(nothing|none|n/?a|no)?( (concretely |concrete )?(fails?|breaks?|goes wrong|failure))?\W*", re.I)

IMPOSSIBLE = re.compile(
    r"\b(impossible|infeasible|unfeasible|not feasible|can(?:no|')t be (?:done|built|solved)|"
    r"cannot be (?:done|built|solved)|won'?t work|will not work|can(?:no|')t work|never work|no way to)\b",
    re.I,
)
CHALLENGER_PREFERENCE = ["steelman", "engineer", "alternatives", "business", "target_user",
                         "competitor_scout", "skeptic"]


def ruling(j: Judgment, kind: str = "risk") -> str | None:
    """The verdict for a finding on a point of this kind. None = unusable: no known finding, or a flaw that does not
    say what fails."""
    if j.finding == "flaw":
        if NO_FAILURE.fullmatch(j.if_built_as_written):
            return None
        if kind in OTHER_WAYS:
            return "suggestion"
    return RULING.get(j.finding or "")


def claims_impossible(p: Point) -> bool:
    return bool(IMPOSSIBLE.search(p.claim) or IMPOSSIBLE.search(p.reasoning[:400]))


def needs_evidence(p: Point, max_attempts: int) -> bool:
    if p.novelty != "new" or p.evidence_attempts >= max_attempts:
        return False
    if not (SEVERITY_RANK[p.severity] >= 2 or claims_impossible(p)):
        return False
    if p.status == "open":
        return True
    return p.status == "unresolved" and p.settleable_by_desk_research


def select_targets(c: Ctx, rnd: RoundRecord) -> tuple[list[Point], list[Point]]:
    """(to challenge now, deferred because of the per-round cap). Risks go first: another way is never a flaw."""
    max_attempts = c.cfg.budgets.max_evidence_attempts_per_point
    eligible = [p for p in c.session.points.values() if needs_evidence(p, max_attempts)]
    eligible.sort(key=lambda p: (p.round != rnd.number, p.type in OTHER_WAYS,
                                 -SEVERITY_RANK[p.severity], -(p.peer_score or 0), p.id))
    cap = c.cfg.budgets.max_challenges_per_round
    return eligible[:cap], eligible[cap:]


def pick_challengers(c: Ctx, targets: list[Point]) -> dict[str, str]:
    seats = {s.id: s for s in c.cfg.active_seats()}
    order = [sid for sid in CHALLENGER_PREFERENCE if sid in seats] + [sid for sid in seats if sid not in CHALLENGER_PREFERENCE]
    out: dict[str, str] = {}
    i = 0
    for p in targets:
        for _ in range(len(order)):
            cand = order[i % len(order)]
            i += 1
            if cand != p.seat_id or len(order) == 1:
                out[p.id] = cand
                break
    return out


def _norm_url(u: str) -> str:
    return u.strip().rstrip("/").lower().replace("http://", "https://")


def verify_sources(sources: list[Source], annotations: list[dict]) -> list[Source]:
    found = {_norm_url(a.get("url", "")): a for a in annotations if a.get("url")}
    out = []
    for src in sources:
        ann = found.get(_norm_url(src.url))
        quote = src.quote or (str(ann.get("content", ""))[:240] if ann else "")
        out.append(Source(url=src.url, quote=quote, title=src.title or (ann or {}).get("title", ""),
                          verified=ann is not None))
    return out


async def run_evidence(c: Ctx, rnd: RoundRecord) -> None:
    s = c.session
    targets, deferred = select_targets(c, rnd)
    if deferred:
        rnd.notes.append(
            f"Evidence pass capped at {len(targets)} points; deferred to next round: "
            + ", ".join(p.id for p in deferred)
        )
    if not targets:
        rnd.notes.append("Evidence pass: no high/fatal or 'impossible' points needed checking.")
        return
    c.stage_event(rnd.number, "evidence", "start", targets=[p.id for p in targets])
    challengers = pick_challengers(c, targets)

    async def one(p: Point):
        seat = c.cfg.seat(challengers[p.id])
        tag = f"challenge:{p.id}"
        c.seat_event(rnd.number, tag, seat.id, "thinking")
        res = await c.gw.call(
            seat, prompts.challenge(s, rnd.number, seat.role_prompt, p), ChallengeOut,
            c.call_ctx(rnd.number, tag, seat.id), example=prompts.CHALLENGE_EXAMPLE,
        )
        c.seat_event(rnd.number, tag, seat.id, "done" if res.ok else "failed", res)
        rec = ChallengeRecord(point_id=p.id, challenger_seat=seat.id, status="ok" if res.ok else "failed",
                              model=res.answered_model, substituted=res.substituted, error=res.error)
        if res.ok:
            out: ChallengeOut = res.obj
            rec.strongest_case, rec.how, rec.conditions = out.strongest_case, out.how, out.conditions
            rec.confidence_it_can_be_done = out.confidence_it_can_be_done
        return rec

    records = await run_all([one(p) for p in targets])
    rnd.challenges.extend(records)
    by_point = {r.point_id: r for r in records}
    for p in targets:
        p.evidence_attempts += 1
        r = by_point[p.id]
        p.challenge = f"{r.strongest_case} {r.how}".strip() if r.status == "ok" else ""

    labels = assign_labels([p.id for p in targets], seed=f"{s.id}:{rnd.number}:judge", prefix="Y")
    items = [(lb, s.points[pid], s.points[pid].challenge) for lb, pid in labels.items()]
    web = c.cfg.web_search.model_dump(exclude={"enabled"}) if c.cfg.web_search.enabled else None
    if web and c.cfg.providers[c.cfg.researcher.provider].kind != "openrouter":
        rnd.notes.append("Web search is only supported on OpenRouter; researcher ran without it.")
        web = None
    c.seat_event(rnd.number, "judge", "researcher", "thinking")
    res = await c.gw.call(
        c.cfg.researcher, prompts.judge(s, rnd.number, items, web is not None), JudgmentsOut,
        c.call_ctx(rnd.number, "judge", "researcher"), example=prompts.JUDGMENT_EXAMPLE, web_search=web,
    )
    c.seat_event(rnd.number, "judge", "researcher", "done" if res.ok else "failed", res)
    rnd.researcher_call = res.summary()
    if not res.ok:
        rnd.notes.append(f"Researcher failed ({res.error}); challenged points stay open.")
        c.save()
        return

    judged: dict[str, JudgmentRecord] = {}
    for j in res.obj.judgments:
        pid = labels.get(normalize_label(j.label, labels, prefix="Y") or "")
        verdict = ruling(j, s.points[pid].type) if pid and pid not in judged else None
        if verdict:
            sources = verify_sources(j.sources, res.annotations)
            judged[pid] = JudgmentRecord(point_id=pid, verdict=verdict,
                                         **{**j.model_dump(exclude={"sources"}), "sources": sources})
    try:
        await second_look(c, rnd, [j for j in judged.values() if j.verdict == "confirmed"])
    finally:  # a full budget or a stop during the second look must not lose the researcher's paid rulings
        store_rulings(c, rnd, judged, web is not None)
    missing = [p.id for p in targets if p.id not in judged]
    if missing:
        rnd.notes.append(f"Researcher gave no usable ruling for {', '.join(missing)}; they stay open.")
    c.stage_event(rnd.number, "evidence", "done", judged=len(judged))
    c.save()


def store_rulings(c: Ctx, rnd: RoundRecord, judged: dict[str, JudgmentRecord], web: bool) -> None:
    """Keeps the rulings in the round and writes each one on its point."""
    rnd.judgments.extend(judged.values())
    for pid, j in judged.items():
        p = c.session.points[pid]
        p.status = j.verdict
        p.judgment = j.rationale or j.evidence
        if j.verdict == "confirmed":
            p.judgment = f"{j.if_built_as_written} {p.judgment}".strip()
            if j.stands_on == "rule" and not any(src.verified for src in j.sources):
                p.judgment += f" It rests on a rule that nobody has looked up. To check it: {j.check}"
        elif taken_back(j):
            p.judgment = f"{taken_back(j)} The reason: {j.if_built_as_written} {p.judgment}".strip()
        elif j.verdict == "suggestion" and j.finding == "flaw":
            p.judgment = f"Another way, not a failure of the plan as written. {p.judgment}".strip()
        p.what_would_settle_it = j.what_would_settle_it
        unresolved = j.verdict == "unresolved"
        p.settleable_by_desk_research = unresolved and j.settleable_by_desk_research
        p.needs_real_world_data = unresolved and not j.settleable_by_desk_research
        p.sources.extend(src for src in j.sources if src.verified)
        if unresolved and not p.cheapest_test and j.what_would_settle_it:
            p.cheapest_test = j.what_would_settle_it
        if unresolved and not web:  # without web access another ruling has nothing new to go on
            p.evidence_attempts = max(p.evidence_attempts, c.cfg.budgets.max_evidence_attempts_per_point)
