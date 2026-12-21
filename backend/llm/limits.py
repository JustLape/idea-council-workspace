"""Rate limiting and call budgets.

- TokenBucket: per-provider requests-per-minute limiter. Capacity + refill are chosen so
  that no 60-second window can contain more than `rpm` requests.
- UsageTracker: calls per UTC day, per provider and in total, saved to data/usage/.
- BudgetExceeded: raised before a call that would break a session or daily budget.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable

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
    """Calls per UTC day. One small JSON file per day; written after every call."""

    def __init__(self, base_dir: Path, day_fn: Callable[[], str] = utc_day):
        self.base_dir = Path(base_dir)
        self.day_fn = day_fn
        self._cache_day: str | None = None
        self._data: dict = {}

    def _path(self, day: str) -> Path:
        return self.base_dir / f"{day}.json"

    def _load(self) -> dict:
        day = self.day_fn()
        if self._cache_day != day:
            path = self._path(day)
            try:
                self._data = json.loads(path.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError):
                self._data = {"day": day, "total": 0, "providers": {}}
            self._cache_day = day
        return self._data

    def today(self) -> dict:
        data = self._load()
        return {"day": data["day"], "total": data["total"], "providers": dict(data["providers"])}

    def check(self, provider: str, provider_limit: int, daily_limit: int) -> None:
        data = self._load()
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
        delta = used - self._load()["providers"].get(provider, 0)
        if delta:
            self.add(provider, delta)
        return delta

    def refund(self, provider: str) -> None:
        """Undo one reserved call that never reached a model."""
        self.add(provider, -1)

    def add(self, provider: str, n: int = 1) -> None:
        data = self._load()
        data["total"] += n
        data["providers"][provider] = data["providers"].get(provider, 0) + n
        self.base_dir.mkdir(parents=True, exist_ok=True)
        path = self._path(data["day"])
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
