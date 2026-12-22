"""Rate limiting and call budgets.

- TokenBucket: per-provider requests-per-minute limiter. Capacity + refill are chosen so
  that no 60-second window can contain more than `rpm` requests.
- UsageTracker: calls per UTC day, per provider and in total, saved to data/usage/usage.db.
- BudgetExceeded: raised before a call that would break a session or daily budget.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, Iterator

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]


class BudgetExceeded(Exception):
    def __init__(self, scope: str, message: str):
        super().__init__(message)
        self.scope = scope  # session | daily | provider_daily
        self.message = message


class TokenBucket:
    def __init__(
        self,
        rpm: int,
        capacity: int | None = None,
        clock: Clock = time.monotonic,
        sleep: Sleep = asyncio.sleep,
    ):
        if rpm < 1:
            raise ValueError("rpm must be >= 1")
        self.capacity = capacity if capacity is not None else max(1, rpm // 10)
        self.capacity = min(self.capacity, rpm)
        # capacity + rate*60 == rpm  ->  at most `rpm` requests in any 60 s window.
        self.rate = max(rpm - self.capacity, 1) / 60.0
        self.tokens = float(self.capacity)
        self._clock = clock
        self._sleep = sleep
        self._last = clock()
        self._lock = asyncio.Lock()

    def _refill(self) -> None:
        now = self._clock()
        self.tokens = min(self.capacity, self.tokens + (now - self._last) * self.rate)
        self._last = now

    def wait_time(self) -> float:
        self._refill()
        if self.tokens >= 1 - 1e-9:  # tolerate float rounding (0.9999999 tokens)
            return 0.0
        return max((1 - self.tokens) / self.rate, 0.001)

    async def acquire(self) -> float:
        """Take one token, sleeping if needed. Returns seconds waited."""
        waited = 0.0
        async with self._lock:  # FIFO-ish: one waiter at a time
            while True:
                delay = self.wait_time()
                if delay <= 0:
                    self.tokens = max(self.tokens - 1, 0.0)
                    return waited
                await self._sleep(delay)
                waited += delay


def utc_day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class UsageTracker:
    """Calls per UTC day and provider, written after every call.

    SQLite, because the web app and the CLI may count at the same time: no count gets lost and nobody has to wait for a file.
    """

    def __init__(self, base_dir: Path, day_fn: Callable[[], str] = utc_day):
        self.path = Path(base_dir) / "usage.db"
        self.day_fn = day_fn

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path, timeout=30)
        try:
            with con:  # commits at the end
                con.execute("CREATE TABLE IF NOT EXISTS calls (day TEXT, provider TEXT, n INTEGER, PRIMARY KEY (day, provider))")
                yield con
        finally:
            con.close()

    def today(self) -> dict:
        day = self.day_fn()
        with self._db() as con:
            providers = dict(con.execute("SELECT provider, n FROM calls WHERE day = ?", (day,)))
        return {"day": day, "total": sum(providers.values()), "providers": providers}

    def check(self, provider: str, provider_limit: int, daily_limit: int) -> None:
        data = self.today()
        if data["total"] >= daily_limit:
            raise BudgetExceeded(
                "daily", f"daily call budget reached ({data['total']}/{daily_limit} calls today, UTC)"
            )
        used = data["providers"].get(provider, 0)
        if used >= provider_limit:
            raise BudgetExceeded(
                "provider_daily",
                f"daily limit for provider '{provider}' reached ({used}/{provider_limit} calls today, UTC)",
            )

    def reconcile(self, provider: str, used: int) -> int:
        """Set today's count for a provider to the provider's own figure. Returns the change."""
        delta = used - self.today()["providers"].get(provider, 0)
        if delta:
            self.add(provider, delta)
        return delta

    def refund(self, provider: str) -> None:
        """Undo one reserved call that never reached a model."""
        self.add(provider, -1)

    def add(self, provider: str, n: int = 1) -> None:
        with self._db() as con:
            con.execute("INSERT INTO calls VALUES (?, ?, ?) ON CONFLICT (day, provider) DO UPDATE SET n = n + excluded.n",
                        (self.day_fn(), provider, n))
