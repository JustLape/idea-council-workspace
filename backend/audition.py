"""Model audition from the command line: which model fits which seat?

    uv run python -m backend.audition --config council --idea-file idea.md --dry-run
    uv run python -m backend.audition --config paid --session <id> --allow-paid --write-config seated

Every candidate model (by default every model the config names, backups included) does each
seat's critique task on the same framed idea; answers are scored by rules and ranked by
anonymous judges (the config's chairman and researcher models); the report suggests a seating
with one model family per seat. With --session the framing is reused (no call) and, if that
session has a critique round, chairman candidates are auditioned on its synthesis task.
Exit codes: 0 done, 1 error, 2 refused (budget, paid models without --allow-paid).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from .costs import call_cost, is_free_model, price_of
from .council_config import CONFIG_DIR, CouncilConfig, list_configs, load_config, model_family
from .engine.audition import Entry, assign_seats, backups_for, chair_round, framed_copy, run_task
from .engine.context import Ctx, EngineError
from .engine.critique import run_framing
from .engine.schemas import CritiqueOut, Session, SynthesisOut
from .llm.client import HTTPClient
from .llm.gateway import CallLog, Gateway
from .llm.limits import BudgetExceeded, UsageTracker
from .llm.mock import MockLLM
from .manager import Manager

ROOT = Path(__file__).resolve().parent.parent
# Audition estimate per call (the audition's own size, not a council call's).
ANSWER_PROMPT_TOKENS = 10_000
ANSWER_COMPLETION_TOKENS = 4_000
JUDGE_TOKENS_PER_ANSWER = 1_200  # per answer a judge reads (2026-12-21: ~12k prompt tokens for ~11 answers)


def _out(msg: str) -> None:
    print(msg, flush=True)


def _err(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def candidate_pool(cfg: CouncilConfig) -> dict[str, str]:
    """Every model the config names (seats, backups, fallbacks, chairman, researcher) -> provider."""
    pool: dict[str, str] = {}
    for role in [*cfg.active_seats(), cfg.chairman, cfg.researcher]:
        for model, provider, _ in role.chain():
            pool.setdefault(model, provider)
    return pool


def load_reuse(path: str) -> dict[str, dict[str, Entry]]:
    """Successful answers from an earlier audition's JSON (data/auditions/*.json): task -> model -> Entry."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))["results"]
    out: dict[str, dict[str, Entry]] = {}
    for task, entries in raw.items():
        for d in entries:
            if not d.get("ok"):
                continue
            e = Entry(task=task, model=d["model"], family=d["family"], ok=True, cost=d.get("cost", 0.0),
                      latency_ms=d.get("latency_ms", 0))
            if d.get("synthesis"):
                e.synthesis = SynthesisOut.model_validate(d["synthesis"])
            else:
                e.points = CritiqueOut.model_validate({"points": d["points"]}).points
            out.setdefault(task, {})[e.model] = e
    return out


def plan(cfg: CouncilConfig, seats: list[str], models: dict[str, str], judges: dict[str, str],
         framing: bool, chair: bool, reuse: dict[str, dict[str, Entry]] | None = None) -> dict[str, Any]:
    tasks = [*seats, *(["chairman"] if chair else [])]
    to_call = {t: [m for m in models if m not in (reuse or {}).get(t, {})] for t in tasks}
    calls = (1 if framing else 0) + sum(len(v) + len(judges) for v in to_call.values())
    return {"seats": seats, "models": list(models), "judges": list(judges), "chair": chair,
            "framing_call": framing, "to_call": to_call, "reused": sum(len(v) for v in (reuse or {}).values()),
            "calls": calls}


async def estimate_cost(m: Manager, cfg: CouncilConfig, p: dict[str, Any], pool: dict[str, str]) -> float | None:
    """Rough dollars for the planned calls (typical call size, live prices); None if a price is unknown."""
    if all(is_free_model(x) for x in [*p["models"], *p["judges"]]):
        return 0.0
    prices = await m.model_prices(cfg)
    total = 0.0
    # A judge reads every answer at once: its prompt grows with the number of candidates.
    judge_prompt = 3_000 + JUDGE_TOKENS_PER_ANSWER * len(p["models"])
    for models in p["to_call"].values():
        for model, prompt_tokens in [*((m_, ANSWER_PROMPT_TOKENS) for m_ in models),
                                     *((j, judge_prompt) for j in p["judges"])]:
            c = call_cost(price_of(prices, pool.get(model, "openrouter"), model),
                          prompt_tokens, ANSWER_COMPLETION_TOKENS)
            if c is None:
                return None
            total += c
    return round(total, 4)


def _short(model: str) -> str:
    return model.split("/")[-1]


SLOW_ANSWER_S = 60  # median answer time above which a model risks the call timeout in a real run


