"""The single path every model call goes through.

Per call: budget check -> rate limit (token bucket per provider) -> concurrency cap ->
money reserved (spend.py) -> HTTP attempt -> classify errors -> exponential backoff on 429/5xx/timeouts (honouring
Retry-After) -> one retry -> backup model (marked as a substitution) -> JSON parse,
local repair, one repair call. Every attempt becomes a CallRecord that is logged to
data/logs/, counted in the budgets and pushed to the UI. Nothing fails silently.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, TypeVar

from pydantic import BaseModel

from ..council_config import CouncilConfig, ModelRole
from .limits import BudgetExceeded, Sleep, TokenBucket, UsageTracker, utc_day
from .spend import Spend
from .structured import parse_structured, repair_prompt
from .types import (
    MODEL_COOLDOWN_S, NOT_BILLED, PROVIDER_WIDE, TIMEOUT_COOLDOWN_S, WAIT_AND_RETRY, CallRecord, JsonMode, LLMClient,
    LLMError, LLMRequest, LLMResponse,
)

log = logging.getLogger("idea_council.calls")
T = TypeVar("T", bound=BaseModel)
_DEGRADE: dict[str, JsonMode] = {"schema": "object", "object": "prompt"}


@dataclass
class CallResult:
    ok: bool
    obj: Any = None
    text: str = ""
    requested_model: str = ""
    answered_model: str | None = None
    provider: str = ""
    substituted: bool = False
    error: str | None = None
    error_kind: str | None = None
    annotations: list[dict] = field(default_factory=list)
    records: list[CallRecord] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "status": "ok" if self.ok else "failed",
            "requested_model": self.requested_model,
            "answered_model": self.answered_model,
            "provider": self.provider,
            "substituted": self.substituted,
            "error": self.error,
            "attempts": len(self.records),
        }


class CallLog:
    """Appends CallRecords to data/logs/calls-YYYY-MM-DD.jsonl."""

    def __init__(self, log_dir: Path | None):
        self.log_dir = Path(log_dir) if log_dir else None

    def write(self, rec: CallRecord) -> None:
        line = rec.model_dump_json()
        log.info(
            "call seat=%s stage=%s model=%s answered=%s status=%s %sms %s",
            rec.seat, rec.stage, rec.requested_model, rec.answered_model, rec.status,
            rec.latency_ms, rec.error or "",
        )
        if self.log_dir:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            with open(self.log_dir / f"calls-{utc_day()}.jsonl", "a", encoding="utf-8") as f:
                f.write(line + "\n")


class Gateway:
    def __init__(
        self,
        cfg: CouncilConfig,
        client: LLMClient,
        usage: UsageTracker,
        call_log: CallLog,
        on_event: Callable[[dict], None] | None = None,
        session_calls: int = 0,
        session_cost: float = 0.0,
        session_cost_estimated: float = 0.0,
        sleep: Sleep = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        allow_paid: bool = False,  # a person agreed to spend real money, up to the cap
    ):
        self.cfg = cfg
        self.client = client
        self.usage = usage
        self.call_log = call_log
        self.on_event = on_event or (lambda e: None)
        self.session_calls = session_calls
        self.spend = Spend(cfg, client, clock, self.on_event, session_cost, session_cost_estimated, allow_paid)
        self._timeouts: dict[tuple[str, str], int] = {}
        self._sleep = sleep
        self._sem = asyncio.Semaphore(cfg.budgets.max_parallel)
        self._buckets = {
            name: TokenBucket(p.rpm_limit, clock=clock, sleep=sleep) for name, p in cfg.providers.items()
        }
        self.caps: dict[str, dict[str, list[str]]] = {}
        self._mode_override: dict[tuple[str, str], JsonMode] = {}
        self._clock = clock
        self._cool: dict[tuple[str, str], float] = {}  # (provider, model) -> skip until
        self._cool_reason: dict[tuple[str, str], str] = {}
        self.records: list[CallRecord] = []

    @property
    def session_cost(self) -> float:
        return self.spend.total

    # ------------------------------------------------------------------ capabilities

    async def load_capabilities(self) -> dict[str, str]:
        """Fetch each enabled provider's model list and prices (no model calls). Returns errors by provider."""
        errors: dict[str, str] = {}
        lister = getattr(self.client, "list_models", None)
        for name, prov in self.cfg.providers.items():
            if lister is None or not prov.enabled:
                continue
            try:
                self.caps[name] = await lister(name)
            except Exception as e:  # noqa: BLE001 - reported to the user, not swallowed
                errors[name] = f"{type(e).__name__}: {e}"[:200]
        await self.spend.start()
        return errors

    def missing_models(self) -> list[str]:
        out = []
        for role_id, role in self.cfg.roles().items():
            for model, prov, _ in role.chain():
                if prov in self.caps and model not in self.caps[prov] and not model.startswith("auto"):
                    out.append(f"{role_id}: '{model}' is not offered by provider '{prov}'")
        return out

    def json_mode_for(self, role: ModelRole, model: str, provider: str) -> JsonMode:
        if (provider, model) in self._mode_override:
            return self._mode_override[(provider, model)]
        if role.json_mode != "auto":
            return role.json_mode
        params = self.caps.get(provider, {}).get(model)
        if params is None:
            return "object" if self.cfg.providers[provider].kind != "openrouter" else "prompt"
        if "structured_outputs" in params:
            return "schema"
        if "response_format" in params:
            return "object"
        return "prompt"

    def _known(self, provider: str, model: str) -> bool:
        """True if the provider's model list gave this model's supported parameters."""
        return bool(self.caps.get(provider, {}).get(model))

    def _supports(self, provider: str, model: str, param: str) -> bool:
        """True if the provider's model list says the model accepts this request parameter."""
        return param in (self.caps.get(provider, {}).get(model) or [])

    # ------------------------------------------------------------------ core

    def _budget_check(self, provider: str) -> None:
        b = self.cfg.budgets
        if self.session_calls >= b.max_calls_per_session:
            raise BudgetExceeded(
                "session", f"session call budget reached ({self.session_calls}/{b.max_calls_per_session})"
            )
        self.usage.check(provider, self.cfg.providers[provider].max_calls_per_day, b.max_calls_per_day)

    def _record(self, rec: CallRecord, mine: list[CallRecord] | None = None) -> None:
        self.records.append(rec)
        if mine is not None:
            mine.append(rec)
        self.call_log.write(rec)
        self.on_event({"type": "call", "record": rec.model_dump()})

    def _backoff(self, attempt: int, err: LLMError) -> float:
        b = self.cfg.budgets
        if err.retry_after is not None:
            return min(err.retry_after, b.backoff_max_s)
        return min(b.backoff_base_s * (2 ** (attempt - 1)) + random.uniform(0, 0.5), b.backoff_max_s)

    async def _attempt(self, req: LLMRequest, rec: CallRecord) -> LLMResponse:
        self.spend.permit(req)
        self._budget_check(req.provider)
        await self._buckets[req.provider].acquire()
        async with self._sem:
            worst = self.spend.worst_case(req)
            await self.spend.reserve(worst)  # may wait for running calls, whose real cost is usually lower
            try:
                self._budget_check(req.provider)  # re-check: parallel calls may have used it up
                # Count the call first (parallel calls must not overshoot the budget) and refund it
                # if the request never reached a model: OpenRouter does not bill those (seen 2026-12-21).
                self.session_calls += 1
                self.usage.add(req.provider)
                return await self._send(req, rec, worst)
            finally:
                self.spend.release(worst)

    async def _send(self, req: LLMRequest, rec: CallRecord, worst: float | None) -> LLMResponse:
        start = time.perf_counter()
        limit = req.timeout_s or self.cfg.budgets.call_timeout_s
        reply: LLMResponse | LLMError
        cancelled: asyncio.CancelledError | None = None
        try:
            reply = await asyncio.wait_for(self.client.complete(req), timeout=limit + 5)
        except asyncio.TimeoutError:
            reply = LLMError("timeout", f"no answer within {limit:.0f}s")
        except asyncio.CancelledError as e:
            # Stop button. The model runs on and the call is billed, so it is counted and logged like any other.
            reply, cancelled = LLMError("cancelled", "stopped while the model was answering"), e
        except LLMError as e:
            reply = e
        rec.latency_ms = int((time.perf_counter() - start) * 1000)
        self.spend.charge(rec, req, reply, worst)
        if isinstance(reply, LLMResponse):
            return reply
        rec.status, rec.error_kind, rec.error, rec.http_status = "error", reply.kind, str(reply), reply.status
        if reply.kind in NOT_BILLED:
            rec.billed = False
            self.session_calls -= 1
            self.usage.refund(req.provider)
        if cancelled is not None:
            self._record(rec)
            raise cancelled
        raise reply

    async def call(
        self,
        role: ModelRole,
        messages: list[dict[str, Any]],
        out_cls: type[T] | None,
        ctx: dict[str, Any],
        example: str = "",
        web_search: dict[str, Any] | None = None,
    ) -> CallResult:
        """Call a role's model (then its backup). With out_cls, returns a validated object."""
        chain = role.chain()
        result = CallResult(ok=False, requested_model=role.model, provider=role.provider)
        provider_dead: set[str] = set()
        last_err: LLMError | None = None
        mine: list[CallRecord] = []
        result.records = mine
        waits = [0.0, *self.cfg.budgets.upstream_patience_s]

        for n_wait, wait in enumerate(waits):
            candidates = chain
            if wait:
                # Every model was busy or down upstream. Those refusals cost nothing, so wait and retry.
                self.on_event({"type": "waiting", "seconds": wait, **ctx,
                               "reason": f"all models for this step are busy upstream ({last_err})"[:240]})
                await self._sleep(wait)
                for model, provider, _ in chain:
                    self._cool.pop((provider, model), None)
            else:
                now = self._clock()
                cooling = [c for c in chain if self._cool.get((c[1], c[0]), 0) > now]
                if cooling and len(cooling) < len(chain):
                    for model, provider, _ in cooling:
                        self.on_event({"type": "skip", "model": model, "provider": provider, **ctx,
                                       "reason": self._cool_reason.get((provider, model), "recent upstream failure")})
                    candidates = [c for c in chain if c not in cooling]

            for model, provider, is_backup in candidates:
                if provider in provider_dead or not self.cfg.providers[provider].enabled:
                    continue
                mode = self.json_mode_for(role, model, provider) if out_cls else "prompt"
                effort = role.reasoning_effort if self._supports(provider, model, "reasoning") else None
                # Some models (e.g. OpenAI and Anthropic reasoning models) reject temperature; with
                # require_parameters that makes OpenRouter find no endpoint at all (404).
                temperature = None if self._known(provider, model) and not self._supports(
                    provider, model, "temperature") else role.temperature
                convo = list(messages)
                attempt = 0
                repaired_once = False
                while True:
                    attempt += 1
                    req = LLMRequest(
                        model=model, provider=provider, messages=convo, temperature=temperature,
                        max_tokens=role.max_tokens, reasoning_effort=effort, json_mode=mode,
                        json_schema=out_cls.model_json_schema() if out_cls and mode == "schema" else None,
                        schema_name=(out_cls.__name__ if out_cls else "output"),
                        web_search=web_search, timeout_s=role.timeout_s, meta=dict(ctx),
                    )
                    rec = CallRecord(
                        session_id=ctx.get("session_id"), round=ctx.get("round"), stage=ctx.get("stage", ""),
                        seat=ctx.get("seat", ""), requested_model=model, provider=provider, attempt=attempt,
                        is_backup=is_backup, substituted=is_backup, json_mode=mode,
                        web_search=bool(web_search), reasoning_effort=effort,
                    )
                    try:
                        resp = await self._attempt(req, rec)
                    except BudgetExceeded as e:
                        if e.scope == "provider_daily":
                            provider_dead.add(provider)
                            last_err = LLMError("budget", e.message)
                            break
                        raise
                    except LLMError as e:
                        self._record(rec, mine)
                        last_err = e
                        if e.kind == "unsupported_param" and mode in _DEGRADE:
                            mode = _DEGRADE[mode]
                            self._mode_override[(provider, model)] = mode
                            continue
                        if e.kind == "truncated":
                            # The model spent its whole output budget (usually on reasoning). Repeating the
                            # same request would just be billed again: retry once with less reasoning.
                            if effort not in (None, "low") and attempt <= self.cfg.budgets.max_retries:
                                effort = "low"
                                continue
                            break
                        if e.kind == "timeout":
                            # A timed-out call is billed, and the same model is usually just as slow on a
                            # retry: move to the next model. After two timeouts, skip the model for a while.
                            n = self._timeouts[(provider, model)] = self._timeouts.get((provider, model), 0) + 1
                            if n >= 2:
                                self._cool[(provider, model)] = self._clock() + TIMEOUT_COOLDOWN_S * (n - 1)
                                self._cool_reason[(provider, model)] = f"timed out {n} times"
                            break
                        if e.retryable and attempt <= self.cfg.budgets.max_retries:
                            await self._sleep(self._backoff(attempt, e))
                            continue
                        if e.kind in PROVIDER_WIDE:
                            provider_dead.add(provider)
                        if e.kind in MODEL_COOLDOWN_S:
                            self._cool[(provider, model)] = self._clock() + MODEL_COOLDOWN_S[e.kind]
                            self._cool_reason[(provider, model)] = f"{e.kind}: {str(e)[:120]}"
                        break

                    rec.answered_model = resp.answered_model or model
                    rec.upstream_provider = resp.upstream_provider
                    if out_cls is None:
                        self._record(rec, mine)
                        return self._success(result, resp, None, model, provider, is_backup)
                    obj, perr, local = parse_structured(resp.content, out_cls)
                    if obj is not None:
                        rec.status = "repaired" if (local or repaired_once) else "ok"
                        rec.json_repair = "llm" if repaired_once else ("local" if local else "none")
                        self._record(rec, mine)
                        return self._success(result, resp, obj, model, provider, is_backup)
                    rec.status, rec.error_kind, rec.error = "invalid_json", "invalid_json", perr
                    self._record(rec, mine)
                    last_err = LLMError("invalid_json", perr or "invalid JSON")
                    if repaired_once:
                        break
                    repaired_once = True
                    convo = list(messages) + [
                        {"role": "assistant", "content": resp.content[:8000]},
                        {"role": "user", "content": repair_prompt(perr or "invalid JSON", example)},
                    ]

            if last_err is None or last_err.kind not in WAIT_AND_RETRY or n_wait == len(waits) - 1:
                break
            if all(p in provider_dead for _, p, _ in chain):
                break

        if last_err is not None and last_err.kind == "quota" and all(p in provider_dead for _, p, _ in candidates):
            # Every provider this role can use says today's allowance is gone: stop cleanly as a budget stop.
            raise BudgetExceeded("provider_quota", f"provider daily quota used up ({last_err})")
        result.error = str(last_err) if last_err else "no usable model (provider disabled?)"
        result.error_kind = last_err.kind if last_err else "unknown"
        self.on_event({"type": "role_failed", "ctx": ctx, "error": result.error})
        return result

    def _success(self, result: CallResult, resp, obj, model: str, provider: str, is_backup: bool) -> CallResult:
        result.ok = True
        result.obj = obj
        result.text = resp.content
        result.answered_model = resp.answered_model or model
        result.provider = provider
        result.substituted = is_backup
        result.annotations = resp.annotations
        if is_backup:
            self.on_event({"type": "substitution", "requested": result.requested_model, "used": model,
                           "provider": provider})
        return result


def dump_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)
