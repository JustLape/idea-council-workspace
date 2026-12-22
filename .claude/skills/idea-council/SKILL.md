---
name: idea-council
description: Put an idea in front of the Idea Council (several AI models from different families that critique, stress-test and improve it over rounds until they run out of new points), then read the report and help with what is left - drafting cheap experiments for points that need real-world data and researching points that are still unresolved. Use when the user wants an idea, plan, product or proposal critiqued, stress-tested, red-teamed or "run past the council".
---

# Idea Council

The project root is the folder that holds `backend/cli.py` and `config/`. Run every command from there.
On Windows, uv is in `%USERPROFILE%\.local\bin` if it is not on PATH.

## 1. Before a real run (it uses the user's free daily quota)

1. Put the idea in a file, in the user's own words (e.g. `reports/idea-<slug>.md`). Do not improve it first: the
   council rewrites it neutrally itself.
2. Check the cost, which is free and makes no model calls:

   ```
   uv run python -m backend.cli --config lean --dry-run
   ```

   It prints the calls per round, the calls needed to reach "exhausted", and the calls left today.
3. Pick a config:
   - `lean` (4 seats, ~46 calls to exhaust) on OpenRouter's free tier (50 calls/day);
   - `council` (5 seats, ~55 calls) once the user has 1000 calls/day;
   - `mixed` only when FreeLLMAPI is running on localhost:3001;
   - `audited` and `paid` cost real money ($1 cap): only after the user agreed to that amount, with `--allow-paid`.

   `--check-models` verifies the models still exist (free).
4. Tell the user the estimate and ask before starting. A real run spends part of the day's quota.
   Never add `--yes` unless the user agreed to run past today's budget.
5. Never open, print or edit `.env`. If the CLI says a key is missing, ask the user to add it.

## 2. Run

```
uv run python -m backend.cli --idea-file <file> --config lean --mode auto
```

- Use `--mock` for a free demo with fake models (also good for checking that setup works).
- `--max-rounds N` caps rounds.
- Step mode (`--mode step`) needs an interactive terminal; from Claude Code, use auto.
- It takes minutes; run it in the background and wait for it to exit.
- The last line is `REPORT: <path>`. The exit code is 0 for any normal stop (exhausted, budget, round limit), 1 for an error and 2 for a refusal.

The session also appears in the web UI (`start.bat` or `start.ps1` on Windows, `./start.sh` elsewhere, then http://127.0.0.1:5173).

## 3. Read the report and report back honestly

Read the whole Markdown report. Summarise for the user:

- **Result and stop reason.** "Exhausted" is backed by evidence. "budget" or "max_rounds" means the council was cut
  off: say it was NOT exhausted and how many calls a resume would need.
- **Verdict on the user's idea** (kill / pivot / pursue) and its confidence. Give this one first. The verdict on the
  council's version is about the council's rewrite: name it as that, never as a verdict on the idea.
- **Top risks.** Confirmed ones come first. "Confirmed" is what the models agreed on, not proof: in a test they also confirmed about 4 in 10 points that were not flaws. So check each one against the proposal yourself (does the plan say that, or is it a guess about people or the world?) and tell the user which ones hold and why. Each says which version it was judged on; a later one may already answer it.
- **"First ruled a flaw, but …"** marks a point that a second model took back: a guess somebody has to check, or a
  missing detail. Never present it as a confirmed risk.
- **Suggestions and missing details** are not flaws. Mention the useful ones, apart from the risks.
- **Other directions** (another product, user or business), if any. The council did not follow them. The user decides.
- What was **refuted**: objections that turned out not to hold.
- Any note under "Final proposal", such as that no critic has checked the last version.
- How claims are backed:
  - `verified source` has a URL that was fetched by web search;
  - `reasoned` is argument or arithmetic only;
  - `unverified` is not checked.

  Never present `reasoned` or `unverified` claims as facts.
- **Failures and substitutions** from the "Model calls" section, if any.

## 4. Help with what is left

For each item under "What remains unresolved":

- **Needs real-world data.** Draft the cheapest experiment that settles it, in under a week and under 50 EUR where possible. Include:
  - the hypothesis;
  - the metric and the pass/fail threshold, decided before running it;
  - the steps;
  - the time and cost.

  Start from the point's "Cheapest test" and "Would settle it" lines.
- **Still open, desk-researchable.** Research it with the web tools you have. Quote sources with URLs. Say clearly
  what you could not confirm. Do not mark anything verified unless you read the source yourself.
- **"Questions for you"** near the top of the report. Ask the user. Their answers can be fed into a new step-mode run, or added as facts in the web UI's step panel.

Then offer to re-run on the revised proposal (the report's "Final proposal") with the new facts.
