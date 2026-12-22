"""Shared fixtures: a council wired to the mock LLM, writing only into tmp_path."""

from __future__ import annotations

import uuid

import pytest

from backend.council_config import load_config
from backend.engine.context import Ctx
from backend.engine.schemas import Session
from backend.llm.gateway import CallLog, Gateway
from backend.llm.limits import UsageTracker
from backend.llm.mock import MockLLM


class FakeClock:
    """Sleeping advances time instantly, so rate limits and backoff cost no real time."""

    def __init__(self):
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += max(seconds, 0.0)


@pytest.fixture
def make_ctx(tmp_path):
    def _make(config: str = "lean", mock: MockLLM | None = None, mode: str = "auto", allow_paid: bool = False,
              **budget_over):
        cfg = load_config(config)
        for k, v in budget_over.items():
            setattr(cfg.budgets, k, v)
        mock = mock or MockLLM()
        events: list[dict] = []
        clock = FakeClock()
        gw = Gateway(cfg, mock, UsageTracker(tmp_path / "usage"), CallLog(tmp_path / "logs"),
                     on_event=events.append, sleep=clock.sleep, clock=clock, allow_paid=allow_paid)
        s = Session(id=str(uuid.uuid4()), config_id=config, mode=mode,
                    idea_original="I want to build a mobile app that finds outdoor pull-up bars on a map, "
                                  "with user-submitted photos and ratings.")
        ctx = Ctx(session=s, cfg=cfg, gw=gw, emit=events.append, save=lambda: None)
        ctx.events = events  # type: ignore[attr-defined]
        ctx.mock = mock  # type: ignore[attr-defined]
        ctx.clock = clock  # type: ignore[attr-defined]
        return ctx
    return _make


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """Tests never see the user's real keys and never call a provider."""
    from backend.manager import Manager

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("LOCAL_ROUTER_API_KEY", raising=False)

    async def _no_status(self):
        return None

    monkeypatch.setattr(Manager, "openrouter_status", _no_status)

    async def _no_prices(self, cfg):
        return {}

    monkeypatch.setattr(Manager, "model_prices", _no_prices)
