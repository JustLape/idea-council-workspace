"""Runs sessions in the background and connects engine, storage, events and budgets.

One session runs at a time, so two runs can never share (and break) a provider's
rate limit. Runs survive a closed browser tab; a server restart marks running sessions
as `interrupted` (they can be resumed).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from .bus import EventBus
from .council_config import (
    ROOT, config_summary, estimate_round_calls, estimate_session_calls, list_configs, load_config,
)
from .costs import estimate_run_cost, is_free_model, uses_paid_models
from .engine.context import Ctx
from .engine.loop import Runner, apply_user_input
from .engine.schemas import Session, UserInput
from .llm.client import HTTPClient
from .llm.gateway import CallLog, Gateway
from .llm.limits import UsageTracker
from .llm.mock import MockLLM
from .llm.types import utcnow
from .store import SessionStore

log = logging.getLogger("idea_council.manager")
DATA_DIR = ROOT / "data"


class Busy(Exception):
    pass


class SessionCallLog(CallLog):
    """Daily log file plus a per-session file, for the UI's call table."""

    def __init__(self, log_dir: Path, store: SessionStore, session_id: str):
        super().__init__(log_dir)
        self.store, self.session_id = store, session_id

    def write(self, rec) -> None:
        super().write(rec)
        self.store.append_call(self.session_id, rec.model_dump_json())


