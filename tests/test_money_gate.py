"""No paid model and no paid search is called without a person's yes, whoever starts the run."""

import time

import pytest
from fastapi.testclient import TestClient

from backend import audition, cli
from backend import main as api
from backend.costs import uses_paid_models
from backend.council_config import load_config
from backend.engine.loop import Runner
from backend.llm.client import HTTPClient
from backend.llm.gateway import CallLog, Gateway
from backend.llm.limits import BudgetExceeded, UsageTracker
from backend.llm.mock import MockLLM
from backend.manager import Manager
from tests.conftest import FakeClock

IDEA = "A mobile app that finds outdoor pull-up bars on a map, with user-submitted photos and ratings."
ASK = [{"role": "user", "content": "hello"}]


def billing_client(**kw) -> MockLLM:
    """Fake answers behind a client that bills, like the real one."""
    mock = MockLLM(**kw)
    mock.costs_money = True
    return mock


def _ask(c, role, **kw):
    return c.gw.call(role, ASK, None, {"stage": "critique", "seat": "skeptic", "round": 1}, **kw)


async def test_a_paid_model_needs_a_yes(make_ctx):
    c = make_ctx("paid", mock=billing_client())
    with pytest.raises(BudgetExceeded) as e:
        await _ask(c, c.cfg.seats[0])
    assert e.value.scope == "paid" and c.cfg.seats[0].model in e.value.message
    assert c.mock.requests == [] and c.gw.session_calls == 0

    c = make_ctx("paid", mock=billing_client(), allow_paid=True)
    assert (await _ask(c, c.cfg.seats[0])).ok and len(c.mock.requests) == 1


async def test_whoever_forgets_to_ask_gets_a_no(tmp_path):
    cfg, mock = load_config("paid"), billing_client()
    gw = Gateway(cfg, mock, UsageTracker(tmp_path / "usage"), CallLog(None))  # as a new script would write it
    with pytest.raises(BudgetExceeded):
        await gw.call(cfg.seats[0], ASK, None, {"stage": "critique"})
    assert mock.requests == []


async def test_the_real_client_and_any_unknown_one_count_as_billing(make_ctx):
    class Unknown:
        async def complete(self, req):
            raise AssertionError("a paid call was sent")

    assert HTTPClient.costs_money
    c = make_ctx("paid", mock=Unknown())
    with pytest.raises(BudgetExceeded):
        await _ask(c, c.cfg.seats[0])


async def test_free_models_and_the_demo_need_no_yes(make_ctx):
    c = make_ctx("lean", mock=billing_client())
    assert (await _ask(c, c.cfg.seats[0])).ok
    c = make_ctx("paid", mock=MockLLM())  # fake models cost nothing
    assert (await _ask(c, c.cfg.seats[0])).ok


async def test_a_paid_backup_or_a_web_search_needs_a_yes_too(make_ctx):
    c = make_ctx("lean")
    seat = c.cfg.seats[0].model_copy(update={"backup_model": "z-ai/glm-5.3", "fallbacks": []})
    c = make_ctx("lean", mock=billing_client(fail_models={seat.model}))
    with pytest.raises(BudgetExceeded, match="z-ai/glm-5.3"):
        await _ask(c, seat)
    assert {r.model for r in c.mock.requests} == {seat.model}  # only the free one was asked

    c = make_ctx("lean", mock=billing_client())
    with pytest.raises(BudgetExceeded, match="web search"):
        await _ask(c, c.cfg.seats[0], web_search={"engine": "parallel"})
    assert c.mock.requests == []


async def test_a_run_without_a_yes_stops_and_says_why(make_ctx):
    c = make_ctx("paid", mock=billing_client())
    await Runner(c).run()
    assert c.session.state == "budget" and c.mock.requests == []
    assert "paid" in c.session.stop_reason and "nobody" in c.session.stop_evidence


def test_the_question_comes_first_for_every_config_that_can_cost_money():
    free = load_config("council")
    assert not uses_paid_models(free) and not uses_paid_models(load_config("lean"))
    assert uses_paid_models(load_config("audited"))
    searching = free.model_copy(deep=True)
    searching.web_search.enabled = True
    assert uses_paid_models(searching)
    free.chairman.fallbacks = ["qwen/qwen4-max"]  # only the last resort is paid
    assert uses_paid_models(free)


# ---------------------------------------------------------------- the yes reaches the gate through every door


