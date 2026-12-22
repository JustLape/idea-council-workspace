"""OpenAI-compatible HTTP client for OpenRouter and local routers (e.g. FreeLLMAPI).

API keys are read from the environment at call time and only ever placed in the
Authorization header. They are never logged, stored or put into error messages.
"""

from __future__ import annotations

import asyncio
import json
import time
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from ..council_config import ProviderConfig
from .types import LLMError, LLMRequest, LLMResponse

APP_TITLE = "Idea Council"
_JSON_PARAM_HINTS = ("response_format", "json_schema", "structured", "json mode", "json_object",
                     # OpenRouter, when require_parameters finds no provider accepting every parameter sent
                     "can handle the requested parameters")


def _retry_after(headers: httpx.Headers) -> float | None:
    """Seconds to wait, from Retry-After (seconds or HTTP date) or X-RateLimit-Reset (ms epoch)."""
    value = headers.get("retry-after")
    if value:
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
            except (TypeError, ValueError):
                pass
    reset = headers.get("x-ratelimit-reset")
    if reset:
        try:
            ts = float(reset)
            ts = ts / 1000 if ts > 1e11 else ts
            return max(0.0, ts - time.time())
        except ValueError:
            pass
    return None


def _error_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            msg = str(err.get("message") or err)
            raw = (err.get("metadata") or {}).get("raw") if isinstance(err.get("metadata"), dict) else None
            return f"{msg} ({str(raw)[:150]})" if raw else msg
        if err:
            return str(err)
    except (json.JSONDecodeError, ValueError):
        pass
    return resp.text[:300] or resp.reason_phrase


# Wording seen in daily-quota 429s: OpenRouter free tier ("free-models-per-day"; exact text unverified)
# and FreeLLMAPI ("quota_exceeded").
_QUOTA_HINTS = ("per-day", "per day", "daily", "quota")
# Seen 2026-12-21 on OpenRouter free endpoints: "DEGRADED function cannot be invoked".
_UNAVAILABLE_HINTS = ("degraded", "cannot be invoked", "no endpoints", "temporarily unavailable", "overloaded")


def classify_status(status: int, message: str) -> str:
    low = message.lower()
    if status in (400, 404, 422) and any(h in low for h in _JSON_PARAM_HINTS):
        return "unsupported_param"
    if status == 429 and any(h in low for h in _QUOTA_HINTS):
        return "quota"  # a daily allowance, not a short rate limit: retrying today cannot help
    if status == 429 and "upstream" in low:
        return "upstream_busy"  # the shared free endpoint is busy, not this account
    if status in (400, 404, 502, 503) and any(h in low for h in _UNAVAILABLE_HINTS):
        return "unavailable"
    return {
        400: "bad_request", 401: "auth", 402: "payment", 403: "forbidden", 404: "not_found",
        408: "timeout", 413: "bad_request", 422: "bad_request", 429: "rate_limit",
    }.get(status, "server" if status >= 500 else "unknown")