class Manager:
    def __init__(self, data_dir: Path = DATA_DIR, client_factory: Callable[..., Any] | None = None,
                 sleep=asyncio.sleep, clock=time.monotonic):
        self.data_dir = Path(data_dir)
        self.store = SessionStore(self.data_dir / "sessions")
        self.bus = EventBus()
        self.usage = UsageTracker(self.data_dir / "usage")
        self.log_dir = self.data_dir / "logs"
        self.client_factory = client_factory
        self._sleep, self._clock = sleep, clock
        self.tasks: dict[str, tuple[asyncio.Task, Runner]] = {}
        self._key_cache: tuple[float, dict] | None = None
        self._price_cache: tuple[float, dict] | None = None

    # ------------------------------------------------------------------ startup

    def mark_interrupted(self) -> list[str]:
        out = []
        for meta in self.store.list():
            if meta["state"] == "running":
                s = self.store.load(meta["id"])
                if s:
                    s.state = "interrupted"
                    s.stop_reason = "server restarted during a run"
                    s.stop_evidence = "The server stopped while this session was running. Press Resume to continue."
                    if s.rounds and s.rounds[-1].status == "running":
                        s.rounds[-1].status = "partial"
                    # The call log is written after every call, the session only after every stage.
                    calls = self.store.calls(s.id)
                    s.calls_used = max(s.calls_used, sum(1 for c in calls if c.get("billed", True)))
                    s.cost_usd = max(s.cost_usd, round(sum(c.get("cost_usd") or 0.0 for c in calls), 6))
                    self.store.save(s)
                    out.append(s.id)
        return out

    # ------------------------------------------------------------------ budgets

    def preflight(self, config_id: str, max_rounds: int | None = None,
                  provider_remaining: dict[str, int] | None = None) -> dict[str, Any]:
        """Estimate vs. calls left today. provider_remaining: what providers themselves report as left."""
        cfg = load_config(config_id)
        est = estimate_session_calls(cfg, max_rounds)
        today = self.usage.today()
        left = cfg.budgets.max_calls_per_day - today["total"]
        for name in {r.provider for r in cfg.roles().values()}:
            left = min(left, cfg.providers[name].max_calls_per_day - today["providers"].get(name, 0))
            if provider_remaining and name in provider_remaining:
                left = min(left, provider_remaining[name])
        left = max(left, 0)
        warnings = []
        capped = est["max_rounds"] < est["min_rounds_to_exhaust"]
        if capped:
            warnings.append(f"{est['max_rounds']} round(s) cannot reach 'exhausted' (needs "
                            f"{est['min_rounds_to_exhaust']}+); the run will end on the round limit. Resume adds rounds.")
        # The run needs whichever comes first: exhaustion or the round limit.
        needed = min(est["to_exhaustion_expected"], est["max_rounds_expected"])
        if needed > left:
            warnings.append(
                f"This run needs about {needed} calls, but only {left} are left today (UTC). "
                "It will stop early with reason 'budget'; Resume continues it later."
            )
        if est["first_round"]["expected"] > left:
            warnings.append("Not even one round fits in today's remaining budget.")
        missing_keys = [f"{n}: set {p.api_key_env} in .env" for n, p in cfg.providers.items()
                        if p.enabled and p.kind == "openrouter" and not p.api_key()]
        return {"estimate": est, "calls_left_today": left, "warnings": warnings, "missing_keys": missing_keys,
                "exceeds_daily": needed > left}

    async def openrouter_status(self) -> dict | None:
        """OpenRouter's own view of this key's quota (cached 60 s). None without a key."""
        cfg = load_config()
        prov = cfg.providers.get("openrouter")
        if not prov or not prov.api_key():
            return None
        if self._key_cache and time.time() - self._key_cache[0] < 60:
            return self._key_cache[1]
        client = HTTPClient(cfg.providers, timeout_s=20)
        try:
            status = await client.key_status("openrouter") or {}
        except Exception as e:  # noqa: BLE001 - shown in the UI
            status = {"error": f"{type(e).__name__}: {e}"[:200]}
        finally:
            await client.aclose()
        self._key_cache = (time.time(), status)
        return status

    async def model_prices(self, cfg) -> dict:
        """Live per-token prices from each enabled provider's model list (cached 1 hour)."""
        if self._price_cache and time.time() - self._price_cache[0] < 3600:
            return self._price_cache[1]
        client = HTTPClient(cfg.providers, timeout_s=30)
        try:
            for name, prov in cfg.providers.items():
                if prov.enabled:
                    try:
                        await client.list_models(name)
                    except Exception as e:  # noqa: BLE001 - estimate just marks prices unknown
                        log.warning("could not list models for %s: %s", name, e)
        finally:
            await client.aclose()
        self._price_cache = (time.time(), client.model_prices)
        return client.model_prices

    async def preflight_live(self, config_id: str, max_rounds: int | None = None) -> dict[str, Any]:
        remaining = {}
        cfg = load_config(config_id)
        # OpenRouter's free-request allowance only limits configs that use :free models.
        if any(r.provider == "openrouter" and is_free_model(r.model) for r in cfg.roles().values()):
            free = ((await self.openrouter_status()) or {}).get("free_model_daily_requests") or {}
            if isinstance(free.get("remaining"), int):
                remaining["openrouter"] = free["remaining"]
            if isinstance(free.get("used"), int):
                self.usage.reconcile("openrouter", free["used"])  # OpenRouter's count is the authority
        out = self.preflight(config_id, max_rounds, remaining)
        out["source"] = "openrouter" if remaining else "local count"
        if uses_paid_models(cfg):
            cost = estimate_run_cost(cfg, await self.model_prices(cfg), out["estimate"])
            out["cost"] = cost
            out["paid"] = True
            if cost["unknown_prices"]:
                out["warnings"].append("No live price for: " + ", ".join(cost["unknown_prices"]) + " (estimate too low).")
            if cfg.budgets.max_cost_per_session_usd is None:
                out["warnings"].append("This config uses PAID models and has no money cap (max_cost_per_session_usd).")
            out["warnings"].append(
                f"PAID run: about ${cost['to_exhaustion_usd']:.2f} expected (rough), stops at "
                f"${cfg.budgets.max_cost_per_session_usd or 0:.2f}. Money comes from your OpenRouter credits.")
        return out

    async def usage_report(self) -> dict[str, Any]:
        cfg = load_config()
        today = self.usage.today()
        out: dict[str, Any] = {"today": today, "providers": {}, "daily_limit": cfg.budgets.max_calls_per_day,
                               "running": list(self.tasks)}
        # Show the strictest limit any config sets for a provider (e.g. lean's 50/day free tier),
        # and "enabled" if any config uses it.
        limits: dict[str, int] = {}
        enabled: dict[str, bool] = {}
        for cid in list_configs():
            try:
                c = load_config(cid)
            except Exception:  # noqa: BLE001 - a broken config is reported by /api/configs
                continue
            for name, p in c.providers.items():
                limits[name] = min(limits.get(name, p.max_calls_per_day), p.max_calls_per_day)
                enabled[name] = enabled.get(name, False) or p.enabled
        for name, p in cfg.providers.items():
            out["providers"][name] = {"used": today["providers"].get(name, 0),
                                      "limit": limits.get(name, p.max_calls_per_day),
                                      "enabled": enabled.get(name, p.enabled), "key_present": p.api_key() is not None}
        status = await self.openrouter_status()
        if status is not None:
            out["openrouter_key"] = status
        free = (out.get("openrouter_key") or {}).get("free_model_daily_requests") or {}
        if isinstance(free.get("limit"), int) and "openrouter" in out["providers"]:
            out["providers"]["openrouter"]["limit"] = free["limit"]  # OpenRouter's own number wins
        return out

    # ------------------------------------------------------------------ sessions

    def create(self, idea: str, config_id: str, mode: str = "auto", max_rounds: int | None = None,
               mock: bool = False, paid_ok: bool = False) -> Session:
        if config_id not in list_configs():
            raise ValueError(f"unknown config '{config_id}'")
        cfg = load_config(config_id)
        s = Session(id=str(uuid.uuid4()), config_id=config_id, mode=mode, mock=mock, paid_ok=paid_ok,
                    max_rounds=max_rounds or cfg.budgets.max_rounds, idea_original=idea.strip(),
                    config_snapshot=config_summary(cfg))
        self.store.save(s)
        return s

    def start(self, session_id: str) -> None:
        if self.tasks:
            raise Busy("another session is running; stop it or wait for it to finish")
        s = self.store.load(session_id)
        if s is None:
            raise KeyError(session_id)
        cfg = load_config(s.config_id)
        if s.mock:
            # Fake models cost nothing: no rate limit or daily quota (the per-session cap still applies).
            cfg.providers = {k: v.model_copy(update={"rpm_limit": 600, "max_calls_per_day": 10**6})
                             for k, v in cfg.providers.items()}
            cfg.budgets.max_calls_per_day = 10**6
            client: Any = MockLLM()
        elif self.client_factory:
            client = self.client_factory(cfg)
        else:
            client = HTTPClient(cfg.providers, timeout_s=cfg.budgets.call_timeout_s)

        def emit(ev: dict) -> None:
            self.bus.publish(s.id, ev)

        # Mock runs are counted separately so a demo never uses up the real daily quota.
        usage = UsageTracker(self.data_dir / "usage-mock") if s.mock else self.usage
        log_dir = self.data_dir / "logs-mock" if s.mock else self.log_dir
        gw = Gateway(cfg, client, usage, SessionCallLog(log_dir, self.store, s.id), on_event=emit,
                     session_calls=s.calls_used, session_cost=s.cost_usd,
                     session_cost_estimated=s.cost_estimated_usd, sleep=self._sleep, clock=self._clock,
                     allow_paid=s.paid_ok)

        def save() -> None:
            s.updated_at = utcnow()
            self.store.save(s)

        runner = Runner(Ctx(session=s, cfg=cfg, gw=gw, emit=emit, save=save))
        task = asyncio.create_task(self._run(s, gw, runner, client))
        self.tasks[s.id] = (task, runner)

    async def _run(self, s: Session, gw: Gateway, runner: Runner, client: Any) -> None:
        try:
            if not s.mock:
                await self.preflight_live(s.config_id, s.max_rounds)  # syncs today's count with OpenRouter
                errors = await gw.load_capabilities()
                for prov, err in errors.items():
                    msg = f"Could not list models for provider '{prov}': {err}"
                    s.warnings.append(msg)
                    self.bus.publish(s.id, {"type": "warning", "message": msg})
                for msg in gw.missing_models():
                    s.warnings.append(msg)
                    self.bus.publish(s.id, {"type": "warning", "message": msg + " (its backup will be used)"})
            await runner.run()
        finally:
            self.tasks.pop(s.id, None)
            close = getattr(client, "aclose", None)
            if close:
                await close()
            self.bus.publish(s.id, {"type": "finished", "state": s.state})

    def stop(self, session_id: str) -> bool:
        item = self.tasks.get(session_id)
        if not item:
            return False
        task, runner = item
        runner.stop_requested = True
        task.cancel()
        return True

    def continue_session(self, session_id: str, ui: UserInput) -> Session:
        s = self.store.load(session_id)
        if s is None:
            raise KeyError(session_id)
        if s.state != "awaiting_input":
            raise ValueError(f"session is '{s.state}', not waiting for input")
        apply_user_input(s, ui)
        self.store.save(s)
        self.start(session_id)
        return s

    def resume(self, session_id: str, extra_rounds: int = 2, mode: str | None = None,
               paid_ok: bool = False) -> Session:
        s = self.store.load(session_id)
        if s is None:
            raise KeyError(session_id)
        if s.state in ("running",) or session_id in self.tasks:
            raise Busy("session is already running")
        if s.state == "exhausted" and extra_rounds <= 0:
            raise ValueError("session is exhausted; ask for extra rounds to continue anyway")
        s.paid_ok = paid_ok  # more rounds are more money: the yes for the first run does not cover them
        s.max_rounds = max(s.max_rounds, len(s.rounds) + max(extra_rounds, 1))
        if mode in ("auto", "step"):
            s.mode = mode  # type: ignore[assignment]
        self.store.save(s)
        self.start(session_id)
        return s

    async def shutdown(self) -> None:
        for task, runner in list(self.tasks.values()):
            runner.stop_requested = True
            task.cancel()
        await asyncio.gather(*(t for t, _ in self.tasks.values()), return_exceptions=True)


def round_cost_table(config_id: str) -> dict[str, Any]:
    cfg = load_config(config_id)
    return {"first_round": estimate_round_calls(cfg, True), "later_round": estimate_round_calls(cfg, False)}
