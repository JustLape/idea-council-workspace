"""Markdown report: the exhaustion report plus the full record of a session.

Every point is printed with its evidence; anything without a real source or a shown
argument/arithmetic is labelled `unverified`.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from .costs import spent_text
from .engine.loop import unchecked_points
from .engine.schemas import SEVERITY_RANK, Point, Session, VerdictOn

STATE_TEXT = {
    "exhausted": "Exhausted: the council ran out of new points that hold up",
    "max_rounds": "Stopped at the round limit (not exhausted)",
    "budget": "Stopped by the budget (not exhausted)",
    "stopped": "Stopped by the user",
    "error": "Stopped by an error",
    "awaiting_input": "Paused: waiting for your input (step mode)",
    "running": "Still running",
    "interrupted": "Interrupted (the server stopped while it was running)",
    "created": "Not started",
}
VERIFY_TEXT = {
    "verified": "verified (web source)",
    "reasoned": "reasoned (argument/arithmetic shown, not externally verified)",
    "experiment": "needs an experiment",
    "unverified": "**unverified**",
}


def _esc(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def _verdict(title: str, v: VerdictOn | None) -> list[str]:
    if v is None:
        return []
    out = [f"## {title}", "", f"**{v.verdict.upper()}** (confidence {v.confidence:.2f}, round {v.round}). {v.rationale}", ""]
    return out + ([f"> The points it names, checked by the app against the council's rulings. {v.basis}", ""] if v.basis else [])


def _failed_attempts(calls: Iterable[dict[str, Any]]) -> dict[str, list[str]]:
    """Calls that brought no usable answer: model and reason -> where it happened."""
    out: dict[str, list[str]] = {}
    for c in calls:
        if c["status"] in ("error", "invalid_json"):
            out.setdefault(f"`{c['requested_model']}`|{_esc(c['error'] or c['status'])[:200]}", []).append(
                f"round {c['round']} {c['seat']} {c['stage']}")
    return out


def _point_block(p: Point, ruled: dict[str, tuple[int, str]]) -> str:
    """ruled: point id -> (proposal version it was judged on, the ruling in words)."""
    version, status = ruled.get(p.id, (0, p.status))
    lines = [
        f"- **{p.id}** · {p.type} · severity **{p.severity}**"
        + (f" (critic said {p.claimed_severity})" if p.claimed_severity else "")
        + f" · confidence {p.confidence:.2f} · "
        f"status **{status}**{f' (judged on v{version})' if version else ''} · evidence: {VERIFY_TEXT[p.verification]}",
        f"  - Claim: {p.claim}",
    ]
    if p.reasoning:
        lines.append(f"  - Reasoning: {p.reasoning}")
    lines.append(f"  - Evidence ({p.evidence_type}): {p.evidence or '(none given)'}"
                 + ("" if p.verification != "unverified" else " — `unverified`"))
    for src in p.sources:
        lines.append(f"  - Source: <{src.url}>" + (f" — \"{_esc(src.quote)[:200]}\"" if src.quote else "")
                     + ("" if src.verified else " (`unverified`: not returned by a web search)"))
    if p.challenge:
        lines.append(f"  - Strongest counter-case: {p.challenge}")
    if p.judgment:
        lines.append(f"  - Researcher: {p.judgment}")
    if p.what_would_settle_it:
        lines.append(f"  - Would settle it: {p.what_would_settle_it}")
    if p.cheapest_test:
        lines.append(f"  - Cheapest test (< 1 week): {p.cheapest_test}")
    if p.targets:
        lines.append(f"  - Targets: {', '.join(p.targets)}")
    return "\n".join(lines)


def _sorted(points: list[Point]) -> list[Point]:
    return sorted(points, key=lambda p: (-SEVERITY_RANK[p.severity], -(p.peer_score or 0), p.id))


def render_report(s: Session, calls: Iterable[dict[str, Any]] = ()) -> str:
    """calls: the session's call log (`SessionStore.calls`)."""
    failed = _failed_attempts(calls)
    accepted = s.accepted_points()
    confirmed = _sorted([p for p in accepted if p.status == "confirmed"])
    refuted = _sorted([p for p in accepted if p.status == "refuted"])
    suggestions = _sorted([p for p in accepted if p.status == "suggestion"])
    real_world = _sorted([p for p in accepted if p.needs_real_world_data])
    unchecked = _sorted(unchecked_points(s))
    open_left = _sorted([p for p in accepted if p.status == "unresolved" and not p.needs_real_world_data
                         and SEVERITY_RANK[p.severity] >= 2])
    last_syn = next((r.synthesis for r in reversed(s.rounds) if r.synthesis), None)
    final = s.current_proposal()
    first = s.proposals[0] if s.proposals else None
    ruled = {j.point_id: (r.proposal_version, "missing detail" if j.finding == "missing_detail" else j.verdict)
             for r in s.rounds for j in r.judgments}

    def blocks(points: list[Point]) -> list[str]:
        return [_point_block(p, ruled) for p in points]

    out: list[str] = [f"# Idea Council report: {s.title}", ""]

    out += [f"**Result:** {STATE_TEXT.get(s.state, s.state)}.", ""]
    if s.stop_evidence:
        out += [f"**Stop reason, with evidence:** {s.stop_evidence}", ""]
    out += [
        f"- Session `{s.id}` · config `{s.config_id}` · mode {s.mode} · {len(s.rounds)} round(s)",
        f"- Model calls used: {s.calls_used} · failed attempts: {sum(map(len, failed.values()))} ({s.failures} for good)"
        f" · backup substitutions: {s.substitutions}"
        f" · money spent: {spent_text(s.cost_usd, s.cost_estimated_usd)}",
        f"- Created {s.created_at} · updated {s.updated_at}",
        "",
    ]
    out += [f"> Note: {w}\n" for w in s.warnings]
    out += _verdict("Verdict on your idea", s.idea_verdict)
    if s.plan_verdict:
        out += _verdict(f"Verdict on the council's version (v{s.plan_verdict.version})", s.plan_verdict)

    if s.answers:
        out += ["## Your questions, answered by the chairman", ""]
        out += [f"{n}. **{a.question}** " + (f"{a.answer} (round {a.round})" if a.answer else "*No answer.*")
                for n, a in enumerate(s.answers, 1)] + [""]

    out += ["## Final proposal" + (f" (v{final.version})" if final else ""), ""] + [f"> {n}\n" for n in s.proposal_notes]
    out += [final.text if final else s.idea_neutral, ""]
    if first and final and final.version != first.version:
        out += [f"Your idea, in the council's neutral words (v1): {first.text}", ""]
    if s.other_directions:
        out += ["## Other directions (your decision)", "", "The council also sees these. Each is another product, user or "
                "business, so it stayed with your idea. To follow one, start a new run with it as the idea.", ""]
        out += [f"- {d.text} (round {d.round})" for d in s.other_directions] + [""]
    if s.open_questions:
        out += ["## Questions for you", ""] + [f"{n}. {q}" for n, q in enumerate(s.open_questions, 1)] + [""]

    out += ["## What was examined", ""]
    rows = ["| Round | Proposal | Candidate points | New points | New at or above the bar | Duplicates removed | Challenges | Calls | Status |",
            "|---|---|---|---|---|---|---|---|---|"]
    for r in s.rounds:
        rows.append(f"| {r.number} | v{r.proposal_version} | {len(r.candidate_ids)} | {len(r.new_point_ids)} | "
                    f"{r.new_medium_plus} (>= {r.min_severity or 'medium'}) | {len(r.candidate_ids) - len(r.new_point_ids)} | {len(r.challenges)} | "
                    f"{r.calls} | {r.status} |")
    out += rows + [""]
    types = Counter(p.type for p in accepted)
    out += [f"{len(accepted)} distinct points accepted: " + ", ".join(f"{n} {t}" for t, n in types.most_common()) + ".", ""]

    out += ["## Top risks (confirmed first)", "", "Confirmed = in the judgment of the models, something fails if that version is "
            "built as written. That is no proof: in a test they also confirmed about 4 in 10 points that were not flaws, "
            "so read the reason. A later version may already answer it.", ""]
    risky = confirmed + [p for p in _sorted(accepted) if p.status in ("open", "unresolved")
                         and p.type in ("risk", "question") and SEVERITY_RANK[p.severity] >= 2]
    out += blocks(risky[:10]) or ["(none)"]
    out += [""]

    if last_syn and last_syn.strongest_case:
        out += ["## Strongest case for the idea", "", last_syn.strongest_case, ""]

    if suggestions:
        out += ["## Suggestions and missing details (not flaws)", "", "The evidence pass found that the plan works without these. "
                "Take what helps.", ""] + blocks(suggestions) + [""]

    out += ["## What was tried: refuted objections", ""]
    out += blocks(refuted) or ["(none were refuted)"]
    out += [""]

    out += ["## What remains unresolved, and why", ""]
    if real_world:
        out += ["Needs real-world data (desk research cannot settle these; run the cheapest test):", ""]
        out += blocks(real_world)
        out += [""]
    if open_left:
        out += ["Tested but unresolved (more desk research could settle these; web search may be off):", ""]
        out += blocks(open_left)
        out += [""]
    if unchecked:
        out += [f"**Not checked** ({len(unchecked)}): the evidence pass tests only a few points per round and gave no "
                "ruling on these. They may be right; read them before you decide:", ""]
        out += blocks(unchecked)
        out += [""]
    if not real_world and not open_left and not unchecked:
        out += ["(nothing high-severity left open)", ""]

    out += ["## Idea Ledger", "", f"- Goal: {s.ledger.goal}", f"- Target user: {s.ledger.target_user}", ""]
    out += ["| ID | Kind | Status | Text | Note |", "|---|---|---|---|---|"]
    out += [f"| {i.id} | {i.kind} | {i.status} | {_esc(i.text)} | {_esc(i.note)} |" for i in s.ledger.items]
    out += [""]

    out += ["## Proposal history", ""]
    for p in s.proposals:
        out += [f"### v{p.version} (round {p.round_created}, {p.decision})", ""]
        if p.scope_note:
            out += [f"Not adopted, because it is no longer your idea: {p.scope_note}", ""]
        if p.change_summary:
            out += [f"- {c}" for c in p.change_summary] + [""]
        if p.diff:
            out += ["```diff", p.diff, "```", ""]
        else:
            out += [p.text, ""]

    out += ["## All accepted points", ""]
    for r in s.rounds:
        pts = _sorted([s.points[pid] for pid in r.new_point_ids])
        if pts:
            out += [f"### Round {r.number}", ""] + blocks(pts) + [""]
        if r.notes:
            out += [f"Notes for round {r.number}:", ""] + [f"- {n}" for n in r.notes] + [""]

    dups = [p for p in s.points.values() if p.novelty == "duplicate"]
    if dups:
        out += ["## Rejected as not new (rephrasings)", ""]
        out += [f"- {p.id} (round {p.round}) duplicates {p.duplicate_of}: {_esc(p.claim)[:160]}" for p in dups]
        out += [""]

    out += ["## Model calls", ""]
    seats = Counter()
    failures = []
    for r in s.rounds:
        for sid, res in list(r.critiques.items()) + [(f"{k} (review)", v) for k, v in r.reviews.items()]:
            seats[res.answered_model or res.requested_model] += 1
            if res.status == "failed" or res.substituted:
                failures.append(f"- Round {r.number}, {sid}: requested `{res.requested_model}`, "
                                f"{'answered by `' + str(res.answered_model) + '` (backup)' if res.substituted else 'FAILED'}"
                                + (f": {res.error}" if res.error else ""))
    out += ["Models that answered critique/review calls: " + ", ".join(f"`{m}` ×{n}" for m, n in seats.most_common()), ""]
    out += failures or ["No seat failed and no backup model was needed."]
    if failed:
        out += ["", "Attempts that failed. After each one the same model or the next one was asked again, unless it says "
                "FAILED above:", ""]
        out += [f"- {model} ×{len(at)}: {why} ({', '.join(at)})"
                for (model, why), at in ((k.split("|", 1), at) for k, at in failed.items())]
    out += ["", "_Generated by Idea Council. `unverified` = no real source and no shown argument; treat as a hypothesis._", ""]
    return "\n".join(out)
