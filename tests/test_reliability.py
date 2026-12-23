"""Rate limiter, budgets, retries/backoff, backup substitution."""

import subprocess
import sys

import pytest

from backend.council_config import load_config
from backend.engine.schemas import CritiqueOut
from backend.llm.gateway import CallLog, Gateway
from backend.llm.limits import BudgetExceeded, TokenBucket, UsageTracker
from backend.llm.mock import MockLLM
from tests.conftest import FakeClock

MSG = [{"role": "user", "content": "x"}]


async def test_token_bucket_never_exceeds_rpm_in_any_minute():
    clock = FakeClock()
    bucket = TokenBucket(20, clock=clock, sleep=clock.sleep)
    times = []
    for _ in range(60):
        await bucket.acquire()
        times.append(clock.now)
    for i, t in enumerate(times):
        in_window = sum(1 for u in times[i:] if u < t + 60)
        assert in_window <= 20
    assert times[-1] > 60  # it really did slow down


async def test_token_bucket_allows_small_burst_then_waits():
    clock = FakeClock()
    bucket = TokenBucket(20, capacity=2, clock=clock, sleep=clock.sleep)
    assert await bucket.acquire() == 0 and await bucket.acquire() == 0
    assert await bucket.acquire() > 0


def test_usage_tracker_persists_and_enforces(tmp_path):
    u = UsageTracker(tmp_path, day_fn=lambda: "2026-12-21")
    for _ in range(3):
        u.add("openrouter")
    u2 = UsageTracker(tmp_path, day_fn=lambda: "2026-12-21")  # e.g. after a restart
    assert u2.today()["providers"]["openrouter"] == 3
    with pytest.raises(BudgetExceeded) as e:
        u2.check("openrouter", provider_limit=3, daily_limit=100)
    assert e.value.scope == "provider_daily"
    with pytest.raises(BudgetExceeded) as e:
        u2.check("other", provider_limit=100, daily_limit=3)
    assert e.value.scope == "daily"
    assert UsageTracker(tmp_path, day_fn=lambda: "2026-12-22").today()["total"] == 0  # new UTC day


def test_two_programs_can_count_at_the_same_time(tmp_path):
    """The web app and the CLI share one counter. Two that wrote at once used to crash a run or lose counts."""
    code = ("import sys; from pathlib import Path; from backend.llm.limits import UsageTracker\n"
            "u = UsageTracker(Path(sys.argv[1]))\n"
            "for _ in range(40): u.add('openrouter')")
    programs = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stderr=subprocess.PIPE) for _ in range(4)]
    errors = [p.communicate(timeout=60)[1].decode(errors="replace")[-300:] for p in programs]
    assert [p.returncode for p in programs] == [0] * 4, errors
    assert UsageTracker(tmp_path).today()["providers"] == {"openrouter": 160}


def _gw(tmp_path, mock, **budgets):
    cfg = load_config("lean")
    for k, v in budgets.items():
        setattr(cfg.budgets, k, v)
    clock = FakeClock()
    events = []
    gw = Gateway(cfg, mock, UsageTracker(tmp_path / "u"), CallLog(tmp_path / "l"), on_event=events.append,
                 sleep=clock.sleep, clock=clock)
    return gw, cfg, clock, events


CTX = {"stage": "critique", "seat": "skeptic", "round": 1}


async def test_retry_with_backoff_then_success(tmp_path):
    mock = MockLLM(fail_plan={("critique", "skeptic", 1): ["rate_limit"]})
    gw, cfg, clock, _ = _gw(tmp_path, mock)
    res = await gw.call(cfg.seat("skeptic"), MSG, CritiqueOut, CTX)
    assert res.ok and not res.substituted
    assert [r.status for r in res.records] == ["error", "ok"]
    assert res.records[0].error_kind == "rate_limit"


