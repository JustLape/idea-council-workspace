"""Money that is easy to miss: calls that fail, time out or are cut off, parallel calls, OpenRouter's counter."""

import asyncio

import httpx
import pytest

from backend.council_config import load_config
from backend.engine.context import run_all
from backend.engine.critique import run_framing
from backend.engine.loop import Runner
from backend.llm.client import HTTPClient
from backend.llm.limits import BudgetExceeded
from backend.llm.mock import MockLLM
from backend.llm.spend import SETTLE_S, Spend
from backend.llm.types import CallRecord, LLMError, LLMRequest
from tests.conftest import FakeClock

PRICE = (1e-6, 10e-6)  # dollars per prompt / completion token
FULL_ANSWER = 16_000 * PRICE[1]  # $0.16: what the longest answer allowed costs
MODELS = sorted({m for r in load_config("paid").roles().values() for m, *_ in r.chain()})


class PaidMock(MockLLM):
    """Every model costs money, and answers take a moment, so calls really overlap."""

    def __init__(self, completion_tokens: int = 2_000, hang_in: str = "", **kw):
        super().__init__(**kw)
        self.model_prices = {"openrouter": {m: PRICE for m in MODELS}}
        self.completion_tokens, self.hang_in = completion_tokens, hang_in
        self.running = self.most_at_once = 0

    async def complete(self, req):
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        try:
            if self.hang_in and req.meta["stage"] == self.hang_in:
                await asyncio.sleep(3600)
            await asyncio.sleep(0.001)
            resp = await super().complete(req)
            resp.completion_tokens = self.completion_tokens
            return resp
        finally:
            self.running -= 1


# ------------------------------------------------------------------ the cap


@pytest.mark.parametrize("answer", [2_000, 16_000])  # typical answers, and every answer at its maximum
async def test_parallel_calls_never_pass_the_money_cap(make_ctx, answer):
    mock = PaidMock(answer)
    c = make_ctx(config="paid", mock=mock, max_cost_per_session_usd=0.50)
    await Runner(c).run()
    s = c.session
    assert s.state == "budget" and "money cap" in s.stop_evidence
    assert s.cost_usd <= 0.50
    assert s.cost_usd > 0.50 - FULL_ANSWER - 0.05  # it stops only when the next call might not fit
    assert mock.most_at_once > 1 and s.calls_used >= 3  # it still runs calls in parallel while there is room


async def test_a_stop_for_money_keeps_the_answers_already_paid_for():
    done = []

    async def out_of_money():
        raise BudgetExceeded("cost", "cap")

    async def running():
        await asyncio.sleep(0.01)
        done.append(1)

    with pytest.raises(BudgetExceeded):
        await run_all([out_of_money(), running()])
    assert done == [1]


async def test_a_crash_is_reported_before_a_budget_stop():
    async def fail(e):
        raise e

    with pytest.raises(KeyError):
        await run_all([fail(BudgetExceeded("cost", "cap")), fail(KeyError("bug"))])


# ------------------------------------------------------------------ calls without an answer


async def test_a_timed_out_call_counts_at_the_most_it_can_cost(make_ctx):
    c = make_ctx(config="paid", mock=PaidMock(fail_plan={("framing", "chairman", 0): ["timeout"]}))
    await run_framing(c)
    lost, answered = c.gw.records
    assert lost.error_kind == "timeout" and lost.cost_estimated and lost.cost_usd >= FULL_ANSWER
    assert not answered.cost_estimated and answered.cost_usd < 0.03
    c.sync_spend()
    assert c.session.cost_usd == pytest.approx(lost.cost_usd + answered.cost_usd, abs=1e-5)
    assert c.session.cost_estimated_usd == pytest.approx(lost.cost_usd, abs=1e-5)


async def test_the_dearest_host_sets_the_worst_case(make_ctx):
    mock = PaidMock(fail_plan={("framing", "chairman", 0): ["timeout"]})
    mock.top_prices = {"openrouter": {m: (PRICE[0], 4 * PRICE[1]) for m in MODELS}}
    c = make_ctx(config="paid", mock=mock, max_cost_per_session_usd=5.0)
    await run_framing(c)
    assert c.gw.records[0].cost_usd >= 4 * FULL_ANSWER


