---
name: idea-council
description: Put an idea in front of the Idea Council (several AI models from different families that critique, stress-test and improve it over rounds until they run out of new points), then read the report and help with what is left - drafting cheap experiments for points that need real-world data and researching points that are still unresolved. Use when the user wants an idea, plan, product or proposal critiqued, stress-tested, red-teamed or "run past the council".
---

# Idea Council

Run commands from the folder that holds `backend/cli.py`. On Windows, uv is in `%USERPROFILE%\.local\bin` if it is not on PATH.

## Run it

1. Put the idea into a file in the user's own words, for example `reports/idea-<slug>.md`. Don't improve it: the council makes its own neutral version.
2. Look at the cost: `uv run python -m backend.cli --config <config> --dry-run` is free. It shows the calls, the calls left today and the price.
   - `council`: 5 free seats, about 55 calls. Needs OpenRouter's 1000 free calls a day.
   - `lean`: 4 free seats, about 46 calls. Fits 50 free calls a day.
   - `mixed`: more families, needs FreeLLMAPI on localhost:3001.
   - `audited` and `paid`: real money, up to $1 a run.
3. Start it in the background, it can take an hour: `uv run python -m backend.cli --idea-file <file> --config <config>`. The last line is `REPORT: <path>`. Exit code 0 means that it ended normally (exhausted, budget or round limit), 1 an error, 2 refused.

A free run that fits into today's calls needs no extra question. `--allow-paid` (money) and `--yes` (more calls than are left today) stand for the user's own yes, so add them only after the user agreed to that amount. `--mock` is a free demo with fake models. If the key is missing, the user puts it into `.env` themselves.

## Tell the user what came out

Read the whole report first.

- **Why it stopped.** Only "exhausted" means that it ran out of points. With "budget" or "max_rounds" it was cut off: say so.
- **The verdict on the user's idea**, with its confidence, before anything else about the plan. The line under it says which of its points were confirmed, and for which version. If none was confirmed for the idea itself, the verdict is an opinion: say so. The second verdict is about the council's rewrite: call it that.
- **Confirmed risks, each checked by you.** "Confirmed" is what the models agreed on, not proof: in a test they also confirmed 43 of 103 points that were not flaws. Does the plan really say that, or is it a guess about people or the world? Say which ones hold and why. Each names the version it was judged on, and a later one may already answer it.
- **Guesses and extras**, apart from the risks: points marked "First ruled a flaw, but …", suggestions and missing details, if they are useful.
- **Other directions** (another product, user or business). The council did not follow them. The user decides.
- **What was refuted**, and any note under "Final proposal", such as that nobody has checked the last version.
- **Failed or replaced models**, from "Model calls".

Only `verified source` means that a page was fetched. `reasoned` is argument or arithmetic and `unverified` is unchecked, so present neither as a fact.

## Help with what is left

- **Needs real-world data:** draft the cheapest experiment that settles it, ideally within a week and EUR 50: hypothesis, metric, pass mark set beforehand, steps, time and cost. Start from the point's "Cheapest test" and "Would settle it".
- **Can be looked up:** research it, give the sources with links, and say what you could not confirm.
- **"Questions for you":** ask the user. The answers can go into the page's step panel as facts, or into a new run on the final proposal.