async def test_exponential_backoff_on_server_errors(tmp_path):
    mock = MockLLM(fail_plan={("critique", "skeptic", 1): ["server", "server", "server"]})
    gw, cfg, clock, _ = _gw(tmp_path, mock, max_retries=2, backoff_base_s=2)
    res = await gw.call(cfg.seat("skeptic"), MSG, CritiqueOut, CTX)
    backoffs = [s for s in clock.slept if s >= 1.5]  # ignore rate-limiter waits
    assert backoffs[:2][0] >= 2 and backoffs[1] >= 4  # 2s, then 4s
    assert res.ok and res.substituted  # third server error -> backup model


async def test_backup_model_is_marked_as_substitution(tmp_path):
    seat = load_config("lean").seat("skeptic")
    gw, cfg, _, events = _gw(tmp_path, MockLLM(fail_models={seat.model}))
    res = await gw.call(cfg.seat("skeptic"), MSG, CritiqueOut, CTX)
    assert res.ok and res.substituted and res.answered_model == seat.backup_model
    assert res.records[-1].substituted and res.records[-1].is_backup
    assert any(e["type"] == "substitution" for e in events)


async def test_auth_error_is_not_retried_and_skips_same_provider_backup(tmp_path):
    mock = MockLLM(fail_plan={("critique", "skeptic", 1): ["auth"]})
    gw, cfg, _, events = _gw(tmp_path, mock)
    res = await gw.call(cfg.seat("skeptic"), MSG, CritiqueOut, CTX)
    assert not res.ok and res.error_kind == "auth" and len(res.records) == 1
    assert any(e["type"] == "role_failed" for e in events)


async def test_session_budget_is_enforced(tmp_path):
    gw, cfg, _, _ = _gw(tmp_path, MockLLM(), max_calls_per_session=2)
    await gw.call(cfg.seat("skeptic"), MSG, CritiqueOut, CTX)
    await gw.call(cfg.seat("skeptic"), MSG, CritiqueOut, CTX)
    with pytest.raises(BudgetExceeded) as e:
        await gw.call(cfg.seat("skeptic"), MSG, CritiqueOut, CTX)
    assert e.value.scope == "session"


async def test_every_attempt_is_logged_to_disk(tmp_path):
    mock = MockLLM(fail_plan={("critique", "skeptic", 1): ["server"]})
    gw, cfg, _, _ = _gw(tmp_path, mock)
    await gw.call(cfg.seat("skeptic"), MSG, CritiqueOut, CTX)
    lines = next((tmp_path / "l").glob("calls-*.jsonl")).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and '"status":"error"' in lines[0] and '"requested_model"' in lines[1]


def test_daily_quota_429_is_not_a_rate_limit():
    from backend.llm.client import classify_status

    assert classify_status(429, "Rate limit exceeded: free-models-per-day") == "quota"
    assert classify_status(429, '{"error":{"type":"quota_exceeded"}}') == "quota"
    assert classify_status(429, "Rate limit exceeded, retry shortly") == "rate_limit"


async def test_quota_exhaustion_stops_session_as_budget(make_ctx):
    from backend.engine.loop import Runner

    # The skeptic's model and its backup are both on OpenRouter: once OpenRouter says the day's
    # quota is used up, the run must stop as a budget stop - without retrying or burning time.
    plan = {("critique", "skeptic", 1): ["quota"]}
    c = make_ctx(mock=MockLLM(fail_plan=plan))
    await Runner(c).run()
    s = c.session
    assert s.state == "budget" and "quota" in s.stop_evidence
    quota_calls = [r for r in c.gw.records if r.error_kind == "quota"]
    assert len(quota_calls) == 1  # not retried, backup on the same provider skipped


async def test_degraded_and_busy_models_fall_through_and_cool_down(make_ctx):
    """2026-12-21 real failure: chairman's model DEGRADED (400) and its backup busy upstream (429)."""
    from backend.engine.loop import Runner

    ultra = "nvidia/nemotron-3-ultra-550b-a55b:free"
    glm = "z-ai/glm-5.3:free"
    c = make_ctx(mock=MockLLM(fail_models={ultra: "unavailable", glm: "upstream_busy"}))
    events = []
    c.gw.on_event = events.append
    await Runner(c).run()
    s = c.session
    assert s.state == "exhausted", s.stop_evidence or s.error
    tried = [r.requested_model for r in c.gw.records]
    # each broken model is tried once, then skipped while it cools down - no retries burning quota
    assert tried.count(ultra) == 1 and tried.count(glm) == 1
    assert any(e["type"] == "skip" for e in events)
    assert s.substitutions > 0  # visible in the UI and the report