async def test_free_models_cost_nothing_even_when_they_time_out(make_ctx):
    c = make_ctx(config="lean", mock=MockLLM(fail_plan={("framing", "chairman", 0): ["timeout"]}))
    await run_framing(c)
    assert c.gw.records[0].cost_usd == 0 and not c.gw.records[0].cost_estimated and c.gw.spend.total == 0


async def test_stop_logs_and_counts_the_calls_it_cuts_off(make_ctx):
    mock = PaidMock(hang_in="critique")
    c = make_ctx(config="paid", mock=mock)
    run = asyncio.create_task(Runner(c).run())
    while mock.running < 2:
        await asyncio.sleep(0.005)
    cut_off = mock.running
    run.cancel()
    await run
    s = c.session
    lost = [r for r in c.gw.records if r.error_kind == "cancelled"]
    assert s.state == "stopped" and len(lost) == cut_off
    assert all(r.cost_estimated and r.cost_usd >= FULL_ANSWER for r in lost)
    assert s.calls_used == len(c.gw.records) and s.cost_estimated_usd >= cut_off * FULL_ANSWER


def test_an_answer_without_text_still_reports_its_cost():
    usage = {"prompt_tokens": 900, "completion_tokens": 16_000, "cost": 0.0123}
    body = {"choices": [{"finish_reason": "length", "message": {"content": ""}}], "usage": usage}
    with pytest.raises(LLMError) as e:
        HTTPClient.parse_response(httpx.Response(200, json=body))
    assert e.value.kind == "truncated" and e.value.cost == 0.0123 and e.value.completion_tokens == 16_000


@pytest.mark.parametrize("problem,kind,cost_unknown", [
    (httpx.ConnectError("refused"), "network", False),  # nothing was sent
    (httpx.ConnectTimeout("slow"), "network", False),
    (httpx.ReadTimeout("slow"), "timeout", True),
    (httpx.ReadError("reset"), "disconnected", True),  # sent: the model may finish, and bill
    (httpx.RemoteProtocolError("closed"), "disconnected", True),
])
async def test_lost_connections_are_told_apart(monkeypatch, problem, kind, cost_unknown):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-not-real")

    def handler(request):
        raise problem

    cfg = load_config("paid")
    client = HTTPClient(cfg.providers)
    client.model_prices = {"openrouter": {"m": PRICE}}
    client._clients["openrouter"] = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://x")
    req = LLMRequest(model="m", provider="openrouter", messages=[{"role": "user", "content": "x"}])
    with pytest.raises(LLMError) as e:
        await client.complete(req)
    await client.aclose()
    assert e.value.kind == kind
    spend = Spend(cfg, client, FakeClock(), lambda ev: None)
    rec = CallRecord(requested_model="m", provider="openrouter")
    spend.charge(rec, req, e.value, spend.worst_case(req))
    assert bool(rec.cost_usd) == rec.cost_estimated == cost_unknown


# ------------------------------------------------------------------ OpenRouter's own counter


class Counter:
    """A client that only knows prices and what the key has spent so far."""

    model_prices = {"openrouter": {"m": PRICE}}

    def __init__(self, usage: float = 5.0):
        self.usage: float | None = usage

    async def key_status(self, provider):
        return {"usage": self.usage} if self.usage is not None else {"error": "503: down"}


REQ = LLMRequest(model="m", provider="openrouter", messages=[{"role": "user", "content": "x" * 1000}])


def _call(spend: Spend, cost: float | None):
    """One finished call: with a reported cost, or (None) a timeout."""
    reply = LLMError("timeout", "late") if cost is None else LLMError("truncated", "cut", usage={"cost": cost})
    spend.charge(CallRecord(requested_model="m", provider="openrouter"), REQ, reply, spend.worst_case(REQ))


