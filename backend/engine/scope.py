"""Keeps the council on the author's idea.

The chairman may make the idea smaller, simpler or cheaper. A different product, user or business is the author's
decision. So another model compares every revision with the author's own idea (v1) and whatever the author has added
since. A revision that became something else is not adopted: it turns into a question to the author.

Why: in the run of 2026-12-22 a map for athletes became a marketplace for sponsors, then an inspection service for
city governments, and the report said KILL about a plan the author never proposed.
"""

from __future__ import annotations

from . import prompts
from .context import Ctx
from .novelty import similarity
from .schemas import Direction, RoundRecord, ScopeOut, Session

SAME_DIRECTION = 0.6  # word overlap above which two directions are one
MAX_ASKED = 3


async def check_scope(c: Ctx, rnd: RoundRecord, revision: str) -> None:
    """Sets rnd.scope: is the revision still the author's idea? It stays None when the check itself failed."""
    c.seat_event(rnd.number, "scope", "researcher", "thinking")
    res = await c.gw.call(
        c.cfg.researcher, prompts.scope(c.session, revision), ScopeOut,
        c.call_ctx(rnd.number, "scope", "researcher"), example=prompts.SCOPE_EXAMPLE,
    )
    c.seat_event(rnd.number, "scope", "researcher", "done" if res.ok else "failed", res)
    rnd.scope_call = res.summary()
    rnd.scope = res.obj if res.ok else None


def drifted(rnd: RoundRecord) -> bool:
    """True if this round's revision was dropped because it was no longer the author's idea."""
    return rnd.scope is not None and rnd.scope.scope != "same_idea"


def directions(s: Session) -> list[Direction]:
    """Every other direction the council suggested, newest first, without repeats."""
    found: list[Direction] = []
    for r in reversed(s.rounds):
        texts = [r.scope.revision_builds] if r.scope and drifted(r) and r.scope.revision_builds else []
        texts += r.synthesis.other_directions if r.synthesis else []
        for text in texts:
            if all(similarity(text, d.text) < SAME_DIRECTION for d in found):
                found.append(Direction(round=r.number, text=text))
    return found


def direction_question(s: Session) -> str | None:
    """One question about the directions the author has not decided on yet."""
    answered = [qa.get("question", "") for ui in s.user_inputs for qa in ui.answers if qa.get("answer", "").strip()]
    new = [d.text.rstrip(". ") for d in s.other_directions
           if all(similarity(d.text, q) < SAME_DIRECTION for q in answered)][:MAX_ASKED]
    if not new:
        return None
    listed = "; ".join(f"({i}) {text}" for i, text in enumerate(new, 1)) if len(new) > 1 else new[0]
    return f"Do you want to switch to another direction? The council kept your idea, but also sees: {listed}."
