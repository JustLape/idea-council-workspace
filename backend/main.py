"""Idea Council API (FastAPI). Run: uv run python -m backend.main  -> http://127.0.0.1:8001"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from .council_config import config_summary, list_configs, load_config
from .costs import uses_paid_models
from .engine.schemas import UserInput
from .llm.client import HTTPClient
from .llm.gateway import CallLog, Gateway
from .llm.limits import UsageTracker
from .manager import Busy, Manager
from .report import render_report

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
manager = Manager()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    interrupted = manager.mark_interrupted()
    if interrupted:
        logging.getLogger("idea_council").warning("marked %d session(s) as interrupted", len(interrupted))
    yield
    await manager.shutdown()


app = FastAPI(title="Idea Council API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class CreateSession(BaseModel):
    idea: str = Field(min_length=10, max_length=20000)
    config: str = "council"
    mode: Literal["auto", "step"] = "auto"
    max_rounds: int | None = Field(None, ge=1, le=20)
    mock: bool = False
    confirm_over_budget: bool = False
    confirm_paid: bool = False  # paid models spend real money: the user must confirm each run


class ContinueSession(BaseModel):
    answers: list[dict[str, str]] = Field(default_factory=list)
    facts: list[str] = Field(default_factory=list)
    proposal_decision: Literal["accept", "reject"] | None = None
    notes: str = ""


class ResumeSession(BaseModel):
    extra_rounds: int = Field(2, ge=0, le=10)
    mode: Literal["auto", "step"] | None = None
    confirm_paid: bool = False


def _load(session_id: str):
    s = manager.store.load(session_id)
    if s is None:
        raise HTTPException(404, "session not found")
    return s


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "Idea Council"}


@app.get("/api/configs")
async def configs():
    out = []
    for cid in list_configs():
        try:
            out.append(config_summary(load_config(cid)))
        except Exception as e:  # noqa: BLE001 - a broken config is shown, not hidden
            out.append({"id": cid, "name": cid, "error": str(e)})
    return out


@app.get("/api/configs/{config_id}/check")
async def check_config(config_id: str):
    """List each provider's models and report configured models that do not exist."""
    try:
        cfg = load_config(config_id)
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(404, str(e)) from None
    client = HTTPClient(cfg.providers, timeout_s=30)
    try:
        gw = Gateway(cfg, client, UsageTracker(manager.data_dir / "usage"), CallLog(None))
        errors = await gw.load_capabilities()
        return {"provider_errors": errors, "missing_models": gw.missing_models(),
                "models_listed": {k: len(v) for k, v in gw.caps.items()}}
    finally:
        await client.aclose()


@app.get("/api/preflight")
async def preflight(config: str = "council", max_rounds: int | None = None):
    try:
        return await manager.preflight_live(config, max_rounds)
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(400, str(e)) from None


@app.get("/api/usage")
async def usage():
    return await manager.usage_report()


@app.get("/api/sessions")
async def list_sessions():
    return manager.store.list()


@app.post("/api/sessions")
async def create_session(req: CreateSession):
    if not req.mock:
        pf = await manager.preflight_live(req.config, req.max_rounds)
        if pf["missing_keys"]:
            raise HTTPException(400, "Missing API key: " + "; ".join(pf["missing_keys"]))
        if pf.get("paid") and not req.confirm_paid:
            raise HTTPException(409, {"message": "paid_confirm", **pf})
        if pf["exceeds_daily"] and not req.confirm_over_budget:
            raise HTTPException(409, {"message": "over_budget", **pf})
    try:
        s = manager.create(req.idea, req.config, req.mode, req.max_rounds, req.mock, req.confirm_paid)
        manager.start(s.id)
    except Busy as e:
        raise HTTPException(409, str(e)) from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return manager.store.load(s.id)


@app.get("/api/sessions/{session_id}")
async def get_session(session_id: str):
    s = _load(session_id)
    data = s.model_dump()
    data["running"] = session_id in manager.tasks
    return data


@app.get("/api/sessions/{session_id}/calls")
async def session_calls(session_id: str):
    _load(session_id)
    return manager.store.calls(session_id)


@app.get("/api/sessions/{session_id}/events")
async def session_events(session_id: str, after: int = Query(0, ge=0)):
    _load(session_id)

    async def stream():
        async for ev in manager.bus.subscribe(session_id, after):
            if ev is None:
                yield ": heartbeat\n\n"
            else:
                yield f"id: {ev['seq']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/sessions/{session_id}/stop")
async def stop_session(session_id: str):
    _load(session_id)
    return {"stopped": manager.stop(session_id)}


@app.post("/api/sessions/{session_id}/continue")
async def continue_session(session_id: str, req: ContinueSession):
    s = _load(session_id)
    ui = UserInput(after_round=len(s.rounds), answers=req.answers, facts=req.facts,
                   proposal_decision=req.proposal_decision, notes=req.notes)
    try:
        manager.continue_session(session_id, ui)
    except Busy as e:
        raise HTTPException(409, str(e)) from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@app.post("/api/sessions/{session_id}/resume")
async def resume_session(session_id: str, req: ResumeSession):
    s = _load(session_id)
    try:
        cfg = load_config(s.config_id)
        if not s.mock and not req.confirm_paid and uses_paid_models(cfg):
            cap = cfg.budgets.max_cost_per_session_usd
            raise HTTPException(409, {"message": "paid_confirm", "cost": {
                "cap_usd": cap, "left_usd": None if cap is None else max(cap - s.cost_usd, 0.0)}})
        manager.resume(session_id, req.extra_rounds, req.mode, req.confirm_paid)
    except Busy as e:
        raise HTTPException(409, str(e)) from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@app.get("/api/sessions/{session_id}/report.md", response_class=PlainTextResponse)
async def export_report(session_id: str):
    s = _load(session_id)
    safe = "".join(ch if ch.isalnum() else "-" for ch in s.title.lower()).strip("-")[:50] or "idea"
    return PlainTextResponse(render_report(s, manager.store.calls(session_id)), media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="idea-council-{safe}.md"'})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8001)  # local only: not exposed to the network
