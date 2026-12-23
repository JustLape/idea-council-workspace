"""R4 chairman synthesis: verdict, risks, ledger updates, revised proposal v(n+1).

Plan lock: in late rounds the proposal changes only when the evidence pass confirmed a point at
or above the round's severity bar, or when the author gave new input. Otherwise the previous version
stays, whatever the chairman writes, so the critics get no fresh features to attack.

A revision is adopted only while it is still the author's idea (see scope.py).
"""

from __future__ import annotations

import difflib
import re

from . import prompts
from .context import Ctx
from .schemas import SEVERITY_RANK, LedgerItem, Point, Proposal, RoundRecord, SynthesisOut
from .scope import check_scope, direction_question, directions, drifted
from .second_look import taken_back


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
        kind = "missing detail" if j.finding == "missing_detail" else j.verdict
        ev_lines.append(
            f"- {p.id} {kind.upper()}: {p.claim}\n  challenge: {p.challenge[:300] or '(none)'}\n"
            + (f"  what fails: {j.if_built_as_written[:300]}\n" if j.verdict == "confirmed" and j.if_built_as_written else "")
            + (f"  second look: {taken_back(j)}\n" if taken_back(j) else "")
            + f"  researcher: {j.rationale[:400]}\n  settles it: {j.what_would_settle_it}"
            + (f"\n  sources: {srcs}" if srcs else "")
        )
    return "\n".join(lines), "\n".join(ev_lines) or "(no points were challenged this round)"


def plan_unlockers(c: Ctx, rnd: RoundRecord) -> list[str] | None:
    """What may change the plan this round. None = early round (no lock); [] = locked."""
    if not c.cfg.stop.is_late(rnd.number):
        return None
    s = c.session
    bar = SEVERITY_RANK[c.cfg.stop.severity_for(rnd.number)]
    waiting = [rnd]  # plus rounds just before it whose points were never answered: no chairman, or a dropped revision
    for r in reversed(s.rounds):
        if r.number < rnd.number:
            if r.synthesis is not None and not drifted(r):
                break
            waiting.append(r)
    ids = [j.point_id for r in waiting for j in r.judgments
           if j.verdict == "confirmed" and SEVERITY_RANK[s.points[j.point_id].severity] >= bar]
    for ui in s.user_inputs:
        answered = any(qa.get("answer", "").strip() for qa in ui.answers)
        if ui.after_round >= rnd.number - 1 and (answered or any(f.strip() for f in ui.facts) or ui.notes.strip()
                                                 or ui.proposal_decision == "reject"):
            ids.append("the author's latest input")
            break
    return ids


async def run_synthesis(c: Ctx, rnd: RoundRecord) -> bool:
    s = c.session
    c.stage_event(rnd.number, "synthesis", "start")
    points_txt, evidence_txt = build_inputs(c, rnd)
    c.seat_event(rnd.number, "synthesis", "chairman", "thinking")
    rnd.plan_lock = plan_unlockers(c, rnd)
    res = await c.gw.call(
        c.cfg.chairman, prompts.synthesis(s, rnd.number, points_txt, evidence_txt, rnd.plan_lock), SynthesisOut,
        c.call_ctx(rnd.number, "synthesis", "chairman"), example=prompts.synthesis_example(s),
    )
    c.seat_event(rnd.number, "synthesis", "chairman", "done" if res.ok else "failed", res)
    rnd.synthesis_call = res.summary()
    if not res.ok:
        rnd.notes.append(f"Chairman synthesis failed ({res.error}); the proposal was not revised.")
        c.save()
        return False
    text = revision(c, rnd, res.obj)
    try:
        if text is not None:
            await check_scope(c, rnd, text)
    finally:  # a full budget or a stop during the check must not lose the chairman's paid answer
        apply_synthesis(c, rnd, res.obj)
    c.stage_event(rnd.number, "synthesis", "done", verdict=res.obj.verdict)
    c.save()
    return True


def _is_unchanged(text: str) -> bool:
    return text.strip().strip("\"'. ").upper() == prompts.UNCHANGED


def revision(c: Ctx, rnd: RoundRecord, out: SynthesisOut) -> str | None:
    """The chairman's new proposal text. None when the plan stays as it is: locked, or nothing changed."""
    cur, text = c.session.current_proposal(), out.revised_proposal.strip()
    if cur is None or not text or _is_unchanged(text) or rnd.plan_lock == [] or text == cur.text.strip():
        return None
    return text


def apply_synthesis(c: Ctx, rnd: RoundRecord, out: SynthesisOut) -> None:
    s = c.session
    # The researcher's ruling is the record: the chairman may not relabel a point's status.
    for risk in out.top_risks:
        pt = s.points.get((risk.label or "").strip())
        if pt is not None and pt.status != risk.status:
            if risk.status != "open":
                rnd.notes.append(f"Chairman called {pt.id} '{risk.status}'; kept the evidence-pass ruling '{pt.status}'.")
            risk.status = pt.status
    cur = s.current_proposal()
    new_text = revision(c, rnd, out)
    unchanged = _is_unchanged(out.revised_proposal)
    if cur and (unchanged or rnd.plan_lock == []):
        if rnd.plan_lock == []:
            rewrote = not unchanged and out.revised_proposal.strip() != cur.text.strip()
            rnd.notes.append(
                f"Plan locked: no high or fatal point was confirmed this round, so the proposal stays at v{cur.version}"
                + (" (the chairman's rewrite was discarded)." if rewrote else "."))
            out.new_assumptions = []
        out.revised_proposal = cur.text.strip()
        out.change_summary = []
    if new_text and drifted(rnd):
        out.new_assumptions = []  # they belong to the dropped revision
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
    if cur and new_text:
        version = max(p.version for p in s.proposals) + 1
        new = Proposal(
            version=version, text=new_text, round_created=rnd.number,
            diff=proposal_diff(cur.text, new_text, cur.version, version),
            change_summary=out.change_summary,
            decision="pending" if s.mode == "step" else "accepted",
        )
        if rnd.scope and drifted(rnd):
            new.decision, new.scope_note = "rejected", rnd.scope.difference or rnd.scope.revision_builds
            rnd.notes.append(
                f"v{version} was not adopted: it is no longer your idea ({rnd.scope.scope.replace('_', ' ')}). "
                f"{new.scope_note} The proposal stays at v{cur.version}, and the other direction is a question to you.")
        elif rnd.scope is None:
            why = (rnd.scope_call or {}).get("error")
            rnd.notes.append(f"Nobody checked whether v{version} is still your idea: the scope check "
                             + (f"failed ({why})." if why else "did not run."))
        s.proposals.append(new)
    s.other_directions = directions(s)
    ask = direction_question(s)
    s.open_questions = ([ask] if ask else []) + out.questions_for_user[:4 if ask else 5]
