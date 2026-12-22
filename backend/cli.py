"""Headless Idea Council.

    uv run python -m backend.cli --idea-file idea.md --mode auto --max-rounds 6
    uv run python -m backend.cli --idea "..." --config lean --mock        # free demo, no API calls
    uv run python -m backend.cli --config lean --dry-run                  # cost estimate only
    uv run python -m backend.cli --config lean --check-models             # are the models still listed?

Writes the report to reports/YYYY-MM-DD-<slug>.md and prints its path on the last line.
The session is also saved in data/sessions/, so it shows up in the web UI.
Exit codes: 0 finished (any stop reason), 1 error, 2 refused (over budget / missing key / bad input).
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import re
import sys
from pathlib import Path

from .costs import spent_text
from .council_config import ROOT, list_configs, load_config
from .engine.schemas import UserInput
from .llm.client import HTTPClient
from .llm.gateway import CallLog, Gateway
from .llm.limits import UsageTracker
from .manager import Manager
from .report import render_report

REPORTS = ROOT / "reports"


def _out(msg: str = "") -> None:
    print(msg, flush=True)


def _err(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "idea"


def format_event(ev: dict) -> str | None:
    t = ev.get("type")
    if t == "stage" and ev.get("status") == "start":
        return f"[round {ev.get('round', 0)}] {ev['stage']}..."
    if t == "seat" and ev.get("status") == "failed":
        return f"  FAILED {ev.get('seat')} ({ev.get('stage')}): {ev.get('error')}"
    if t == "substitution":
        return f"  BACKUP used: {ev.get('used')} answered instead of {ev.get('requested')}"
    if t == "call" and ev["record"]["status"] in ("error", "invalid_json"):
        r = ev["record"]
        return f"  call error: {r.get('seat') or r.get('stage')} {r.get('requested_model')} attempt {r.get('attempt')}: {r.get('error')}"
    if t == "waiting":
        return f"  waiting {ev.get('seconds'):.0f}s: {ev.get('reason')}"
    if t == "skip":
        return f"  skipping {ev.get('model')} for now ({ev.get('reason')})"
    if t == "warning":
        return f"  WARNING: {ev.get('message')}"
    if t == "progress":
        return f"  {ev.get('message')}"
    if t == "round" and ev.get("status") != "start":
        return (f"[round {ev['round']}] {ev['status']}: {ev.get('new_points')} new points "
                f"({ev.get('new_medium_plus')} {ev.get('min_severity') or 'medium'}+), {ev.get('calls')} calls")
    return None


async def _follow(m: Manager, sid: str, after: int) -> int:
    """Print events until the run finishes; returns the last sequence number seen."""
    async for ev in m.bus.subscribe(sid, after, heartbeat_s=30):
        if ev is None:
            continue
        after = ev["seq"]
        line = format_event(ev)
        if line:
            _out(line)
        if ev["type"] == "finished":
            return after
    return after


def _ask_user(s) -> UserInput | None:
    """Step mode on a terminal: collect answers and facts. Empty input = stop here."""
    if not sys.stdin.isatty():
        return None
    _out("\n--- Your turn (Enter on an empty line skips; type 'stop' to finish) ---")
    answers = []
    for q in s.open_questions:
        a = input(f"Q: {q}\n> ").strip()
        if a.lower() == "stop":
            return None
        if a:
            answers.append({"question": q, "answer": a})
    facts = []
    while True:
        f = input("Add a fact (empty line to continue): ").strip()
        if not f:
            break
        facts.append(f)
    decision = None
    if any(p.decision == "pending" for p in s.proposals):
        d = input("Accept the revised proposal? [Y/n] ").strip().lower()
        decision = "reject" if d.startswith("n") else "accept"
    return UserInput(after_round=len(s.rounds), answers=answers, facts=facts, proposal_decision=decision)


async def check_models(config_id: str) -> int:
    cfg = load_config(config_id)
    client = HTTPClient(cfg.providers, timeout_s=30)
    try:
        gw = Gateway(cfg, client, UsageTracker(ROOT / "data" / "usage"), CallLog(None))
        errors = await gw.load_capabilities()
    finally:
        await client.aclose()
    for prov, e in errors.items():
        _out(f"provider {prov}: cannot list models: {e}")
    missing = gw.missing_models()
    for m in missing:
        _out(f"MISSING: {m}")
    for name, role in cfg.roles().items():
        mode = gw.json_mode_for(role, role.model, role.provider) if role.provider in gw.caps else "unknown"
        _out(f"{name:18} {role.provider:11} {role.model:50} json={mode}")
    _out("OK: every configured model is listed." if not missing and not errors else "Some models are unavailable.")
    return 0 if not missing and not errors else 1


async def run(args: argparse.Namespace) -> int:
    if args.config not in list_configs():
        _err(f"Unknown config '{args.config}'. Available: {', '.join(list_configs())}")
        return 2
    if args.check_models:
        return await check_models(args.config)

    m = Manager()
    pf = await m.preflight_live(args.config, args.max_rounds)
    est = pf["estimate"]
    _out(f"Config '{args.config}': round 1 ~{est['first_round']['expected']} calls "
         f"(worst {est['first_round']['worst_case']}), later rounds ~{est['later_round']['expected']}, "
         f"~{est['to_exhaustion_expected']} calls to reach exhaustion. Calls left today: {pf['calls_left_today']}.")
    if pf.get("cost"):
        c = pf["cost"]
        _out(f"PAID models: ~${c['first_round_usd']:.2f} round 1, ~${c['later_round_usd']:.2f} per later round, "
             f"~${c['to_exhaustion_usd']:.2f} to reach exhaustion; hard cap ${c['cap_usd'] or 0:.2f} per run "
             f"({c['assumption']}).")
    if args.dry_run:
        _out(json.dumps(est["first_round"]["breakdown"]))
        return 0

    idea = Path(args.idea_file).read_text(encoding="utf-8") if args.idea_file else (args.idea or "")
    if len(idea.strip()) < 10:
        _err("Give an idea with --idea-file FILE or --idea TEXT (at least 10 characters).")
        return 2
    if not args.mock:
        if pf["missing_keys"]:
            _err("Missing API key: " + "; ".join(pf["missing_keys"]))
            return 2
        for w in pf["warnings"]:
            _out(f"WARNING: {w}")
        if pf.get("paid") and not args.allow_paid:
            _err("This config uses PAID models (real money from your OpenRouter credits). "
                 "Re-run with --allow-paid to accept the estimate and the cap shown above.")
            return 2
        if pf["exceeds_daily"] and not args.yes:
            if not sys.stdin.isatty() or input("Run anyway? It will stop when the budget runs out. [y/N] ").strip().lower() != "y":
                _err("Not started (over budget). Use --yes to run anyway, or a leaner config.")
                return 2

    s = m.create(idea, args.config, args.mode, args.max_rounds, mock=args.mock, paid_ok=args.allow_paid)
    _out(f"Session {s.id}{' (DEMO: fake models)' if args.mock else ''}")
    seq = 0
    try:
        m.start(s.id)
        while True:
            seq = await _follow(m, s.id, seq)
            s = m.store.load(s.id)
            if s.state != "awaiting_input":
                break
            ui = _ask_user(s)
            if ui is None:
                _out("Stopping after this round (step mode).")
                break
            m.continue_session(s.id, ui)
    except (KeyboardInterrupt, asyncio.CancelledError):
        m.stop(s.id)
        await m.shutdown()
        s = m.store.load(s.id)
        _out("Stopped by user.")

    out_dir = Path(args.out) if args.out else REPORTS
    out_dir.mkdir(parents=True, exist_ok=True)
    name = s.title if s.title and s.title != "New idea" else " ".join(s.idea_original.split()[:6])
    path = out_dir / f"{dt.date.today().isoformat()}-{slugify(name)}{'-demo' if s.mock else ''}.md"
    calls = m.store.calls(s.id)
    path.write_text(render_report(s, calls), encoding="utf-8")
    _out(f"\nResult: {s.state} - {s.stop_evidence or s.error or s.stop_reason}")
    for what, v in (("your idea", s.idea_verdict), ("the council's version", s.plan_verdict)):
        if v:
            _out(f"Verdict on {what} (v{v.version}): {v.verdict.upper()} ({v.confidence:.2f}, round {v.round})")
    tries = sum(c["status"] in ("error", "invalid_json") for c in calls)
    _out(f"Calls: {s.calls_used} · failed attempts: {tries} ({s.failures} for good) · substitutions: {s.substitutions} · "
         f"cost: {spent_text(s.cost_usd, s.cost_estimated_usd)}")
    _out(f"REPORT: {path}")
    return 1 if s.state == "error" else 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="python -m backend.cli", description="Run the Idea Council without the web UI.")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--idea-file", help="text/markdown file with the idea")
    src.add_argument("--idea", help="the idea as text")
    p.add_argument("--config", default="council", help="council config in config/ (council, lean, mixed, ...)")
    p.add_argument("--mode", choices=["auto", "step"], default="auto")
    p.add_argument("--max-rounds", type=int, default=None)
    p.add_argument("--mock", action="store_true", help="fake models: free demo, no API calls")
    p.add_argument("--yes", action="store_true", help="run even if the estimate exceeds today's remaining calls")
    p.add_argument("--allow-paid", action="store_true",
                   help="allow configs with paid models (real money; stops at the config's money cap)")
    p.add_argument("--dry-run", action="store_true", help="print the call estimate and exit")
    p.add_argument("--check-models", action="store_true", help="check the configured models exist, then exit")
    p.add_argument("--out", help="report folder (default: reports/)")
    args = p.parse_args(argv)
    if args.max_rounds is not None and not 1 <= args.max_rounds <= 20:
        p.error("--max-rounds must be 1-20")
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 1


if __name__ == "__main__":
    sys.exit(main())