@pytest.fixture
def web(tmp_path, monkeypatch):
    """The web app with a real (billing) client that gives fake answers."""
    clock, made = FakeClock(), []

    def factory(cfg):
        made.append(billing_client())
        return made[-1]

    manager = Manager(tmp_path, client_factory=factory, sleep=clock.sleep, clock=clock)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-not-real")
    monkeypatch.setattr(api, "manager", manager)
    with TestClient(api.app) as client:
        client.made = made
        yield client


def _finished(client, sid):
    for _ in range(600):
        s = client.get(f"/api/sessions/{sid}").json()
        if not s["running"] and s["state"] not in ("created", "running"):
            return s
        time.sleep(0.02)
    raise AssertionError(f"session stuck in {s['state']}")


def test_web_app_start_and_resume_each_need_their_own_yes(web):
    body = {"idea": IDEA, "config": "paid", "max_rounds": 1}
    assert web.post("/api/sessions", json=body).status_code == 409
    r = web.post("/api/sessions", json={**body, "confirm_paid": True})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert _finished(web, sid)["state"] == "max_rounds"
    assert web.made[0].requests

    refused = web.post(f"/api/sessions/{sid}/resume", json={"extra_rounds": 1})
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["message"] == "paid_confirm" and detail["cost"]["cap_usd"] == 1.0
    assert detail["cost"]["left_usd"] <= 1.0
    assert len(web.made) == 1 and len(_finished(web, sid)["rounds"]) == 1  # nothing was started

    assert web.post(f"/api/sessions/{sid}/resume", json={"extra_rounds": 1, "confirm_paid": True}).status_code == 200
    assert len(_finished(web, sid)["rounds"]) == 2


def test_resuming_a_free_session_or_a_demo_asks_nothing(web):
    for body in ({"config": "lean"}, {"config": "paid", "mock": True}):
        sid = web.post("/api/sessions", json={"idea": IDEA, "max_rounds": 1, **body}).json()["id"]
        _finished(web, sid)
        assert web.post(f"/api/sessions/{sid}/resume", json={"extra_rounds": 1}).status_code == 200
        assert len(_finished(web, sid)["rounds"]) == 2


async def test_a_session_nobody_agreed_to_pay_for_spends_nothing(tmp_path):
    mock, clock = billing_client(), FakeClock()
    m = Manager(tmp_path, client_factory=lambda cfg: mock, sleep=clock.sleep, clock=clock)
    s = m.create(IDEA, "paid")
    m.start(s.id)
    await m.tasks[s.id][0]
    assert m.store.load(s.id).state == "budget" and mock.requests == []

    s = m.create(IDEA, "paid", max_rounds=1, paid_ok=True)
    m.start(s.id)
    await m.tasks[s.id][0]
    asked = len(mock.requests)
    assert asked and m.store.load(s.id).state == "max_rounds"
    m.resume(s.id, extra_rounds=1)  # the first yes does not cover more rounds
    await m.tasks[s.id][0]
    assert m.store.load(s.id).state == "budget" and len(mock.requests) == asked


def test_the_command_line_passes_the_yes_on(tmp_path, monkeypatch, capsys):
    mock, clock = billing_client(), FakeClock()
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-not-real")
    monkeypatch.setattr(cli, "Manager", lambda: Manager(
        tmp_path, client_factory=lambda cfg: mock, sleep=clock.sleep, clock=clock))
    code = cli.main(["--config", "paid", "--idea", IDEA, "--max-rounds", "1", "--allow-paid", "--yes",
                     "--out", str(tmp_path / "r")])
    assert code == 0, capsys.readouterr()
    assert mock.requests


def test_the_audition_passes_the_yes_on(tmp_path, monkeypatch, capsys):
    mock = billing_client()
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-not-real")
    monkeypatch.setattr(audition, "Manager", lambda: Manager(tmp_path / "data"))
    monkeypatch.setattr(audition, "HTTPClient", lambda *a, **kw: mock)
    code = audition.main(["--config", "paid", "--idea", IDEA, "--seats", "skeptic", "--allow-paid", "--yes",
                          "--models", "z-ai/glm-5.3,deepseek/deepseek-v4.1-flash-1017", "--out", str(tmp_path / "r")])
    assert code == 0, capsys.readouterr()
    assert {r.model for r in mock.requests} >= {"z-ai/glm-5.3", "deepseek/deepseek-v4.1-flash-1017"}
