# Idea Council

Idea Council puts an idea in front of a team of AI models from different families. Over several rounds they critique
it, stress-test it and improve it.

**New here? Read the [simple guide](HOW_TO_USE.md) first.** This file has the details.

- Every point must show its evidence. A point without a checked source is labelled `reasoned` (argument or arithmetic only) or `unverified`.
- The council stops only when it can show it has run out of new, useful points, or when a budget you set runs out.
- It runs on free models by default.

Built on [karpathy/llm-council](https://github.com/karpathy/llm-council). The stock 3-stage chat files are still in the repo but unused.

## Quick start (Windows)

1. **Install the tools.** You need Python 3.11+, [uv](https://docs.astral.sh/uv/) and Node.js 20+. uv is in `%USERPROFILE%\.local\bin`.
2. **Get a key.** Create an OpenRouter key at https://openrouter.ai/keys. Put it in a file named `.env` in this folder, either as `OPENROUTER_API_KEY=sk-or-v1-...` or as the bare key on its own line (`sk-or-v1-...`; recognised by its `sk-or-` prefix). No quotes, no spaces, no `export`. A FreeLLMAPI key can be a bare `freellmapi-...` line too.
3. **Start it.** Double-click `start.bat`, or run `powershell -ExecutionPolicy Bypass -File .\start.ps1`. The browser opens http://127.0.0.1:5173.
4. **Try it.** Tick **Demo mode** to try everything with fake models first. It is free and makes no API calls.

macOS/Linux: `./start.sh`. Everything listens on 127.0.0.1 only.

## What one round does

| Step | Who | What |
|---|---|---|
| R0 (once) | Chairman | Rewrites your idea in the neutral third person, so models don't flatter "you". Builds the **Idea Ledger**: claims C1…, assumptions A1…, the facts you state F1…. Picks out the questions you want answered. The critics see only this version, so the app warns you if a number from your text is missing in it |
| R1 critique | Every seat, in parallel | 2–5 points each. Each point has a type, claim, reasoning, severity, confidence, targets, evidence and the cheapest test. Each seat has its own role (Skeptic, Target user, Engineer, …) |
| R2 peer review | Every seat | Sees the points under anonymous, shuffled labels (`X01…`; works for any count). Ranks them by specificity × severity × checkability, marks duplicates and weak evidence, and adds at most 2 new points |
| Novelty | Code + Researcher | Removes rephrasings of earlier points: first by word overlap, then by peer duplicate votes, then by one judge call. The same call grades each point without seeing the critic's own severity: it names what changes if the point is true (the idea, verdict, goal, target user, core plan, one part, a detail), and the code turns that into a severity; the **lower** of the two counts |
| R3 evidence | Another seat + Researcher + Chairman | For high, fatal and "impossible" claims (risks first), a different seat argues the strongest case that the claim is wrong. The researcher then writes what concretely fails if the proposal is built as written, what shows it, and what kind of finding it is. The code turns that into the ruling: a flaw is **confirmed**, a wrong objection is **refuted**, an outside fact nobody can show is **unresolved**, and another way or a missing detail is a **suggestion**. Then a second look: the chairman's model sees nothing but the sentence that says what fails, and names what it rests on. Only the plan's own words and numbers, or a rule such as a law or a licence, keep it confirmed. A guess about people or the world becomes **unresolved**, and something the plan merely leaves out becomes a **suggestion** |
| R4 chairman | Chairman | Gives a **kill / pivot / pursue** verdict on the current proposal and, from v2 on, a separate one on **your own idea**. Answers each of your questions. Also the top risks (confirmed first), the strongest case, the refuted objections, ledger updates, revised proposal v(n+1) with a diff, and at most 5 questions for you |
| Scope check | Researcher | Compares each revision with your own idea (v1) and what you added since. Smaller, simpler or cheaper is fine. If it serves other users or became another product, it is **not adopted**: the plan stays as it was, and the other direction becomes a question to you |

The next round critiques the revised proposal, with your own idea, the full ledger and earlier points in view. They are trimmed when large; high and fatal points are always kept.

**Two verdicts.** The report opens with the verdict on your idea, then the one on the council's version of it. In the run of 2026-12-22 the council had turned a map for athletes into an inspection service for cities, and the only verdict on top was a KILL of that plan. The scope check and the separate verdict are the answer to that. The report also says when no critic has seen the final version yet, or when the scope check failed. Under each verdict the app itself lists which of the points it names were confirmed, and for which version, because the chairman sometimes calls a guess confirmed.

**Stop rule.** The council stops as "exhausted" when both of these hold:
- 2 rounds in a row were quiet. In rounds 1–3, quiet means no new point at or above the severity bar. From round 4 on, it means the evidence pass **confirmed** no point at or above the bar;
- no high or fatal point is left that desk research could still settle.

From round 4 on, new objections alone do not keep the council going, because critics never run out of them. "Confirmed" means something fails if the proposal is built **as written**, even if a fix exists: the chairman then has to put the fix in. "The proposal does not mention X" is not enough, and suggestions never count. Guesses do not count either ("the city will not pay for this"): they stay unresolved, and the report says how to check them. (Rulings of the first three real runs say little: on 2026-12-21 the researcher often ruled "refuted" when the objection was right but fixable, and on 2026-12-22 it confirmed 24 of 24, most of them because the proposal did not mention a critic's idea. In the first run with the second look it confirmed 6 of 24. Checked by hand, 2 of those 6 were real flaws, so read the reason before you act on one.) Without web search an unresolved point is not judged a second time, because there is nothing new to go on. A round whose serious points got no ruling (a failed call, for example) never counts as quiet. The pass tests at most 4 points per round, so serious points can be left over: the stop reason and the report name them as **not checked**. They may be right, so read them.

The bar is **medium** in rounds 1–3 and **high** from round 4 on (`stop.late_min_severity`, `stop.late_from_round`; set `late_min_severity: null` to keep one bar). In those late rounds the critics are asked for plan-changing points only, and the plan is **locked**: the proposal changes only if the evidence pass confirmed a high or fatal point that round, or you added new input. Otherwise the previous version stays, even if the chairman rewrites it, and the round's notes say so. Every prompt defines the scale: *fatal* = drop or rebuild the idea; *high* = changes the verdict, goal, target user or core plan; *medium* = changes one significant part; *low* = a detail to settle while building. Why: on 2026-12-21 a paid run never ran dry. Rounds 4–6 still found 15–23 "new" medium or high points each, mostly implementation details, and the proposal grew into an over-built plan. A second run showed why the bar alone was not enough: told that only high points count, the critics graded 29 of 30 round-4 points high, and the chairman kept adding features for them to attack. Hence the independent grade and the lock. If the grader fails or skips a point, the critic's severity counts, so a failed call never makes a round look quiet. A lowered point shows both grades.

Points that need real-world data are listed with their cheapest test instead.

It also stops on:
- `max_rounds`, reported as "Not exhausted…";
- the call budget, reported as "budget";
- the Stop button.

**Modes.**
- **Auto** runs until a stop.
- **Step** pauses after every round. Your answers and facts become `F1, F2…` ledger items, which outrank model assumptions. You can also accept or reject the revised proposal.

## Calls per round (each call is one model request)

| Config | Seats | Round 1 (expected, worst case) | Later rounds | To reach "exhausted" (≥ 3 rounds) |
|---|---|---|---|---|
| `lean` | 4 (4 families) | ~16 (36) | ~15 | **~46** |
| `council` | 5 (5 families) | ~19 (44) | ~18 | **~55** |
| `mixed` | 7 (7 families) | ~24 (54) | ~23 | ~70 |

**Round 1, expected, for the full council (5 seats):**

| Calls | Step |
|---|---|
| 1 | framing |
| 5 | critique |
| 5 | peer review |
| 1 | novelty judge |
| 3 | challenges |
| 1 | researcher |
| 1 | second look (only when something was confirmed) |
| 1 | chairman |
| 1 | scope check (only when the proposal changed) |

**Worst case** adds a retry, a backup model and a JSON-repair call per step. The UI shows the estimate before you start, and `--dry-run` prints it.

## Costs and limits (checked 2026-12-21 against OpenRouter's docs and live API; they change)

- **Free models (`:free`) cost $0.** They are limited to **20 requests/minute**, and to **50 requests/day** if the account has bought less than $10 of credits ever, or **1000/day** after a one-time purchase of at least $10.
  - On 50/day, the `lean` council fits one full run a day, with little room for retries.
  - With 1000/day, the full 5-seat council can do ~18 runs a day.
  - The credits are not used up by free models. A **$10 top-up is the best value** if you use this regularly: it buys the higher daily limit, not usage.
- The app reads OpenRouter's own count (`GET /api/v1/key`). The sidebar meter and the pre-run warning use it, and a run that would not fit asks for confirmation.
  - If OpenRouter answers "daily quota used up" mid-run, the session stops cleanly with reason **budget**, without retrying. **Resume** continues it the next day (UTC).
- **Web search is paid even with free models.** The `web` plugin costs per request, roughly $0.001–0.015 depending on the engine, plus per-result fees for some engines. It is **off** by default.
  - Turning it on (`web_search.enabled: true` in a config) lets the researcher fetch sources. Only URLs that come back from the search are marked `verified`.
  - Ask yourself whether it is worth it. Expect ≤ 1 search per round.
- **Paid council (`paid`, optional).** On 2026-12-21 the shared free endpoints refused most requests ("busy upstream", "degraded") or timed out, so a full free run could take hours or fail. `config/paid.yaml` uses cheap paid models instead: 7 seats from 7 families, a Qwen chairman and a MiniMax researcher (8 families seen by the user's idea, 9 in all).
  - Expected cost (live prices, rough: ~15.5k prompt + 5.5k output tokens per call, the averages of the first real paid run): ~$0.29 for round 1, ~$0.24 per later round, **~$0.77 for a full run to exhaustion**. A run that does not settle costs more, up to the cap.
  - **Hard cap: `max_cost_per_session_usd: 1.00`.** Before each call the app sets aside the most that call can cost (longest answer, dearest host) and stops with reason *budget* if that might not fit. So a run can end a little below the cap: from about $0.81 with `audited`.
  - **What counts.** Every paid call, including answers that were cut off or unusable. The cost comes from OpenRouter's own `usage.cost` when reported, otherwise tokens × live price. A call that timed out is billed but reports no cost, so its highest possible price counts until OpenRouter's own counter shows the real sum; such figures say "at most" or "≤". After every round the app compares itself with that counter, and says so if it had missed something.
  - It never starts by accident: the UI shows the estimate and asks **Spend up to $1.00 and start**, and it asks again before **Resume** spends more; the CLI needs `--allow-paid`. Without that yes the app sends no paid call and no web search at all, also not when a free model fails and its backup is a paid one.
  - Spent money is shown in the session header, the CLI summary and the report.
- Free model lists change. Before a run, click **Check models are available** in the UI, or run `--check-models`. Every seat has a backup model, and when it is used, it is shown as a substitution.

## Choosing models (`config/*.yaml`)

- A **provider** is a base URL plus the name of an env var holding the key. Any OpenAI-compatible endpoint works without code changes. Examples: OpenRouter, or FreeLLMAPI at `http://localhost:3001/v1`.
- A **seat** has `id`, `model`, `provider`, `role_prompt`, `temperature`, `enabled`, and a `backup_model`.
- The **chairman** should be the strongest model you have. The **researcher** should be careful and low-temperature.
- **Diversity.** Different model families are trained on different data and make different mistakes, so the council's points are less correlated and the anonymous peer review is fairer. Every seat in every config is from a different family; the UI and the config loader warn if two seats share one.
  - OpenRouter's free list has 5 usable families (checked 2026-12-23): Z.ai GLM, Google Gemma, NVIDIA Nemotron, Prime Intellect and Particle-1 (the last two are built on DeepSeek models). So the full council has 5 seats, and the Competitor scout and Alternatives roles are folded into Business and Steelman.
  - `mixed` turns those two roles back on with Meta Llama and Mistral via FreeLLMAPI: 7 seats, 7 families.
  - The chairman and researcher share a family with one seat. They judge and summarise rather than add independent points.
  - Each seat's backup is a named strong model, not OpenRouter's random free router. When a backup answers, it is shown as a substitution.
- **JSON.** Models that support `structured_outputs` get a strict JSON schema. Others get JSON mode or prompt-only JSON. Every reply is validated, repaired locally if possible, and otherwise retried once with the error shown to the model.
- Make your own config with `extends: council.yaml` plus `enable_only: [...]` and `seat_overrides: {...}`. See `lean.yaml` and `mixed.yaml`.

### Model audition: which model fits which seat?

The seating in the configs is a judgment call (size, recency, one family per seat), not a test. The audition tests it:

```powershell
uv run python -m backend.audition --config council --idea-file idea.md --dry-run
uv run python -m backend.audition --config paid --session <session-id> --allow-paid --write-config seated
```

- Every candidate model (by default every model the config names, backups included) does each seat's critique task on the same framed idea.
- Each answer gets two scores, averaged:
  - **rules** (free): spelled-out reasoning, a cheap test, evidence, ties to the idea's claims, concrete numbers, severity; a repeated point counts once;
  - **judges**: the config's chairman and researcher models rank all answers for a seat, anonymously and in shuffled order. Judges are candidates too and may favour their own answer, which is why two judges from different families are averaged.
- The report (`reports/audition-*.md`) ranks the models per seat and suggests a seating with **one family per seat** (best total score, not seat-by-seat greedy) and two backups of other families each. `--write-config NAME` saves it as `config/NAME.yaml`, which extends the audited config.
- `--session <id>` reuses that run's framing (one call fewer) and, when it has a critique round, also auditions **chairman** candidates on the synthesis task. The researcher is not auditioned.
- Size and cost (2026-12-21): `council` 46 calls (free, needs the 1000/day limit); `paid` 106 calls, about $0.82 (120 calls, ~$0.93 with the chairman), stopping at the $1 cap; `--max-usd` raises it. Narrow it with `--seats` and `--models`. `--mock` tries the tool for free.
- Judges never rank answers from their own model family. If there are fewer families than seats, a family gets at most its fair share of seats.
- `--reuse data/auditions/<file>.json` keeps the successful answers of an earlier audition (no new calls for them), asks only the missing models, and judges everything again.
- One idea and one answer per model is a small sample: trust clear gaps, not small ones.
- **First audition (2026-12-21, `paid` models, pull-up bar idea, $1.32 in all; judging was $0.87 of it).** Qwen4 Max scored best in most seats; the cheap MiniMax M3.1 Flash and Qwen4 35B were close behind; Gemini 3.1 Flash-Lite and GLM-5.3 Flash were weakest. With one family per seat the result is `config/audited.yaml`: skeptic GLM-5.3, target user Qwen4 Max, engineer GPT-6 Luna Pro, competitor scout Mistral 5 Flash, business DeepSeek V4.1 Flash, alternatives Claude Haiku 5.5, steelman MiniMax M3.1 Flash; chairman and researcher unchanged.
- **After its first real run (same day, $0.93, 6 rounds, not exhausted)** Qwen4 Max proved too slow for a real council: 81s median per audition answer (the others took 5–28s), and it timed out on all 4 chairman write-ups it got at the 180s limit. `audited` now seats Qwen4 35B as the target user (audition 0.88 vs 1.00, 23s), makes Nemotron 3 Ultra the chairman (it wrote all 6 write-ups of that run as backup, 58s median; the chairman role was not auditioned) and keeps Qwen4 Max only as the chairman's backup with a 300s limit. Estimated at ~$0.39 to exhaustion, $1 cap; a run that uses all 6 rounds costs about twice that. The audition report now flags models slower than 60s.

### More families for free: FreeLLMAPI (optional)

[FreeLLMAPI](https://github.com/tashfeenahmed/freellmapi) is a local router (MIT licence, "personal experimentation only"). It pools the free tiers of Google, Groq, Mistral and others behind one OpenAI-compatible endpoint.

**Set-up:**
1. Install its Windows app or run it with Docker.
2. Add your own free provider keys in its dashboard. You sign up with each provider yourself.
3. Copy its unified key to `.env` as `LOCAL_ROUTER_API_KEY=freellmapi-...`.
4. Pick the **Mixed council**.

**Caveats:**
- The model IDs in `mixed.yaml` are **unverified** until you run **Check models** with FreeLLMAPI running.
- Each of those seats falls back to an OpenRouter model if FreeLLMAPI fails.
- Read each provider's terms. Some free tiers are evaluation-only.

## Command line and Claude Code

```
uv run python -m backend.cli --idea-file idea.md --config lean --mode auto      # real run
uv run python -m backend.cli --idea "..." --config lean --mock                 # free demo
uv run python -m backend.cli --config council --dry-run                       # cost only
uv run python -m backend.cli --config council --check-models                  # are models listed?
```

- Reports go to `reports/YYYY-MM-DD-<slug>.md`. The run also appears in the web UI.
- Step mode works in an interactive terminal.
- Exit codes:

  | Code | Meaning |
  |---|---|
  | 0 | Finished |
  | 1 | Error |
  | 2 | Refused: over budget, no key or bad input |

The Claude Code skill `.claude/skills/idea-council/SKILL.md` does the rest of the loop:
1. Checks the cost, and asks you first when it costs money or more free calls than you have left today.
2. Runs the CLI.
3. Reads the report.
4. Drafts cheap experiments for points that need real-world data.
5. Researches points that are still open.

## Reliability

- **Rate limits.** A concurrency cap (`max_parallel`) plus a token bucket per provider (`rpm_limit`, default 20).
- **Fallback chains.** Each seat has a model, a `backup_model` and a `fallbacks` list, all from named families. When a model fails, the next one in the chain answers, and that is shown as a substitution.
- **Retries.** Exponential backoff with jitter on 429/5xx, honouring `Retry-After`; one retry on the same model, then the next model.
  - **Timeouts** (`call_timeout_s`, 300s for the free councils and 180s for the paid ones) are billed, so a timed-out model is not retried: the next model answers. A model that times out twice is skipped for 10 minutes, after a third time for 20, and so on. A role can set its own `timeout_s`; the chairman always gets 300s, because it writes the whole revised proposal.
  - **"Busy upstream" / "degraded"** refusals on free models are not billed by OpenRouter and are not counted here. The model is skipped for 2 or 15 minutes. If every model in a chain refuses, the gateway waits 20s, then 60s (`upstream_patience_s`) and tries the chain again.
  - **Empty or truncated answers** (the model spent its output budget on reasoning) are retried once with reasoning effort `low`, otherwise the next model answers. `max_tokens` is 16000 and reasoning effort `medium` by default.
- **Daily count sync.** Before a run the local daily counter is reset to OpenRouter's own count, so refusals OpenRouter did not bill never eat your allowance.
- **Logs.** Every attempt is logged: `data/logs/calls-YYYY-MM-DD.jsonl` and `data/sessions/<id>.calls.jsonl`. The log records the requested and answering model, latency, tokens, status, any JSON repair, and the error. The UI's **Calls** tab shows every attempt. The report names the ones that failed and every backup.
- **Budgets.**

  | Budget | Default |
  |---|---|
  | `max_rounds` | 6 |
  | `max_calls_per_session` | 160 |
  | `max_calls_per_day` | 1000, and per provider |
  | `max_cost_per_session_usd` | none; `paid` sets $1.00 |

  Daily counts are in UTC and persist in `data/usage/`. Demo runs are counted separately and never touch the real quota.
- **Sessions.** Sessions persist as JSON. A server restart marks a running session `interrupted`; **Resume** continues it. **Export Markdown** downloads the report.

## Tests

`uv run pytest -q` runs 247 offline tests on a fake LLM and a fake clock. They cover:
- JSON repair;
- labels for more than 26 items;
- novelty dedup, independent severity grading and the late-round plan lock;
- the rulings of the evidence pass and the second look at them, the scope check, the two verdicts and the stop rule;
- the money cap: cut-off answers, timeouts, calls running at the same time; no paid call without your yes;
- budgets, the rate limiter, retries and backoff, and backup substitution;
- daily-quota stops;
- API, CLI and step mode;
- a mock end-to-end run that is exhausted after exactly 3 rounds;
- rules of this repo: the prompts of the judges are locked to their last measurement, and the checks in `.githooks` keep keys, private files and private addresses out of commits and pushes (turn them on once per clone with `git config core.hooksPath .githooks`).

Frontend checks: `cd frontend; npx eslint src; npm run build`.

## Known limitations

- **"Verified" needs paid web search.** Without it, the best a point can be is `reasoned`, and the report says so.
- **"Confirmed" is a judgment, not proof.** The researcher names what fails, and the chairman's model checks what that rests on. On 2026-12-22 this was tested on 53 objections that no prompt had been written for, with the expected answers fixed beforehand. MiniMax M3, the researcher of the paid councils, still confirmed 17 of 35 points that were not flaws (27 without the second look), and 10 of 14 real flaws (12 without). Two free Nemotron judges did slightly better. The goal was at most 4 of 35. About half of what slips through are guesses dressed up in the plan's own numbers; others rest on rules that nobody has looked up. So read the reason before you act on a confirmed point.
- **One model decides the rest.** "Refuted", "suggestion" and the scope check are the judgment of the Researcher alone.
- **"Confirmed" is about one version.** The report names the version a point was judged on. A later version may already answer it.
- **Mixed free-model quality.** Free models vary in quality and can disappear. Small models sometimes give vague points; the peer review and the novelty filter catch some of this, not all.
- **Five families max on free OpenRouter, and in practice often two.** GLM, Gemma and Intellect answered 2 of 225 tries from 2026-12-21 to 23; the rest came back as "busy". Then NVIDIA and Particle-1 (built on DeepSeek V4.1 Flash) fill their seats, and the opinions are less independent. The page and the report show every such substitution. More families need FreeLLMAPI (`mixed`) or a paid council.
- **Privacy.** Free endpoints may log or train on prompts. Don't put secrets in an idea.
- **Imperfect novelty detection.** It is word-based plus one LLM judge. Two different points phrased alike may be merged; the report lists every merge, so you can check.
- **One run at a time.** On purpose, so two runs never fight over the same rate limit.
- **Estimates.** Call counts are estimates. Retries and repairs add calls; the session cap is the hard limit.
