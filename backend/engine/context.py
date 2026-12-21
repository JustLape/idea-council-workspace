"""What every stage needs: the session, config, gateway, and how to report progress."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, TypeVar

from ..council_config import CouncilConfig
from ..llm.gateway import CallResult, Gateway
from .schemas import Session


T = TypeVar("T")


async def run_all(coros: list[Awaitable[T]]) -> list[T]:
    """Run in parallel; on the first error cancel the rest and re-raise that error itself
    (not an ExceptionGroup), so BudgetExceeded and EngineError reach the round loop."""
    try:
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(c) for c in coros]  # type: ignore[arg-type]
    except ExceptionGroup as eg:  # noqa: F821 - builtin in 3.11+
        first = eg.exceptions[0]
        while isinstance(first, ExceptionGroup):  # noqa: F821
            first = first.exceptions[0]
        raise first from None
    return [t.result() for t in tasks]


class EngineError(Exception):
    """A stage could not continue (e.g. framing failed on every model)."""


@dataclass
class Ctx:
    session: Session
    cfg: CouncilConfig
    gw: Gateway
    emit: Callable[[dict], None]
    save: Callable[[], None]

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