def test_upstream_errors_are_classified():
    from backend.llm.client import classify_status

    assert classify_status(429, "z-ai/glm-5.3:free is temporarily rate-limited upstream") == "upstream_busy"
    assert classify_status(400, "Function id 'x': DEGRADED function cannot be invoked") == "unavailable"
    assert classify_status(400, "invalid messages") == "bad_request"


async def test_refusals_that_never_reached_a_model_are_not_counted(make_ctx):
    from backend.engine.critique import run_framing

    plan = {("framing", "chairman", 0): ["upstream_busy", "unavailable"]}
    c = make_ctx(mock=MockLLM(fail_plan=plan))
    await run_framing(c)
    recs = c.gw.records
    assert [r.billed for r in recs] == [False, False, True]
    assert c.gw.session_calls == 1 and c.gw.usage.today()["total"] == 1


async def test_empty_answer_retries_with_less_reasoning(make_ctx):
    from backend.engine.critique import run_framing

    c = make_ctx(mock=MockLLM(fail_plan={("framing", "chairman", 0): ["truncated"]}))
    chair = c.cfg.chairman.model
    c.gw.caps = {"openrouter": {chair: ["reasoning", "response_format"]}}
    await run_framing(c)
    efforts = [(r.requested_model, r.reasoning_effort, r.status) for r in c.gw.records]
    assert efforts[0] == (chair, "medium", "error") and efforts[1][:2] == (chair, "low")


async def test_empty_answer_without_reasoning_control_moves_on(make_ctx):
    from backend.engine.critique import run_framing

    c = make_ctx(mock=MockLLM(fail_plan={("framing", "chairman", 0): ["truncated"]}))
    await run_framing(c)
    tried = [r.requested_model for r in c.gw.records]
    assert tried[0] != tried[1]  # identical request is not repeated (it would be billed again)


async def test_everything_busy_waits_and_tries_again(make_ctx):
    from backend.engine.critique import run_framing

    c = make_ctx()
    n = len(c.cfg.chairman.chain())
    c = make_ctx(mock=MockLLM(fail_plan={("framing", "chairman", 0): ["upstream_busy"] * n}))
    events = []
    c.gw.on_event = events.append
    await run_framing(c)
    waits = [e["seconds"] for e in events if e["type"] == "waiting"]
    assert waits == [20.0]
    assert c.session.idea_neutral  # framing succeeded after the wait
    assert c.gw.session_calls == 1


async def test_timeout_moves_to_next_model_and_two_timeouts_cool_it_down(make_ctx):
    from backend.engine.critique import run_framing

    c = make_ctx(mock=MockLLM(fail_plan={("framing", "chairman", 0): ["timeout"]}))
    await run_framing(c)
    tried = [(r.requested_model, r.status) for r in c.gw.records]
    assert tried[0][1] == "error" and tried[1][0] != tried[0][0]  # a billed, slow model is not retried
    chair = c.cfg.chairman.model
    assert ("openrouter", chair) not in c.gw._cool  # one timeout: still allowed
    c.gw._timeouts[("openrouter", chair)] = 1
    c.gw.client.fail_plan[("framing", "chairman", 0)] = ["timeout"]
    await run_framing(c)
    assert ("openrouter", chair) in c.gw._cool  # second timeout: skipped for a while
    skipped_for = c.gw._cool.pop(("openrouter", chair)) - c.gw._clock()
    c.gw.client.fail_plan[("framing", "chairman", 0)] = ["timeout"]
    await run_framing(c)
    assert c.gw._cool[("openrouter", chair)] - c.gw._clock() > 1.9 * skipped_for  # a third time: twice as long
