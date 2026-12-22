"""A second look at every confirmation, by another model.

The researcher reads the objection next to the plan and agrees with it too easily: it calls guesses a flaw ("the city
will not pay for this") although its instructions forbid it, and rewording them did not help on points they were not
written for (tests of 2026-12-22). So the chairman's model gets nothing but the sentence that says what fails, without
the objection, the plan or the researcher's explanation, and says what it stands on. If that is what people do or how the
world is, the point stays unresolved until somebody checks it. If the plan only leaves something out, it is a missing
detail.
"""

from __future__ import annotations

from . import prompts
from .context import Ctx
from .labels import assign_labels, normalize_label
from .schemas import Ground, GroundsOut, JudgmentRecord, RoundRecord

TAKEN_BACK = {  # what a reason stands on -> the finding and verdict it gets instead of "flaw", and how that is explained
    "people_or_world": ("undecided", "unresolved", "First ruled a flaw, but the reason is a guess about people or the "
                                                   "world, so somebody has to check it."),
    "left_out": ("missing_detail", "suggestion", "First ruled a flaw, but the plan only leaves this out, so it can "
                                                 "simply be added."),
}


def taken_back(j: JudgmentRecord) -> str:
    """Why this point is no longer confirmed; "" if the second look changed nothing."""
    return TAKEN_BACK[j.stands_on][2] if j.verdict != "confirmed" and j.stands_on in TAKEN_BACK else ""


async def second_look(c: Ctx, rnd: RoundRecord, confirmed: list[JudgmentRecord]) -> None:
    """Asks what the reason of each confirmed point stands on, and takes back the confirmations that rest on nothing solid."""
    if not confirmed:
        return
    rulings = {j.point_id: j for j in confirmed}
    labels = assign_labels(list(rulings), seed=f"{c.session.id}:{rnd.number}:second_look", prefix="Z")
    reasons = [(lb, rulings[pid].if_built_as_written) for lb, pid in labels.items()]
    why_not = "the run stopped first"
    try:
        c.seat_event(rnd.number, "second_look", "chairman", "thinking")
        res = await c.gw.call(
            c.cfg.chairman, prompts.second_look(reasons), GroundsOut,
            c.call_ctx(rnd.number, "second_look", "chairman"), example=prompts.SECOND_LOOK_EXAMPLE,
        )
        c.seat_event(rnd.number, "second_look", "chairman", "done" if res.ok else "failed", res)
        rnd.second_look_call = res.summary()
        why_not = res.error or "no usable answer"
        for g in res.obj.reasons if res.ok else []:
            j = rulings.get(labels.get(normalize_label(g.label, labels, prefix="Z") or "", ""))
            if j and g.stands_on and not j.stands_on:
                look(j, g)
    finally:
        unchecked = [j.point_id for j in confirmed if not j.stands_on]
        if unchecked:
            rnd.notes.append(f"No second look at {', '.join(unchecked)} ({why_not}): confirmed by one model only.")


def look(j: JudgmentRecord, g: Ground) -> None:
    """Writes on a ruling what its reason stands on, and takes it back if that is nothing solid."""
    j.stands_on, j.check = g.stands_on, g.check
    shown = g.stands_on == "people_or_world" and any(src.verified for src in j.sources)  # a web page shows the fact
    if g.stands_on in TAKEN_BACK and not shown:
        j.finding, j.verdict, _ = TAKEN_BACK[g.stands_on]
        j.what_would_settle_it = g.check or j.what_would_settle_it
