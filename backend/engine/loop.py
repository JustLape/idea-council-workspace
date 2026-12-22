"""Iteration until exhaustion: the round loop, stop conditions, auto/step modes, user input.

Exhausted = the last `quiet_rounds` (default 2) consecutive completed rounds were quiet AND
no high/fatal point is left that more desk evidence could settle (each point gets at most
`max_evidence_attempts_per_point` evidence passes). Points that need real-world data do not
block: they are reported with their cheapest test.

Early round: quiet = no new point of severity >= `min_severity` (default medium).
Late round (from `late_from_round`, 4): quiet = the evidence pass confirmed no point of severity
>= `late_min_severity` (default high). New serious points alone do not keep the council going,
because critics never run out of objections; ones that hold up do. A round whose serious points
got no ruling is never quiet. The pass tests a few points per round, so once the last round is
late, serious points it never reached do not block either: they are named as not checked.

The loop also stops on max_rounds, the session/daily call budget, or the Stop button.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter

from ..council_config import StopRule, estimate_round_calls
from ..llm.limits import BudgetExceeded
from ..llm.types import utcnow
from .context import Ctx, EngineError
from .critique import run_framing
from .round import count_round_calls, new_round, run_round
from .schemas import SEVERITY_RANK, LedgerItem, Point, RoundRecord, Session, UserInput

log = logging.getLogger("idea_council.loop")


def blocking_points(s: Session, max_attempts: int) -> list[Point]:
    """High/fatal points that more desk evidence could still settle."""
    out = []
    for p in s.accepted_points():
        if SEVERITY_RANK[p.severity] < 2 or p.evidence_attempts >= max_attempts:
            continue
        if p.status == "open" or (p.status == "unresolved" and p.settleable_by_desk_research):
            out.append(p)
    return out


def unchecked_points(s: Session) -> list[Point]:
    """High/fatal points the evidence pass never ruled on."""
    return [p for p in s.accepted_points() if SEVERITY_RANK[p.severity] >= 2 and p.status == "open"]


def why_loud(s: Session, r: RoundRecord, stop: StopRule) -> str | None:
    """Why this round keeps the council going; None = a quiet round."""
    bar = r.min_severity or stop.severity_for(r.number)
    if not stop.is_late(r.number):
        return f"round {r.number} still produced {r.new_medium_plus} new point(s) of severity >= {bar}" if r.new_medium_plus else None

    def serious(pid: str) -> bool:
        return SEVERITY_RANK[s.points[pid].severity] >= SEVERITY_RANK[bar]

    ruled = {j.point_id: j.verdict for j in r.judgments}
    confirmed = [pid for pid, verdict in ruled.items() if verdict == "confirmed" and serious(pid)]
    if confirmed:
        return f"round {r.number}'s evidence pass confirmed {', '.join(confirmed)} (severity >= {bar})"
    no_ruling = [ch.point_id for ch in r.challenges if serious(ch.point_id) and ch.point_id not in ruled]
    if no_ruling:
        return f"round {r.number}'s evidence pass gave no ruling on {', '.join(no_ruling)}"
    if r.new_medium_plus and not any(pid in ruled and serious(pid) for pid in r.new_point_ids):
        return f"round {r.number} produced {r.new_medium_plus} new point(s) of severity >= {bar} and none of them was checked"
    return None


def check_exhausted(s: Session, stop: StopRule, max_attempts: int) -> tuple[bool, str]:
    """(exhausted?, human-readable evidence)."""
    quiet_rounds = stop.quiet_rounds
    done = [r for r in s.rounds if r.status in ("complete", "partial")]
    if len(done) < quiet_rounds:
        return False, f"only {len(done)} round(s) so far; need {quiet_rounds} quiet rounds in a row"
    last = done[-quiet_rounds:]
    numbers = [r.number for r in last]
    if any(r.status != "complete" for r in last):
        return False, "a recent round was incomplete, so it cannot count as quiet"
    if numbers != list(range(numbers[0], numbers[0] + quiet_rounds)):
        return False, "recent rounds are not consecutive"
    loud = [why for r in last if (why := why_loud(s, r, stop))]
    if loud:
        return False, loud[-1]
    late = stop.is_late(numbers[-1])
    unchecked = unchecked_points(s) if late else []
    left = {p.id for p in unchecked}
    blocking = [p for p in blocking_points(s, max_attempts) if p.id not in left]
    if blocking:
        return False, ("high/fatal points still open that more evidence could settle: "
                       + ", ".join(p.id for p in blocking))
    span = f"rounds {numbers[0]}-{numbers[-1]}" if len(numbers) > 1 else f"round {numbers[0]}"
    real_world = [p for p in s.accepted_points() if p.needs_real_world_data]
    tail = (f"; {len(real_world)} open item(s) need real-world data ({', '.join(p.id for p in real_world[:8])}): "
            "see their cheapest tests" if real_world else "")
    bar = last[-1].min_severity or stop.severity_for(numbers[-1])
    raised = sum(r.new_medium_plus for r in last)
    if raised:
        rulings = Counter(j.verdict for r in last for j in r.judgments)
        what = (f"{span} raised {raised} new point(s) of severity >= {bar}, but the evidence pass confirmed none "
                f"({rulings.total()} tested: {rulings['refuted']} refuted, {rulings['unresolved']} unresolved, "
                f"{rulings['suggestion']} suggestion(s) or missing detail(s))")
    else:
        what = f"{span} produced 0 new points of severity >= {bar}"
    rest = (f"{len(unchecked)} high/fatal point(s) were NOT checked, so they may still be right: "
            f"{', '.join(p.id for p in unchecked[:12])}{', ...' if len(unchecked) > 12 else ''}"
            if unchecked else "no high/fatal point is left that desk evidence could settle")
    return True, f"{what}; {rest}{tail}."


def apply_user_input(s: Session, ui: UserInput) -> None:
    """Answers and facts become USER FACT ledger items, which outrank model assumptions."""
    round_no = len(s.rounds)
    for qa in ui.answers:
        q, a = qa.get("question", "").strip(), qa.get("answer", "").strip()
        if a:
            text = f"{a} (answer to: {q})" if q else a
            s.ledger.items.append(LedgerItem(id=s.ledger.next_id("F"), kind="user_fact", text=text,
                                             status="validated", round_added=round_no))
    for fact in ui.facts:
        if fact.strip():
            s.ledger.items.append(LedgerItem(id=s.ledger.next_id("F"), kind="user_fact", text=fact.strip(),
                                             status="validated", round_added=round_no))
    pending = [p for p in s.proposals if p.decision == "pending"]
    for p in pending:
        p.decision = "rejected" if ui.proposal_decision == "reject" else "accepted"
    s.user_inputs.append(ui)
    s.open_questions = []


class Runner:
    """Runs a session until it pauses (step mode) or stops. One Runner per run."""

    def __init__(self, c: Ctx):
        self.c = c
        self.stop_requested = False

    @property
    def s(self) -> Session:
        return self.c.session

    def _set_state(self, state: str, reason: str | None = None, evidence: str | None = None) -> None:
        self.s.state = state  # type: ignore[assignment]
        if reason is not None:
            self.s.stop_reason = reason
        if evidence is not None:
            self.s.stop_evidence = evidence
        self.s.updated_at = utcnow()
        self.c.sync_spend()
        self.c.save()
        self.c.emit({"type": "state", "state": state, "stop_reason": self.s.stop_reason,
                     "stop_evidence": self.s.stop_evidence, "calls_used": self.s.calls_used,
                     "cost_usd": self.s.cost_usd, "cost_estimated_usd": self.s.cost_estimated_usd})

    def budget_preflight(self) -> str | None:
        """Refuse to start a round the remaining budget cannot finish."""
        cfg = self.c.cfg
        need = estimate_round_calls(cfg, first_round=not self.s.rounds)["expected"]
        left_session = cfg.budgets.max_calls_per_session - self.c.gw.session_calls
        today = self.c.gw.usage.today()
        left_day = cfg.budgets.max_calls_per_day - today["total"]
        used_providers = {r.provider for r in cfg.roles().values()}
        for name in used_providers:
            prov = cfg.providers[name]
            left_day = min(left_day, prov.max_calls_per_day - today["providers"].get(name, 0))
        if left_session < need:
            return f"the next round needs ~{need} calls but only {left_session} are left in this session's budget"
        if left_day < need:
            return f"the next round needs ~{need} calls but only {max(left_day, 0)} are left in today's budget (UTC)"
        return None

    async def run(self) -> None:
        cfg = self.c.cfg
        self._set_state("running", reason=None, evidence=None)
        self.s.stop_reason = None
        try:
            if not self.s.proposals:
                await run_framing(self.c)
            while True:
                if self.stop_requested:
                    self._set_state("stopped", "stopped by user")
                    return
                if len(self.s.rounds) >= self.s.max_rounds:
                    _, why = check_exhausted(self.s, cfg.stop, cfg.budgets.max_evidence_attempts_per_point)
                    self._set_state("max_rounds", f"reached max_rounds ({self.s.max_rounds})", f"Not exhausted: {why}.")
                    return
                problem = self.budget_preflight()
                if problem:
                    self._set_state("budget", "call budget", problem)
                    return
                await run_round(self.c, new_round(self.c))
                missed = await self.c.gw.spend.settle()
                if missed:
                    self.s.warnings.append(missed)
                    self.c.emit({"type": "warning", "message": missed})
                self.c.sync_spend()
                done, why = check_exhausted(self.s, cfg.stop, cfg.budgets.max_evidence_attempts_per_point)
                if done:
                    self._set_state("exhausted", "exhausted", why)
                    return
                self.c.emit({"type": "progress", "message": f"Not exhausted yet: {why}."})
                if self.s.mode == "step" and not self.stop_requested:
                    self._set_state("awaiting_input", "waiting for your input", why)
                    return
        except BudgetExceeded as e:
            self._finish_partial()
            why = {"cost": "money cap", "paid": "a paid model without a yes"}.get(e.scope, "call budget")
            self._set_state("budget", why, e.message)
        except asyncio.CancelledError:
            self._finish_partial()
            self._set_state("stopped", "stopped by user", "Stopped while a round was running; that round is marked partial.")
        except EngineError as e:
            self._finish_partial()
            self.s.error = str(e)
            self._set_state("error", "error", str(e))
        except Exception as e:  # noqa: BLE001 - surfaced to the UI and log, never silent
            log.exception("session %s crashed", self.s.id)
            self._finish_partial()
            self.s.error = f"{type(e).__name__}: {e}"
            self._set_state("error", "unexpected error", self.s.error)

    def _finish_partial(self) -> None:
        if self.s.rounds and self.s.rounds[-1].status == "running":
            rnd = self.s.rounds[-1]
            rnd.status = "partial"
            rnd.finished_at = utcnow()
            count_round_calls(self.c, rnd)
