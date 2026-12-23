# Idea Council

AI models from different families criticise an idea over several rounds, and a chairman rewrites the plan. A run ends when it can show that it has run out of new, useful points, or when a budget ends. Built from Karpathy's llm-council. `README_IDEA_COUNCIL.md` explains it for users.

## Commands

- App: `start.bat` on Windows, `./start.sh` elsewhere. The API is on 127.0.0.1:8001 (`uv run python -m backend.main`), the page on 127.0.0.1:5173 (`cd frontend; npm run dev`).
- Without the page: `uv run python -m backend.cli --idea-file idea.md --config lean`. `--mock` is a free demo, `--dry-run` shows the cost, `--check-models` shows what is available.
- Tests: `uv run pytest -q`, all offline with fake models. Page: `cd frontend; npx eslint src; npm run build`.
- Once per clone: `git config core.hooksPath .githooks` turns on the commit and push checks.
- `uv` is in `%USERPROFILE%\.local\bin` if it is not on PATH.

## Easy to get wrong

- `backend/council.py`, `config.py`, `openrouter.py`, `storage.py` and the page's `ChatInterface` and `Stage1-3` are Karpathy's originals: unused, kept for reference. The council itself is `backend/engine/`.
- OpenRouter's models, prices and limits change often. Look at the live API or its docs before relying on one, and write `unverified` if you can't.

## Decisions and their reasons

- **It stays the author's idea.** The council may make it smaller, cheaper or safer. Another product, user or business becomes a question to the author. One run had turned a map for athletes into an inspection service for cities. The verdict on the author's idea comes first, apart from the one on the council's version.
- **What the author states as known, and what they ask, reaches everybody.** The critics see only the chairman's summary. It once turned checked prices into claims to attack and dropped all five questions. So facts go into the ledger, every question gets an answer, and the app warns when the summary loses a number.
- **"Confirmed" needs a named failure** of the plan as written that follows from the plan itself or from a rule. Suggestions, missing details and guesses about people don't stop a run from ending and don't change a late plan, because critics never run out of them.
- **From round 4 on, only what the evidence pass confirmed counts.** Told that only serious points matter, critics call nearly everything serious, so their own grades can't decide when to stop. Once something is confirmed, the chairman also changes other things: 5 of 11 late changes in the fourth paid run.
- **The app writes under each verdict which of its points were confirmed, and for which version.** The chairman is told to call only confirmed points confirmed, and in four of five paid runs it did so with others.
- **A link that a model writes is never shown as checked**, only one that came back from a web search. The critics have no web access and still cite about 50 links a run.
- **Every failed, replaced or unanswered call is visible** in the log, the page and the report. It counts toward the money cap at its highest possible price when the real one is unknown.
- **Judge prompts change by measurement, not by reading well.** One that was tested only on true objections confirmed 24 of 24. The second look cut wrong confirmations from 58 to 7 of 76 on the points it was written for, but only from 70 to 43 of 103 on new ones. In the fourth paid run 2 of 6 confirmed points were real flaws, in the fifth 2 of 5. Both times a wrong one was about an outside rule (a map licence, a VAT rule) whose official text says the opposite: it kept the fourth run from ending as exhausted and went into the fifth run's final plan. The judge cannot look rules up while web search is off. Three more tries missed the goal with cheap models: rewording, a checker that must quote the plan, two judges that must agree. A stronger judge is untested.

## Working here

- Ask the author before anything that costs money (name the cap), installs software system-wide, deletes something you did not make, or publishes anywhere but this repo. Show a short plan before a big redesign. Decide the rest yourself and show the result.
- These checks hold what must always hold. If one stops you, fix the cause; loosening a check needs the author's yes.
  - `Gateway` sends nothing that costs money without a person's yes, backups and web search included (`tests/test_money_gate.py`).
  - `tests/test_house_rules.py`: judge prompts are locked to their last measurement, only one file talks to the providers, no file passes 500 lines.
  - `.githooks`: no key, `.env`, saved run, private email address or empty junk file gets committed, and no history with that address gets pushed.
  - `.claude/settings.json`: Claude Code can't read `.env`, and it asks before any command with `--allow-paid`, also in auto mode. It only counts in the folder a session starts in, so a copy belongs in the parent folder if you start there.
