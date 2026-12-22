# CLAUDE.md - Technical notes for Idea Council

Idea Council is built from Karpathy's llm-council. Several models from different families critique, stress-test and
improve an idea over rounds. Every claim carries evidence or is labelled `unverified`. The council stops when it can
show it has run out of new, useful points, or when a budget runs out. User docs: `README_IDEA_COUNCIL.md`.

## Run

- Windows: `start.bat` or `powershell -ExecutionPolicy Bypass -File .\start.ps1`. macOS/Linux: `./start.sh`.
  - API: `uv run python -m backend.main`, on 127.0.0.1:8001 (local only).
  - UI: `cd frontend; npm run dev`, on 127.0.0.1:5173. `/api` is proxied to 8001.
- CLI: `uv run python -m backend.cli --idea-file idea.md --config lean --mode auto`. Add `--mock` for a free demo, `--dry-run` for cost, `--check-models` for availability.
- Tests: `uv run pytest -q`. They are all offline and use the mock LLM and a fake clock.
- Frontend checks: `cd frontend; npx eslint src; npm run build`.
- Python is the system 3.14 (`[tool.uv] python-preference = "only-system"`). uv lives in `%USERPROFILE%\.local\bin`.

## Layout

| Path | What |
|---|---|
| `config/*.yaml` | Councils. `council.yaml` is the default (7 seats). `lean.yaml`, `mixed.yaml` and `paid.yaml` (cheap paid models, $1 cap) use `extends`, `enable_only` and `seat_overrides` |
| `backend/council_config.py` | Pydantic config, YAML loading, model-family detection, diversity warnings, call estimates |
| `backend/llm/client.py` | OpenAI-compatible HTTP client (OpenRouter, FreeLLMAPI). Maps errors to kinds; reads annotations and `X-Routed-Via` |
| `backend/llm/gateway.py` | Every model call goes through `Gateway.call`. Covers budgets, the per-provider token bucket, the concurrency cap, timeouts, backoff on 429/5xx, the backup model (marked `substituted`), JSON mode fallback (schema, then object, then prompt), one LLM repair call, and per-attempt `CallRecord` logs |
| `backend/llm/structured.py` | Lenient JSON extraction and repair |
| `backend/costs.py` | Per-call cost (provider `usage.cost`, else tokens × live price) and paid-run estimates |
| `backend/llm/limits.py` | `TokenBucket`, `UsageTracker` (daily counts in `data/usage/`) |
| `backend/llm/mock.py` | Deterministic fake LLM, used by tests and demo mode |
| `backend/engine/schemas.py` | Model output schemas (lenient) and stored state (`Session`, `Point`, `Ledger`, `RoundRecord`, `Proposal`) |
| `backend/engine/critique.py` | R0 framing (neutral third person plus ledger), R1 parallel critique, R2 anonymous peer review |
| `backend/engine/novelty.py` | Lexical dedup, then peer votes, then one LLM judge call, which also grades severity (it picks a `change_kind`, `CHANGE_SEVERITY` maps it to a grade; the critic's grade is hidden; the lower counts; `claimed_severity` keeps the original). Sets `new_medium_plus` per round |
| `backend/engine/evidence.py` | R3: impossibility challenge by another seat, then the researcher's verdicts (`prompts.RULINGS`: judged against the proposal as written; true but fixable = confirmed). Web search only when enabled; it is paid |
| `backend/engine/synthesis.py` | R4: chairman verdict, ledger updates and proposal v(n+1) with a diff. `plan_unlockers`: from `late_from_round` on the proposal changes only for confirmed points at the bar or new author input. User facts and evidence rulings cannot be overridden |
| `backend/engine/loop.py` | Round loop, stop rule (`check_exhausted`), step mode, user input |
| `backend/manager.py` | Background runs (one at a time), preflight budget, usage report, interrupted and resume |
| `backend/store.py`, `bus.py` | Session JSON in `data/sessions/` (atomic, UUID-validated). Event bus with replay, used for SSE |
| `backend/report.py` | Markdown exhaustion report |
| `backend/cli.py` | Headless runner, writes to `reports/` |
| `backend/engine/audition.py`, `backend/audition.py` | Model audition: each candidate does a seat's task; rule score + anonymous judges; seating with one family per seat. CLI `python -m backend.audition` |
| `frontend/src` | `App.jsx`, `components/{NewIdea,SessionView,RoundView,Panels,Sidebar,common}.jsx`, `api.js` (EventSource), `live.js` |
| `.claude/skills/idea-council/SKILL.md` | Claude Code skill: run the CLI, read the report, draft experiments |

These stock files are unused and kept for reference: `backend/config.py`, `openrouter.py`, `council.py`, `storage.py`, and the frontend's `ChatInterface` and `Stage1-3` components.

## Invariants (keep them)

- Never read, print or log `.env` or API keys. Configs name the env var. `key_present` is the only key info exposed.
- No silent failures. Every attempt is a `CallRecord`, written to `data/logs/` and to the session's `.calls.jsonl`. Seat failures and substitutions are counted on the session and shown in the UI and the report.
- Source URLs a model writes itself are always `verified=False`. Only URLs that come back in web-search annotations can be verified.
- Stop rule (`loop.why_loud`, `check_exhausted`): `quiet_rounds` consecutive quiet rounds, and no high or fatal point left that desk evidence could settle. The bar is `StopRule.severity_for` (`min_severity`, then `late_min_severity` from `late_from_round` on). Early round: quiet = no new point at the bar. Late round: quiet = the evidence pass confirmed none; missing rulings are never quiet; points it never reached do not block but must be named as not checked. Late rounds also narrow the critique, review and synthesis prompts (`prompts.LATE_ROUND`).
- Peer-review labels come from `engine/labels.py`. They work for any number of points.
- Paid features (web search, paid models) stay off by default. Ask the user before enabling them.
- Keep files under 500 lines.