async def _spend(**kw):
    client, clock, events = Counter(), FakeClock(), []
    spend = Spend(load_config("paid"), client, clock, events.append, **kw)
    await spend.start()
    return spend, client, clock, events


async def test_openrouters_counter_wins_when_it_shows_more():
    spend, client, _, _ = await _spend()
    _call(spend, 0.10)
    client.usage += 0.15
    assert "$0.0500 more" in await spend.settle()
    assert spend.total == pytest.approx(0.15)
    _call(spend, 0.02)
    client.usage += 0.02
    assert await spend.settle() is None and spend.total == pytest.approx(0.17)  # reported once, then in step


async def test_estimates_are_replaced_once_the_late_calls_must_be_billed():
    spend, client, clock, _ = await _spend()
    _call(spend, 0.10)
    _call(spend, None)
    high = spend.total
    client.usage += 0.12  # the late call really cost $0.02
    await spend.settle()
    assert spend.total == high > 0.25  # it may still be running: keep the worst case
    clock.now += SETTLE_S + 1
    await spend.settle()
    assert spend.total == pytest.approx(0.12) and spend.estimated == 0


async def test_a_counter_that_lags_behind_settles_nothing():
    spend, client, clock, _ = await _spend()
    _call(spend, 0.10)
    _call(spend, None)
    high = spend.total
    client.usage += 0.01  # it has not even seen the answered call yet
    clock.now += SETTLE_S + 1
    assert await spend.settle() is None and spend.total == high and spend.estimated > 0
    client.usage += 0.09  # caught up: the late call was never billed
    await spend.settle()
    assert spend.total == pytest.approx(0.10) and spend.estimated == 0


async def test_a_resumed_session_keeps_what_it_spent_before():
    spend, client, clock, _ = await _spend(spent=0.40, estimated=0.16)
    _call(spend, 0.05)
    client.usage += 0.05
    clock.now += SETTLE_S + 1
    await spend.settle()
    assert spend.total == pytest.approx(0.45) and spend.estimated == 0.16


async def test_an_unreadable_counter_is_reported_and_our_count_goes_on():
    spend, client, _, events = await _spend()
    _call(spend, 0.10)
    client.usage = None
    assert await spend.settle() is None and spend.total == pytest.approx(0.10)
    assert any("could not be read" in e["message"] for e in events)


async def test_the_loop_adopts_the_counters_figure_and_says_so(make_ctx):
    from backend.report import render_report

    mock = PaidMock(fail_plan={("critique", "skeptic", 1): ["server"]})  # billed, though nothing says so
    c = make_ctx(config="paid", mock=mock)
    c.session.max_rounds = 1

    async def key_status(provider):
        return {"usage": 7.0 + c.gw.spend.total + (0.03 if c.session.rounds else 0.0)}

    mock.key_status = key_status
    await c.gw.load_capabilities()
    await Runner(c).run()
    s = c.session
    assert s.state == "max_rounds" and any("$0.0300 more" in w for w in s.warnings)
    assert s.cost_usd == pytest.approx(sum(r.cost_usd or 0 for r in c.gw.records) + 0.03, abs=1e-5)
    assert "$0.0300 more" in render_report(s)


def test_the_report_says_when_a_figure_is_an_upper_limit():
    from backend.costs import spent_text

    assert spent_text(0.69, 0.0) == "$0.6900"
    assert spent_text(0.85, 0.16).startswith("$0.8500 at most ($0.1600 of it")


async def test_cost_survives_a_server_crash(tmp_path):
    from backend.manager import Manager

    m = Manager(tmp_path)
    s = m.create("A mobile app that finds outdoor pull-up bars on a map.", "paid")
    s.state = "running"
    m.store.save(s)
    for cost, billed in ((0.25, True), (None, False)):
        rec = CallRecord(requested_model="m", provider="openrouter", cost_usd=cost, billed=billed)
        m.store.append_call(s.id, rec.model_dump_json())
    m.mark_interrupted()
    s = m.store.load(s.id)
    assert s.cost_usd == 0.25 and s.calls_used == 1