def slow_models(results: dict[str, list[Entry]]) -> dict[str, float]:
    """Model -> median seconds per answer, for models slower than SLOW_ANSWER_S."""
    times: dict[str, list[float]] = {}
    for entries in results.values():
        for e in entries:
            if e.ok and e.latency_ms:
                times.setdefault(e.model, []).append(e.latency_ms / 1000)
    out = {}
    for model, ts in times.items():
        ts.sort()
        med = ts[len(ts) // 2] if len(ts) % 2 else (ts[len(ts) // 2 - 1] + ts[len(ts) // 2]) / 2
        if med > SLOW_ANSWER_S:
            out[model] = med
    return out


def report(cfg: CouncilConfig, base: Session, results: dict[str, list[Entry]], seating: dict[str, dict],
           p: dict[str, Any], stopped: str | None, spent: float, calls: int) -> str:
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# Model audition: {cfg.name}", "",
             f"- Idea: **{base.title}** · config `{cfg.config_id}` · {when}",
             f"- Candidates: {len(p['models'])} models · judges: {', '.join(_short(j) for j in p['judges'])}",
             f"- Model calls: {calls} · money spent: ${spent:.4f}",
             "- Score = half rules (specific reasoning, cheap test, evidence, ties to the idea's claims, concrete"
             " numbers) + half judges (anonymous ranking, 1 = best). One idea, one answer per model: trust"
             " clear gaps, not small ones.",
             "- Judges are candidates too and may favour their own answer; that is why judges from different"
             " families are averaged.", ""]
    if stopped:
        lines += [f"**Stopped early:** {stopped}. Seats not reached are missing below.", ""]
    lines += ["## Suggested seating", "", "| Seat | Now | Suggested | Score | $/answer | Backups |",
              "|---|---|---|---|---|---|"]
    for task, rec in seating.items():
        lines.append(f"| {task} | {_short(rec['now'])} | **{_short(rec['model'])}** ({rec['family']}) | "
                     f"{rec['score']:.2f} | {rec['cost']:.4f} | {', '.join(_short(b) for b in rec['backups']) or '-'} |")
    lines += ["", "The researcher is not auditioned (its job needs challenged points); it stays as configured.", ""]
    slow = slow_models(results)
    if slow:
        lines += ["**Slow models** (median answer time): " + ", ".join(
            f"{_short(mdl)} {sec:.0f}s" for mdl, sec in sorted(slow.items(), key=lambda x: -x[1]))
            + f". Real runs ask for longer answers than the audition (the chairman writes the whole proposal),"
            f" so a model over {SLOW_ANSWER_S}s here may hit the call timeout ({cfg.budgets.call_timeout_s:.0f}s)."
            " Seat a faster model there, or give the role a longer `timeout_s`.", ""]
    for task, entries in results.items():
        lines += [f"## {task}", "", "| Rank | Model | Family | Score | Rules | Judges | Points | Unique | Time | $/answer | Note |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        ranked = sorted(entries, key=lambda e: -e.score)
        for i, e in enumerate(ranked, 1):
            judge = f"{e.judge:.2f}" if e.judge is not None else "-"
            n = len(e.points) if e.synthesis is None else len(e.synthesis.top_risks)
            note = (e.error or "")[:80] if not e.ok else "; ".join(e.comments)[:120]
            lines.append(f"| {i} | {_short(e.model)} | {e.family} | {e.score:.2f} | {e.rule:.2f} | {judge} | "
                         f"{n if e.ok else '-'} | {e.unique if e.ok else '-'} | {e.latency_ms / 1000:.0f}s | {e.cost:.4f} | "
                         f"{note.replace('|', '/')} |")
        lines.append("")
    return "\n".join(lines)


def seating_yaml(cfg: CouncilConfig, seating: dict[str, dict], pool: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {"extends": f"{cfg.config_id}.yaml",
                           "name": f"{cfg.name} - audition seating {datetime.now(timezone.utc):%Y-%m-%d}"}
    seats = {s.id: s for s in cfg.seats}
    for task, rec in seating.items():
        role = cfg.chairman if task == "chairman" else seats[task]
        entry: dict[str, Any] = {"model": rec["model"]}
        if pool[rec["model"]] != role.provider:
            entry["provider"] = pool[rec["model"]]
        if rec["backups"]:
            entry["backup_model"] = rec["backups"][0]
            entry["backup_provider"] = pool[rec["backups"][0]]
            entry["fallbacks"] = rec["backups"][1:]
        if task == "chairman":
            out["chairman"] = entry
        else:
            out.setdefault("seat_overrides", {})[task] = entry
    return out


async def run(args: argparse.Namespace) -> int:
    m = Manager()
    if args.config not in list_configs():
        _err(f"Unknown config '{args.config}'. Choose from: {', '.join(list_configs())}")
        return 1
    cfg = load_config(args.config)
    pool = candidate_pool(cfg)
    if args.models:
        pool = {x.strip(): pool.get(x.strip(), "openrouter") for x in args.models.split(",") if x.strip()}
    seat_ids = [s.id for s in cfg.active_seats()]
    if args.seats:
        wanted = [x.strip() for x in args.seats.split(",") if x.strip()]
        bad = [x for x in wanted if x not in {s.id for s in cfg.seats}]
        if bad:
            _err(f"Unknown seat(s): {', '.join(bad)}")
            return 1
        seat_ids = wanted
    judge_ids = [x.strip() for x in args.judges.split(",")] if args.judges else \
        list(dict.fromkeys([cfg.chairman.model, cfg.researcher.model]))
    judges = {j: pool.get(j, cfg.chairman.provider) for j in judge_ids}

    source: Session | None = None
    if args.session:
        source = m.store.load(args.session)
        if source is None or not source.idea_neutral:
            _err(f"Session {args.session} not found or never framed.")
            return 1
        idea = source.idea_original
    elif args.idea_file:
        idea = Path(args.idea_file).read_text(encoding="utf-8").strip()
    elif args.idea:
        idea = args.idea.strip()
    else:
        _err("Give --idea-file, --idea or --session.")
        return 1
    rnd = chair_round(source) if source and not args.no_chair else None
    reuse = load_reuse(args.reuse) if args.reuse else {}
    p = plan(cfg, seat_ids, pool, judges, framing=source is None, chair=rnd is not None, reuse=reuse)
    if p["reused"]:
        _out(f"Reusing {p['reused']} earlier answers (not asked again, judged again).")
    _out(f"Audition plan: {len(seat_ids)} seat(s) x {len(pool)} models + {len(judges)} judge(s) per seat"
         f"{' + chairman synthesis' if p['chair'] else ''} = {p['calls']} calls.")

    if args.mock:
        cfg.providers = {k: v.model_copy(update={"rpm_limit": 600, "max_calls_per_day": 10**6})
                         for k, v in cfg.providers.items()}
        cfg.budgets.max_calls_per_day = 10**6
    else:
        cost = await estimate_cost(m, cfg, p, pool)
        if cost is None or cost > 0:
            cap = args.max_usd or cfg.budgets.max_cost_per_session_usd or 1.0
            _out(f"PAID models: about ${cost:.2f} (rough), hard stop at ${cap:.2f}." if cost is not None
                 else f"PAID models with unknown prices; hard stop at ${cap:.2f}.")
            if not args.allow_paid:
                _err("Re-run with --allow-paid to accept (real money from your OpenRouter credits).")
                return 2
            cfg.budgets.max_cost_per_session_usd = cap
        if any(is_free_model(x) for x in pool):
            left = (await m.preflight_live(args.config))["calls_left_today"]
            _out(f"Free calls left today: {left}.")
            if p["calls"] > left and not args.yes:
                _err("Not enough free calls left today; use fewer --models/--seats, wait for the UTC reset, "
                     "or add --yes to run until the quota stops it.")
                return 2
    if args.dry_run:
        return 0

    cfg.budgets.max_calls_per_session = p["calls"] * 3  # room for retries and repairs
    client: Any = MockLLM() if args.mock else HTTPClient(cfg.providers, timeout_s=cfg.budgets.call_timeout_s)
    data = m.data_dir
    usage = UsageTracker(data / "usage-mock") if args.mock else m.usage
    gw = Gateway(cfg, client, usage, CallLog(data / ("logs-mock" if args.mock else "logs")),
                 on_event=lambda ev: _out(f"  ... {ev['type']}: " + (f"all busy, waiting {ev.get('seconds', 0):.0f}s"
                                          if ev["type"] == "waiting" else str(ev.get("model") or ev.get("reason") or "")))
                 if ev.get("type") in ("waiting", "skip") else None, allow_paid=args.allow_paid)
    base = framed_copy(source) if source else Session(id=str(uuid.uuid4()), config_id=args.config, idea_original=idea)
    ctx = Ctx(session=base, cfg=cfg, gw=gw, emit=lambda ev: None, save=lambda: None)
    results: dict[str, list[Entry]] = {}
    stopped: str | None = None
    try:
        if not args.mock:
            await gw.load_capabilities()
        if source is None:
            await run_framing(ctx)
        for seat in seat_ids:
            _out(f"Seat {seat}:")
            results[seat] = await run_task(ctx, seat, pool, judges, reuse=reuse.get(seat), on_done=lambda e: _out(
                f"  {_short(e.model):34} {'ok   ' + str(len(e.points)) + ' points' if e.ok else 'FAILED ' + (e.error or '')[:70]}"))
        if rnd is not None and source is not None:
            _out("Chairman (synthesis):")
            chair_ctx = Ctx(session=source, cfg=cfg, gw=gw, emit=lambda ev: None, save=lambda: None)
            results["chairman"] = await run_task(chair_ctx, "chairman", pool, judges, rnd,
                                                 reuse=reuse.get("chairman"), on_done=lambda e: _out(
                f"  {_short(e.model):34} {'ok' if e.ok else 'FAILED ' + (e.error or '')[:70]}"))
    except BudgetExceeded as e:
        stopped = f"budget ({e})"
    except EngineError as e:
        _err(f"Audition stopped: {e}")
        return 1
    finally:
        missed = await gw.spend.settle()
        if missed:
            _out(f"WARNING: {missed}")
        if hasattr(client, "aclose"):
            await client.aclose()

    score = {(t, e.model): e.score for t, es in results.items() for e in es}
    families = {mdl: model_family(mdl) for mdl in pool}
    seats_done = [s for s in seat_ids if s in results]
    picks = assign_seats(seats_done, score, families)
    if "chairman" in results:
        best = max(results["chairman"], key=lambda e: e.score)
        if best.score > 0:
            picks["chairman"] = best.model
    roles = {s.id: s for s in cfg.seats} | {"chairman": cfg.chairman}
    cost = {(t, e.model): e.cost for t, es in results.items() for e in es}
    seating = {t: {"now": roles[t].model, "model": mdl, "family": families[mdl], "score": score[(t, mdl)],
                   "cost": cost[(t, mdl)],
                   "backups": backups_for(t, mdl, score, families)} for t, mdl in picks.items()}

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M")
    out_dir = Path(args.out) if args.out else ROOT / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = out_dir / f"audition-{stamp}-{args.config}{'-mock' if args.mock else ''}.md"
    md.write_text(report(cfg, base, results, seating, p, stopped, gw.session_cost, gw.session_calls), encoding="utf-8")
    raw = {t: [{**{k: v for k, v in e.__dict__.items() if k not in ("points", "synthesis")},
                "score": e.score, "points": [x.model_dump() for x in e.points],
                "synthesis": e.synthesis.model_dump() if e.synthesis else None} for e in es]
           for t, es in results.items()}
    (data / "auditions").mkdir(parents=True, exist_ok=True)
    (data / "auditions" / f"{md.stem}.json").write_text(json.dumps(
        {"plan": p, "seating": seating, "results": raw, "stopped": stopped}, indent=1), encoding="utf-8")
    _out(f"\nReport: {md}")
    for t, rec in seating.items():
        _out(f"  {t:17} {_short(rec['now']):30} -> {_short(rec['model'])} ({rec['score']:.2f})")
    if args.write_config and seating:
        name = args.write_config
        path = CONFIG_DIR / f"{name}.yaml"
        if not name.replace("-", "").replace("_", "").isalnum() or path.exists():
            _err(f"Not writing config '{name}': invalid name or it already exists.")
            return 1
        path.write_text("# Written by the model audition; see the audition report for the scores.\n"
                        + yaml.safe_dump(seating_yaml(cfg, seating, pool), sort_keys=False), encoding="utf-8")
        load_config(name)  # must load cleanly
        _out(f"Wrote config/{name}.yaml (use it with --config {name}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.audition", description=__doc__.split("\n")[0])
    ap.add_argument("--config", default="council")
    ap.add_argument("--idea-file")
    ap.add_argument("--idea")
    ap.add_argument("--session", help="reuse this session's framing (and audition the chairman on its round)")
    ap.add_argument("--seats", help="comma-separated seat ids (default: all active seats)")
    ap.add_argument("--models", help="comma-separated candidate model ids (default: every model the config names)")
    ap.add_argument("--judges", help="comma-separated judge model ids (default: chairman and researcher models)")
    ap.add_argument("--no-chair", action="store_true", help="skip the chairman audition")
    ap.add_argument("--mock", action="store_true", help="fake models: free, for trying the tool")
    ap.add_argument("--dry-run", action="store_true", help="show the plan, calls and cost, then stop")
    ap.add_argument("--yes", action="store_true", help="run even if it needs more free calls than are left today")
    ap.add_argument("--allow-paid", action="store_true", help="allow paid models (stops at the money cap)")
    ap.add_argument("--max-usd", type=float, help="money cap for this audition (default: the config's, else $1)")
    ap.add_argument("--write-config", metavar="NAME", help="write the suggested seating as config/NAME.yaml")
    ap.add_argument("--out", help="report folder (default: reports/)")
    ap.add_argument("--reuse", metavar="JSON", help="reuse successful answers from an earlier audition "
                    "(data/auditions/*.json): only missing models are asked; everything is judged again")
    return asyncio.run(run(ap.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
