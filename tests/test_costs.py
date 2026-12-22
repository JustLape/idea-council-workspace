"""Money: per-call cost, the per-session money cap, run estimates and paid-run confirmation."""

from backend.costs import TYPICAL_COMPLETION_TOKENS, call_cost, estimate_run_cost, is_free_model, price_of, uses_paid_models
from backend.council_config import estimate_session_calls, load_config
from backend.engine.loop import Runner
from backend.llm.mock import MockLLM


class PricedMock(MockLLM):
    """Reports a cost on every successful call, like OpenRouter's usage.cost. The price itself is unknown, so
    nothing can be reserved: calls that already run may still pass the cap (test_spend.py has known prices)."""

    def __init__(self, cost: float, **kw):
        super().__init__(**kw)
        self.cost = cost

    async def complete(self, req):
        resp = await super().complete(req)
        resp.cost = self.cost
        return resp


async def test_money_cap_stops_the_session(make_ctx):
    c = make_ctx(mock=PricedMock(0.05), max_cost_per_session_usd=0.30)
    await Runner(c).run()
    s = c.session
    assert s.state == "budget" and "money cap" in s.stop_evidence
    assert 0.30 <= s.cost_usd < 0.30 + 0.05 * c.cfg.budgets.max_parallel + 1e-9  # parallel calls may finish
    assert all(r.cost_usd == 0.05 for r in c.gw.records if r.status in ("ok", "repaired"))


async def test_cost_from_tokens_when_provider_does_not_report(make_ctx):
    c = make_ctx(config="paid")  # paid chairman: free models always cost 0
    c.gw.client.model_prices = {"openrouter": {c.cfg.chairman.model: (1e-6, 2e-6)}}
    from backend.engine.critique import run_framing

    await run_framing(c)
    rec = c.gw.records[-1]
    expected = rec.prompt_tokens * 1e-6 + rec.completion_tokens * 2e-6
    assert rec.cost_usd is not None and abs(rec.cost_usd - expected) < 1e-12
    assert abs(c.gw.session_cost - expected) < 1e-12


def test_free_models_cost_nothing_and_paid_estimate_is_positive():
    assert is_free_model("z-ai/glm-5.3:free") and not is_free_model("z-ai/glm-5.3")
    assert price_of({}, "openrouter", "x:free") == (0.0, 0.0)
    assert call_cost((1e-6, 2e-6), 1000, 500) == 0.002
    assert not uses_paid_models(load_config("lean"))
    cfg = load_config("paid")
    assert uses_paid_models(cfg) and cfg.budgets.max_cost_per_session_usd == 1.0
    prices = {"openrouter": {r.model: (1e-7, 1e-6) for r in cfg.roles().values()}}
    est = estimate_run_cost(cfg, prices, estimate_session_calls(cfg))
    assert 0 < est["first_round_usd"] < est["to_exhaustion_usd"] and est["unknown_prices"] == []


def test_every_expected_call_has_its_price():
    cfg = load_config("paid")
    calls = estimate_session_calls(cfg)
    one_dollar_each = {"openrouter": {r.model: (0, 1 / TYPICAL_COMPLETION_TOKENS) for r in cfg.roles().values()}}
    est = estimate_run_cost(cfg, one_dollar_each, calls)
    assert est["first_round_usd"] == calls["first_round"]["expected"]
    assert est["later_round_usd"] == calls["later_round"]["expected"]


def test_paid_run_needs_explicit_confirmation(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import main as api
    from backend.manager import Manager

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-not-real")
    monkeypatch.setattr(api, "manager", Manager(tmp_path))
    with TestClient(api.app) as client:
        r = client.post("/api/sessions", json={
            "idea": "A mobile app that finds outdoor pull-up bars on a map.", "config": "paid"})
        assert r.status_code == 409 and "paid_confirm" in r.text


def test_cli_refuses_paid_without_flag(tmp_path, monkeypatch, capsys):
    from backend import cli
    from backend.manager import Manager

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-not-real")
    monkeypatch.setattr(cli, "Manager", lambda: Manager(tmp_path))
    code = cli.main(["--config", "paid", "--idea", "A mobile app that finds outdoor pull-up bars on a map."])
    assert code == 2 and "--allow-paid" in capsys.readouterr().err