class HTTPClient:
    """Sends chat-completion requests to the configured providers."""

    costs_money = True

    def __init__(self, providers: dict[str, ProviderConfig], timeout_s: float = 180):
        self.providers = providers
        self.timeout_s = timeout_s
        self._clients: dict[str, httpx.AsyncClient] = {}
        self.model_prices: dict[str, dict[str, tuple[float, float]]] = {}  # filled by list_models
        self.top_prices: dict[str, dict[str, tuple[float, float]]] = {}  # filled by load_top_prices

    def _client(self, name: str) -> httpx.AsyncClient:
        if name not in self._clients:
            prov = self.providers[name]
            self._clients[name] = httpx.AsyncClient(
                base_url=prov.base_url, timeout=httpx.Timeout(self.timeout_s, connect=15)
            )
        return self._clients[name]

    def _headers(self, prov: ProviderConfig) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = prov.api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if prov.kind == "openrouter":
            headers["HTTP-Referer"] = "http://localhost"
            headers["X-OpenRouter-Title"] = APP_TITLE
            headers["X-OpenRouter-App-Visibility"] = "hidden"
        return headers

    def build_payload(self, req: LLMRequest, prov: ProviderConfig) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": req.model,
            "messages": req.messages,
            "max_tokens": req.max_tokens,
        }
        if req.temperature is not None:
            payload["temperature"] = req.temperature
        if req.json_mode == "schema" and req.json_schema:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": req.schema_name, "strict": False, "schema": req.json_schema},
            }
        elif req.json_mode == "object":
            payload["response_format"] = {"type": "json_object"}
        if prov.kind == "openrouter":
            if req.json_mode in ("schema", "object"):
                # Otherwise the schema can be silently dropped by providers that lack it.
                payload["provider"] = {"require_parameters": True}
            if req.reasoning_effort:
                payload["reasoning"] = {"effort": req.reasoning_effort}
            if req.web_search:
                plugin = {"id": "web", **{k: v for k, v in req.web_search.items() if v is not None}}
                payload["plugins"] = [plugin]
        return payload

    async def complete(self, req: LLMRequest) -> LLMResponse:
        prov = self.providers.get(req.provider)
        if prov is None:
            raise LLMError("bad_request", f"unknown provider '{req.provider}'")
        if prov.kind == "openrouter" and not prov.api_key():
            raise LLMError("auth", f"no API key: set {prov.api_key_env} in .env")
        limit = req.timeout_s or self.timeout_s
        try:
            resp = await self._client(req.provider).post(
                "/chat/completions", headers=self._headers(prov), json=self.build_payload(req, prov),
                timeout=httpx.Timeout(limit, connect=15),
            )
        except (httpx.ReadTimeout, httpx.WriteTimeout) as e:
            raise LLMError("timeout", f"no answer within {limit:.0f}s ({type(e).__name__})") from None
        except (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, httpx.DecodingError) as e:
            # Broke off after sending: the model may well finish, and the call is billed.
            raise LLMError("disconnected", f"connection lost: {type(e).__name__}: {e}"[:300]) from None
        except httpx.HTTPError as e:  # could not connect: nothing was sent
            raise LLMError("network", f"{type(e).__name__}: {e}"[:300]) from None

        if resp.status_code >= 400:
            msg = _error_message(resp)
            raise LLMError(classify_status(resp.status_code, msg), msg, resp.status_code, _retry_after(resp.headers))
        return self.parse_response(resp)

    @staticmethod
    def parse_response(resp: httpx.Response) -> LLMResponse:
        try:
            data = resp.json()
        except (json.JSONDecodeError, ValueError):
            raise LLMError("server", "response was not JSON", resp.status_code) from None
        if not isinstance(data, dict):
            raise LLMError("server", "response was not a JSON object", resp.status_code)
        usage = data.get("usage") or {}  # read first: an answer without text is billed too
        if data.get("error") and not data.get("choices"):
            err = data["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            code = err.get("code") if isinstance(err, dict) else None
            status = code if isinstance(code, int) else None
            raise LLMError(classify_status(status or 500, str(msg)), str(msg), status, usage=usage)
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("empty", "response had no choices", resp.status_code, usage=usage)
        choice = choices[0]
        if choice.get("error"):
            err = choice["error"]
            code = err.get("code") if isinstance(err, dict) else None
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise LLMError(classify_status(code if isinstance(code, int) else 500, msg), msg, code, usage=usage)
        message = choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, list):  # content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        content = (content or "").strip()
        finish = choice.get("finish_reason")
        if not content:
            kind = "truncated" if finish == "length" else "empty"
            raise LLMError(kind, f"model returned no text (finish_reason={finish})", resp.status_code, usage=usage)

        routed = resp.headers.get("x-routed-via")  # FreeLLMAPI: "<platform>/<model>"
        answered = data.get("model") or (routed.split("/", 1)[1] if routed and "/" in routed else None)
        upstream = data.get("provider") or (routed.split("/", 1)[0] if routed else None)
        annotations = [
            a.get("url_citation", a)
            for a in (message.get("annotations") or [])
            if isinstance(a, dict) and a.get("type") == "url_citation"
        ]
        return LLMResponse(
            content=content,
            answered_model=answered,
            upstream_provider=upstream,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            finish_reason=finish,
            annotations=annotations,
            cost=usage.get("cost"),
        )

    async def list_models(self, provider: str) -> dict[str, list[str]]:
        """Model id -> supported_parameters (empty list when the router does not say)."""
        prov = self.providers[provider]
        resp = await self._client(provider).get("/models", headers=self._headers(prov))
        resp.raise_for_status()
        data = resp.json()
        items = data.get("data", data) if isinstance(data, dict) else data
        prices = self.model_prices.setdefault(provider, {})
        for m in items:
            p = m.get("pricing") if isinstance(m, dict) else None
            try:
                prices[m["id"]] = (float(p["prompt"]), float(p["completion"]))
            except (TypeError, KeyError, ValueError):
                pass
        return {
            m["id"]: list(m.get("supported_parameters") or [])
            for m in items if isinstance(m, dict) and "id" in m
        }

    async def load_top_prices(self, provider: str, models: list[str]) -> list[str]:
        """The price of each model's dearest host. OpenRouter picks the host per request, and the hosts of one
        model differ up to 35x (seen 2026-12-22), so the list price does not bound a call's cost.
        Returns the models whose hosts could not be read."""
        top = self.top_prices.setdefault(provider, {})

        async def one(model: str) -> None:
            resp = await self._client(provider).get(
                f"/models/{model}/endpoints", headers=self._headers(self.providers[provider]), timeout=20)
            resp.raise_for_status()
            prices = [e["pricing"] for e in resp.json()["data"]["endpoints"]]
            top[model] = (max(float(p["prompt"]) for p in prices), max(float(p["completion"]) for p in prices))

        done = await asyncio.gather(*(one(m) for m in models), return_exceptions=True)
        return [m for m, r in zip(models, done) if isinstance(r, Exception)]

    async def key_status(self, provider: str) -> dict[str, Any] | None:
        """OpenRouter key quota (GET /key). Only non-secret fields are returned."""
        prov = self.providers[provider]
        if prov.kind != "openrouter" or not prov.api_key():
            return None
        resp = await self._client(provider).get("/key", headers=self._headers(prov), timeout=20)
        if resp.status_code >= 400:
            return {"error": f"{resp.status_code}: {_error_message(resp)[:200]}"}
        d = resp.json().get("data", {})
        keep = ("is_free_tier", "free_model_daily_requests", "usage", "usage_daily", "limit", "limit_remaining")
        return {k: d.get(k) for k in keep}

    async def aclose(self) -> None:
        for c in self._clients.values():
            await c.aclose()
        self._clients.clear()
