"""Phase 5: API + manager - persistence, events, budget preflight, export, stop/continue."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from backend import main as api
from backend.engine.schemas import UserInput
from backend.manager import Busy, Manager
from tests.conftest import FakeClock


@pytest.fixture
def client(tmp_path, monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(api, "manager", Manager(tmp_path, sleep=clock.sleep, clock=clock))
    with TestClient(api.app) as c:
        yield c


def _wait(client, sid, states=("exhausted", "awaiting_input", "budget", "error", "stopped", "max_rounds")):
    for _ in range(400):
        s = client.get(f"/api/sessions/{sid}").json()
        if s["state"] in states and not s["running"]:
            return s
        time.sleep(0.02)
    raise AssertionError(f"session stuck in {s['state']}")


IDEA = "A mobile app that finds outdoor pull-up bars on a map, with user-submitted photos and ratings."


def test_configs_and_preflight(client):
    cfgs = {c["id"]: c for c in client.get("/api/configs").json()}
    assert {"council", "lean", "mixed"} <= set(cfgs)
    assert cfgs["council"]["estimate"]["first_round"]["expected"] > 0
    pf = client.get("/api/preflight", params={"config": "lean"}).json()
    assert pf["calls_left_today"] == 50 and "estimate" in pf


def test_mock_session_runs_to_exhaustion_and_exports(client):
    r = client.post("/api/sessions", json={"idea": IDEA, "config": "lean", "mock": True})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    s = _wait(client, sid)
    assert s["state"] == "exhausted" and len(s["rounds"]) == 3
    assert all("verification" in p for p in s["points"].values())
    calls = client.get(f"/api/sessions/{sid}/calls").json()
    assert len(calls) == s["calls_used"] and all("answered_model" in c for c in calls)
    md = client.get(f"/api/sessions/{sid}/report.md")
    assert md.status_code == 200 and md.text.startswith("# Idea Council report") and "failed attempts: 0" in md.text
    api.manager.store.append_call(sid, '{"round": 1, "seat": "skeptic", "stage": "critique", "requested_model": "m", '
                                       '"status": "error", "error": "timeout"}')
    assert "failed attempts: 1" in client.get(f"/api/sessions/{sid}/report.md").text
    assert any(x["id"] == sid for x in client.get("/api/sessions").json())
    # mock runs never touch the real daily quota
    assert client.get("/api/usage").json()["today"]["total"] == 0


def test_step_mode_continue(client):
    sid = client.post("/api/sessions", json={"idea": IDEA, "config": "lean", "mock": True, "mode": "step"}).json()["id"]
    s = _wait(client, sid)
    assert s["state"] == "awaiting_input" and s["open_questions"]
    r = client.post(f"/api/sessions/{sid}/continue",
                    json={"answers": [{"question": s["open_questions"][0], "answer": "Kaunas"}], "facts": ["I am a student"]})
    assert r.status_code == 200, r.text
    s = _wait(client, sid)
    assert len(s["rounds"]) == 2
    assert [i["id"] for i in s["ledger"]["items"] if i["kind"] == "user_fact"] == ["F1", "F2"]


def test_real_session_without_key_is_refused(client, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    r = client.post("/api/sessions", json={"idea": IDEA, "config": "lean"})
    assert r.status_code == 400 and "OPENROUTER_API_KEY" in r.text


def test_over_budget_needs_confirmation(client, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-not-real")
    mgr = api.manager
    for _ in range(45):
        mgr.usage.add("openrouter")
    r = client.post("/api/sessions", json={"idea": IDEA, "config": "lean"})
    assert r.status_code == 409 and "over_budget" in r.text


def test_bad_ids_are_rejected(client):
    assert client.get("/api/sessions/..%2F..%2Fetc").status_code == 404
    assert client.get("/api/sessions/not-a-uuid").status_code == 404


async def test_manager_interrupted_and_resume(tmp_path):
    clock = FakeClock()
    m = Manager(tmp_path, sleep=clock.sleep, clock=clock)
    s = m.create(IDEA, "lean", mock=True)
    s.state = "running"
    m.store.save(s)
    assert m.mark_interrupted() == [s.id]
    assert m.store.load(s.id).state == "interrupted"
    m.resume(s.id, extra_rounds=3)
    with pytest.raises(Busy):
        m.start(s.id)
    await asyncio.gather(*(t for t, _ in list(m.tasks.values())))
    assert m.store.load(s.id).state == "exhausted"


async def test_events_replay(tmp_path):
    clock = FakeClock()
    m = Manager(tmp_path, sleep=clock.sleep, clock=clock)
    s = m.create(IDEA, "lean", mock=True)
    m.start(s.id)
    await asyncio.gather(*(t for t, _ in list(m.tasks.values())))
    events = m.bus.since(s.id, 0)
    types = {e["type"] for e in events}
    assert {"state", "stage", "seat", "call", "round", "finished"} <= types
    assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)
    assert m.bus.since(s.id, events[-2]["seq"]) == events[-1:]


async def test_continue_rejects_wrong_state(tmp_path):
    m = Manager(tmp_path)
    s = m.create(IDEA, "lean", mock=True)
    with pytest.raises(ValueError):
        m.continue_session(s.id, UserInput(after_round=0))


async def test_mock_runs_ignore_daily_quota(tmp_path):
    clock = FakeClock()
    m = Manager(tmp_path, sleep=clock.sleep, clock=clock)
    for _ in range(3):  # 3 demo runs x ~40 calls > the lean 50/day quota
        s = m.create(IDEA, "lean", mock=True)
        m.start(s.id)
        await asyncio.gather(*(t for t, _ in list(m.tasks.values())))
        assert m.store.load(s.id).state == "exhausted"
    assert m.usage.today()["total"] == 0


async def test_preflight_uses_provider_reported_remaining(tmp_path, monkeypatch):
    m = Manager(tmp_path)

    async def fake_status():
        return {"free_model_daily_requests": {"used": 30, "limit": 50, "remaining": 20}}

    monkeypatch.setattr(m, "openrouter_status", fake_status)
    pf = await m.preflight_live("council")
    assert pf["calls_left_today"] == 20 and pf["exceeds_daily"] and pf["source"] == "openrouter"


async def test_local_count_is_synced_to_openrouter(tmp_path, monkeypatch):
    m = Manager(tmp_path)
    for _ in range(44):
        m.usage.add("openrouter")

    async def fake_status():
        return {"free_model_daily_requests": {"used": 18, "limit": 50, "remaining": 32}}

    monkeypatch.setattr(m, "openrouter_status", fake_status)
    pf = await m.preflight_live("lean")
    assert m.usage.today()["providers"]["openrouter"] == 18
    assert pf["calls_left_today"] == 32
