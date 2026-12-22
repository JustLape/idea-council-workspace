"""One session's money: a person's yes, what its calls cost, what running calls may still cost, and the cap.

- Nothing that costs money is sent unless whoever started the run passed a person's yes on (`allow_paid`).
- An answer costs what the provider reports (`usage.cost`), else tokens x live price.
- A call that reached a model but never answered (timeout, lost connection, Stop) is still billed in full:
  OpenRouter lets a non-streaming call run on (docs, checked 2026-12-22). It counts at the most it can cost,
  marked as an estimate. Leaving these out made a run with a $1 cap spend about $1.24 on 2026-12-21.
- That same maximum is reserved before a call starts, so parallel calls cannot pass the cap together.
- After each round `settle` compares the count with OpenRouter's own counter, which knows best.
"""

from __future__ import annotations

import asyncio
import json
import math
from typing import Any, Callable

from ..costs import call_cost, is_free_model, price_of
from ..council_config import CouncilConfig
from .limits import BudgetExceeded
from .types import COST_UNKNOWN, CallRecord, LLMError, LLMRequest, LLMResponse

# Prompt size before a model has answered once; afterwards its own highest ratio is used. (Seen: 0.2-0.5 for most
# models; GPT-6 Luna Pro reads the prompt several times and bills each pass.)
TOKENS_PER_CHAR = 0.5
# An unanswered call may run on for minutes before it is billed. After this long OpenRouter's counter has it, once it
# has also caught up with the answered calls: on 2026-12-22 it was still behind 17 minutes after a timeout.
SETTLE_S = 600.0


