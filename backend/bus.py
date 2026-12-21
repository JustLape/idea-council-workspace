"""In-memory event bus per session, with replay, for the Server-Sent Events stream."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any, AsyncIterator

from .llm.types import utcnow

MAX_EVENTS = 5000


class EventBus:
    def __init__(self) -> None:
        self._events: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._seq: dict[str, int] = defaultdict(int)
        self._cond: dict[str, asyncio.Condition] = {}

    def _condition(self, sid: str) -> asyncio.Condition:
        if sid not in self._cond:
            self._cond[sid] = asyncio.Condition()
        return self._cond[sid]

    def publish(self, sid: str, event: dict[str, Any]) -> None:
        self._seq[sid] += 1
        ev = {"seq": self._seq[sid], "ts": utcnow(), **event}
        buf = self._events[sid]
        buf.append(ev)
        if len(buf) > MAX_EVENTS:
            del buf[: len(buf) - MAX_EVENTS]
        cond = self._condition(sid)

        async def _notify() -> None:
            async with cond:
                cond.notify_all()

        try:
            asyncio.get_running_loop().create_task(_notify())
        except RuntimeError:  # no loop (e.g. sync tests): nothing is waiting
            pass

    def since(self, sid: str, after: int) -> list[dict[str, Any]]:
        return [e for e in self._events.get(sid, []) if e["seq"] > after]

    async def subscribe(self, sid: str, after: int = 0, heartbeat_s: float = 15) -> AsyncIterator[dict | None]:
        """Yields events after `after`; yields None as a heartbeat when idle."""
        cond = self._condition(sid)
        while True:
            pending = self.since(sid, after)
            for ev in pending:
                after = ev["seq"]
                yield ev
            if pending:
                continue
            try:
                async with cond:
                    if not self.since(sid, after):  # checked under the lock: no lost wake-ups
                        await asyncio.wait_for(cond.wait(), timeout=heartbeat_s)
            except asyncio.TimeoutError:
                yield None
