"""One council round: R1 critique -> R2 peer review -> novelty -> R3 evidence -> R4 synthesis."""

from __future__ import annotations

from ..llm.types import utcnow
from .context import Ctx
from .critique import run_critique, run_review
from .evidence import run_evidence
from .novelty import run_novelty
from .schemas import RoundRecord
from .synthesis import run_synthesis


def new_round(c: Ctx) -> RoundRecord:
    s = c.session
    cur = s.current_proposal()
    rnd = RoundRecord(number=len(s.rounds) + 1, proposal_version=cur.version if cur else 1)
    s.rounds.append(rnd)
    return rnd


def count_round_calls(c: Ctx, rnd: RoundRecord) -> None:
    rnd.calls = sum(1 for r in c.gw.records if r.round == rnd.number and r.billed)
    c.session.calls_used = c.gw.session_calls
    c.session.cost_usd = round(c.gw.session_cost, 6)


async def run_round(c: Ctx, rnd: RoundRecord) -> RoundRecord:
    c.emit({"type": "round", "round": rnd.number, "status": "start", "proposal_version": rnd.proposal_version})
    try:
        await run_critique(c, rnd)
        await run_review(c, rnd)
        await run_novelty(c, rnd)
        await run_evidence(c, rnd)
        ok = await run_synthesis(c, rnd)
        rnd.status = "complete" if ok else "partial"
    except BaseException:
        rnd.status = "partial"
        raise
    finally:
        rnd.finished_at = utcnow()
        count_round_calls(c, rnd)
        c.save()
        c.emit({"type": "round", "round": rnd.number, "status": rnd.status, "new_points": len(rnd.new_point_ids),
                "new_medium_plus": rnd.new_medium_plus, "min_severity": rnd.min_severity, "calls": rnd.calls})
    return rnd