class Spend:
    def __init__(self, cfg: CouncilConfig, client: Any, clock: Callable[[], float],
                 on_event: Callable[[dict], None], spent: float = 0.0, estimated: float = 0.0,
                 allow_paid: bool = False):
        self.cfg, self.client, self._clock, self._on_event = cfg, client, clock, on_event
        self.allow_paid = allow_paid
        self.total = spent  # dollars, estimates included
        self.estimated = estimated  # the part of `total` that is the worst case of unanswered calls
        self._before, self._before_estimated = spent, estimated  # from earlier runs of a resumed session
        self._exact = 0.0  # reported costs of this run
        self._last_unanswered = 0.0
        self._reserved = 0.0  # the most the running calls can cost
        self._running = 0
        self._freed = asyncio.Event()
        self._tokens_per_char: dict[tuple[str, str], float] = {}
        self._counter_start: float | None = None
        self._counted_by = next((n for n, p in cfg.providers.items() if p.kind == "openrouter" and p.enabled), None)

    @property
    def cap(self) -> float | None:
        return self.cfg.budgets.max_cost_per_session_usd

    # ------------------------------------------------------------------ one call

    def permit(self, req: LLMRequest) -> None:
        """The last door before money is spent. The CLI and the web app ask first; this also holds for a paid
        backup of a free model, and for a script that forgot to ask."""
        if self.allow_paid or not getattr(self.client, "costs_money", True):
            return
        if req.web_search or not is_free_model(req.model):
            raise BudgetExceeded("paid", f"{'a web search with ' if req.web_search else ''}{req.model} costs real "
                                         "money, and nobody has agreed to that for this run")

    @staticmethod
    def _chars(req: LLMRequest) -> int:
        return (sum(len(str(m.get("content", ""))) for m in req.messages)
                + (len(json.dumps(req.json_schema)) if req.json_schema else 0))

    def worst_case(self, req: LLMRequest) -> float | None:
        """The most this request can cost: its prompt plus the longest answer allowed, at the price of the
        model's dearest host. None if the price is unknown (a local router)."""
        price = (price_of(getattr(self.client, "top_prices", {}), req.provider, req.model)
                 or price_of(getattr(self.client, "model_prices", {}), req.provider, req.model))
        ratio = self._tokens_per_char.get((req.provider, req.model), TOKENS_PER_CHAR)
        return call_cost(price, math.ceil(self._chars(req) * ratio), req.max_tokens)

    async def reserve(self, worst: float | None) -> None:
        """Wait until the cap has room for a call that may cost `worst`; running calls usually turn out cheaper
        than reserved. Raises BudgetExceeded when nothing is running and there is still no room."""
        need = worst or 0.0
        while self.cap is not None and (self.total >= self.cap
                                        or self.total + self._reserved + need > self.cap + 1e-9):
            if not self._running:
                raise BudgetExceeded("cost", f"session money cap reached (${self.total:.4f} of ${self.cap:.2f} spent"
                                     + (f"; the next call could cost up to ${need:.4f})" if need else ")"))
            self._freed.clear()
            await self._freed.wait()
        self._reserved += need
        self._running += 1

    def release(self, worst: float | None) -> None:
        self._running -= 1
        self._reserved = self._reserved - (worst or 0.0) if self._running else 0.0
        self._freed.set()

    def charge(self, rec: CallRecord, req: LLMRequest, reply: LLMResponse | LLMError, worst: float | None) -> None:
        """Count what this attempt cost. `reply` is the answer, or the error that came instead."""
        if isinstance(reply, LLMError) and reply.cost is None and reply.kind not in COST_UNKNOWN:
            return  # refused before a model ran, or a provider error, which OpenRouter does not bill
        rec.prompt_tokens, rec.completion_tokens = reply.prompt_tokens, reply.completion_tokens
        cost = reply.cost
        if cost is None:
            cost = call_cost(price_of(getattr(self.client, "model_prices", {}), req.provider, req.model),
                             reply.prompt_tokens, reply.completion_tokens)
        if cost is None:
            cost, rec.cost_estimated = worst, bool(worst)
        if reply.prompt_tokens:
            key, ratio = (req.provider, req.model), reply.prompt_tokens / max(self._chars(req), 1)
            self._tokens_per_char[key] = max(self._tokens_per_char.get(key, 0.0), ratio)
        if cost is None:
            return  # unknown price (a local router)
        rec.cost_usd = float(cost)
        self.total += rec.cost_usd
        if rec.cost_estimated:
            self.estimated += rec.cost_usd
            self._last_unanswered = self._clock()
        else:
            self._exact += rec.cost_usd

    # ------------------------------------------------------------------ the provider's own counter

    async def start(self) -> None:
        """Before the first call of a paid run: read the dearest host's prices and OpenRouter's counter."""
        if self.cap is None or self._counted_by is None:
            return
        load = getattr(self.client, "load_top_prices", None)
        if load is not None:
            models = sorted({m for r in self.cfg.roles().values() for m, prov, _ in r.chain()
                             if prov == self._counted_by and not is_free_model(m)})
            failed = await load(self._counted_by, models)
            if failed:
                self._warn(f"No host prices for {', '.join(failed)}: the money cap uses their list price instead.")
        self._counter_start = await self._read_counter()

    async def settle(self) -> str | None:
        """Compare our count with OpenRouter's. It wins when it shows more, and it replaces our estimates once the
        unanswered calls must have been billed. Returns a warning when our count was too low."""
        if self._counter_start is None:
            return None
        now = await self._read_counter()
        if now is None:
            return None
        real = self._before + now - self._counter_start
        if real > self.total:
            missed, self.total = real - self.total, real
            return (f"OpenRouter billed ${missed:.4f} more than this app had counted (or something else used the "
                    "same key). Its figure is used from here on.") if missed > 0.001 else None
        caught_up = real >= self._before + self._exact - 1e-4
        if caught_up and self.estimated > self._before_estimated and self._clock() - self._last_unanswered > SETTLE_S:
            self.total, self.estimated = max(real, self._before + self._exact), self._before_estimated
        return None

    async def _read_counter(self) -> float | None:
        """Dollars this key has ever spent, by OpenRouter's count."""
        read = getattr(self.client, "key_status", None)
        if read is None:
            return None
        try:
            status = await read(self._counted_by) or {}
        except Exception as e:  # noqa: BLE001 - shown to the user; our own count goes on
            status = {"error": f"{type(e).__name__}: {e}"[:200]}
        if status.get("error"):
            self._warn(f"OpenRouter's spend counter could not be read ({status['error']}); using this app's own count.")
        usage = status.get("usage")
        return float(usage) if isinstance(usage, (int, float)) else None

    def _warn(self, message: str) -> None:
        self._on_event({"type": "warning", "message": message})
