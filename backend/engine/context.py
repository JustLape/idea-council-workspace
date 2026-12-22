"""What every stage needs: the session, config, gateway, and how to report progress."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, TypeVar

from ..council_config import CouncilConfig
from ..llm.gateway import CallResult, Gateway
from ..llm.limits import BudgetExceeded
from .schemas import Session


T = TypeVar("T")


async def run_all(coros: list[Awaitable[T]]) -> list[T]:
    """Run in parallel, then raise the first error, if any (a crash before a budget stop). The others still finish:
    a running call is billed even when it is cancelled, so its answer may as well be kept."""
    results = await asyncio.gather(*coros, return_exceptions=True)
    errors = [r for r in results if isinstance(r, BaseException)]
    if errors:
        raise next((e for e in errors if not isinstance(e, BudgetExceeded)), errors[0])
    return results  # type: ignore[return-value]


class EngineError(Exception):
    """A stage could not continue (e.g. framing failed on every model)."""


@dataclass
class Ctx:
    session: Session
    cfg: CouncilConfig
    gw: Gateway
    emit: Callable[[dict], None]
    save: Callable[[], None]

    def sync_spend(self) -> None:
        """Copy what the gateway counted (calls and dollars) to the session."""
        self.session.calls_used = self.gw.session_calls
        self.session.cost_usd = round(self.gw.spend.total, 6)
        self.session.cost_estimated_usd = round(self.gw.spend.estimated, 6)

    def call_ctx(self, round_no: int, stage: str, seat: str) -> dict[str, Any]:
        return {"session_id": self.session.id, "round": round_no, "stage": stage, "seat": seat}

    def seat_event(self, round_no: int, stage: str, seat: str, status: str, res: CallResult | None = None):
        ev: dict[str, Any] = {"type": "seat", "round": round_no, "stage": stage, "seat": seat, "status": status}
        if res is not None:
            ev.update(res.summary())
            if not res.ok:
                self.session.failures += 1
            if res.substituted:
                self.session.substitutions += 1
        self.emit(ev)

    def stage_event(self, round_no: int, stage: str, status: str, **extra: Any):
        self.emit({"type": "stage", "round": round_no, "stage": stage, "status": status, **extra})
