"""R4 chairman synthesis: verdict, risks, ledger updates, revised proposal v(n+1)."""

from __future__ import annotations

import difflib
import re

from . import prompts
from .context import Ctx
from .schemas import SEVERITY_RANK, LedgerItem, Point, Proposal, RoundRecord, SynthesisOut


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def proposal_diff(old: str, new: str, old_v: int, new_v: int) -> str:
    return "\n".join(
        difflib.unified_diff(_sentences(old), _sentences(new), f"v{old_v}", f"v{new_v}", lineterm="", n=1)
    )


def _point_txt(p: Point) -> str:
    score = f"{p.peer_score:.2f}" if p.peer_score is not None else "n/a"
    ev = p.evidence[:400] or "(no evidence given: unverified)"
    return (f"- {p.id} [{p.type}/{p.severity}, status {p.status}, peer score {score}, {p.verification}] "
            f"{p.claim}\n  evidence ({p.evidence_type}): {ev}")


def build_inputs(c: Ctx, rnd: RoundRecord) -> tuple[str, str]:
    s = c.session
    new_pts = [s.points[pid] for pid in rnd.new_point_ids]
    new_pts.sort(key=lambda p: (-SEVERITY_RANK[p.severity], -(p.peer_score or 0)))
    carried = [
        p for p in s.accepted_points()
        if p.round < rnd.number and SEVERITY_RANK[p.severity] >= 2 and p.status in ("open", "unresolved", "confirmed")
    ]
    lines = [_point_txt(p) for p in new_pts] or ["(no materially new points this round)"]
    if carried:
        lines.append("\nEarlier high/fatal points still relevant:")
        lines.extend(_point_txt(p) for p in carried[:15])
    ev_lines = []
    for j in rnd.judgments:
        p = s.points[j.point_id]
        srcs = "; ".join(f"{x.url} ({'verified' if x.verified else 'unverified'})" for x in j.sources)
        ev_lines.append(
            f"- {p.id} {j.verdict.upper()}: {p.claim}\n  challenge: {p.challenge[:300] or '(none)'}\n"
            f"  researcher: {j.rationale[:400]}\n  settles it: {j.what_would_settle_it}"
            + (f"\n  sources: {srcs}" if srcs else "")
        )
    return "\n".join(lines), "\n".join(ev_lines) or "(no points were challenged this round)"


async def run_synthesis(c: Ctx, rnd: RoundRecord) -> bool:
    s = c.session
    c.stage_event(rnd.number, "synthesis", "start")
    points_txt, evidence_txt = build_inputs(c, rnd)
    c.seat_event(rnd.number, "synthesis", "chairman", "thinking")
    late = c.cfg.stop.is_late(rnd.number)
    res = await c.gw.call(
        c.cfg.chairman, prompts.synthesis(s, rnd.number, points_txt, evidence_txt, late), SynthesisOut,
        c.call_ctx(rnd.number, "synthesis", "chairman"), example=prompts.SYNTHESIS_EXAMPLE,
    )
    c.seat_event(rnd.number, "synthesis", "chairman", "done" if res.ok else "failed", res)
    rnd.synthesis_call = res.summary()
    if not res.ok:
        rnd.notes.append(f"Chairman synthesis failed ({res.error}); the proposal was not revised.")
        c.save()
        return False
    apply_synthesis(c, rnd, res.obj)
    c.stage_event(rnd.number, "synthesis", "done", verdict=res.obj.verdict)
    c.save()
    return True


def apply_synthesis(c: Ctx, rnd: RoundRecord, out: SynthesisOut) -> None:
    s = c.session
    # The researcher's ruling is the record: the chairman may not relabel a point's status.
    for risk in out.top_risks:
        pt = s.points.get((risk.label or "").strip())
        if pt is not None and pt.status != risk.status:
            if risk.status != "open":
                rnd.notes.append(f"Chairman called {pt.id} '{risk.status}'; kept the evidence-pass ruling '{pt.status}'.")
            risk.status = pt.status
    rnd.synthesis = out
    for upd in out.ledger_updates:
        item = s.ledger.get(upd.id)
        if item is None or item.kind == "user_fact":  # user facts are never overridden by models
            continue
        note = (upd.note or "").strip()
        if item.status == upd.status and (not note or note == item.note):
            continue  # nothing changed: keep the history readable
        change = f"{item.status} -> {upd.status}" if item.status != upd.status else f"{item.status} (note updated)"
        item.history.append(f"r{rnd.number}: {change}" + (f": {note}" if note else ""))
        item.status, item.note = upd.status, note or item.note
    existing = {i.text.strip().lower() for i in s.ledger.items}
    for text in out.new_assumptions[:6]:
        if text.strip() and text.strip().lower() not in existing:
            s.ledger.items.append(LedgerItem(id=s.ledger.next_id("A"), kind="assumption", text=text.strip(),
                                             round_added=rnd.number))
    cur = s.current_proposal()
    new_text = out.revised_proposal.strip()
    if cur and new_text and new_text != cur.text.strip():
        version = max(p.version for p in s.proposals) + 1
        s.proposals.append(Proposal(
            version=version, text=new_text, round_created=rnd.number,
            diff=proposal_diff(cur.text, new_text, cur.version, version),
            change_summary=out.change_summary,
            decision="pending" if s.mode == "step" else "accepted",
        ))
    s.open_questions = out.questions_for_user[:5]
