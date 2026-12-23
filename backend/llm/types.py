"""Shared types for model calls: request, response, error, call record."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

JsonMode = Literal["schema", "object", "prompt"]

ErrorKind = Literal[
    "rate_limit", "server", "timeout", "network", "disconnected", "cancelled", "auth", "payment", "forbidden",
    "bad_request", "unsupported_param", "not_found", "empty", "truncated", "invalid_json",
    "budget", "unknown",
]

RETRYABLE: set[str] = {"rate_limit", "server", "timeout", "network", "disconnected", "empty", "truncated"}
# Model-specific trouble upstream (free endpoints are shared): skip to the next model at once
# and avoid this model for a while, instead of retrying it and burning quota.
MODEL_COOLDOWN_S: dict[str, float] = {"upstream_busy": 120, "unavailable": 900}
# Refusals that never reached a model: not counted against budgets.
NOT_BILLED: set[str] = {"upstream_busy", "unavailable", "rate_limit", "quota", "auth", "payment", "forbidden",
                        "network", "not_found", "unsupported_param"}
# The request reached a model, but no cost came back. OpenRouter lets such a call run on and bills it in full
# (docs, checked 2026-12-22), so it is counted at the most it can cost.
COST_UNKNOWN: set[str] = {"timeout", "disconnected", "cancelled", "empty", "truncated"}
# Failures for which waiting and trying the whole chain again is worth it (they cost nothing).
WAIT_AND_RETRY: set[str] = {"upstream_busy", "unavailable", "rate_limit"}
# Errors where the same provider will refuse a backup model too.
PROVIDER_WIDE: set[str] = {"auth", "payment", "forbidden", "quota"}  # quota = provider's daily allowance used up
# A model that timed out twice is skipped for this long, after a third time twice as long, and so on
# (its calls are billed and slow).
TIMEOUT_COOLDOWN_S = 600.0


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LLMRequest(BaseModel):
    model: str
    provider: str
    messages: list[dict[str, Any]]
    temperature: float | None = 0.5  # None = not sent (the model does not accept it)
    max_tokens: int = 16000
    reasoning_effort: str | None = None  # OpenRouter `reasoning.effort`, only for models that support it
    json_mode: JsonMode = "prompt"
    json_schema: dict[str, Any] | None = None
    schema_name: str = "output"
    web_search: dict[str, Any] | None = None
    timeout_s: float | None = None  # None = budgets.call_timeout_s
    meta: dict[str, Any] = Field(default_factory=dict)  # stage, seat, round: for logs and the mock


class LLMResponse(BaseModel):
    content: str
    answered_model: str | None = None
    upstream_provider: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    finish_reason: str | None = None
    annotations: list[dict[str, Any]] = Field(default_factory=list)  # url_citation objects
    cost: float | None = None


class LLMError(Exception):
    def __init__(
        self,
        kind: ErrorKind,
        message: str,
        status: int | None = None,
        retry_after: float | None = None,
        usage: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.kind = kind
        self.message = message[:400]
        self.status = status
        self.retry_after = retry_after
        # What the provider reported for this failed call: an answer without text is billed too.
        self.cost: float | None = (usage or {}).get("cost")
        self.prompt_tokens: int | None = (usage or {}).get("prompt_tokens")
        self.completion_tokens: int | None = (usage or {}).get("completion_tokens")

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE

    def __str__(self) -> str:
        code = f" {self.status}" if self.status else ""
        return f"{self.kind}{code}: {self.message}"


class LLMClient(Protocol):
    async def complete(self, req: LLMRequest) -> LLMResponse: ...


class CallRecord(BaseModel):
    """One HTTP attempt. Every attempt is logged and shown in the UI; `billed` attempts count in budgets."""

    ts: str = Field(default_factory=utcnow)
    billed: bool = True  # False when the request never reached a model (busy/degraded/network refusal)
    cost_usd: float | None = None  # provider-reported, else tokens x live price
    cost_estimated: bool = False  # True: the call never answered, so cost_usd is the most it can cost
    reasoning_effort: str | None = None
    session_id: str | None = None
    round: int | None = None
    stage: str = ""
    seat: str = ""
    requested_model: str
    provider: str
    answered_model: str | None = None
    upstream_provider: str | None = None
    attempt: int = 1
    is_backup: bool = False
    substituted: bool = False
    json_mode: str = ""
    latency_ms: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    status: Literal["ok", "repaired", "error", "invalid_json"] = "ok"
    error_kind: str | None = None
    error: str | None = None
    http_status: int | None = None
    json_repair: Literal["none", "local", "llm"] = "none"
    web_search: bool = False
