# Baseline: stock `llm-council` (Phase 1)

Upstream: https://github.com/karpathy/llm-council at `92e1fcc` (remote renamed to `upstream`, never pushed to).

## How the stock app works

| Stage | What happens | Code |
|---|---|---|
| 1. First opinions | The *current* user message alone is sent to every model in `COUNCIL_MODELS` in parallel (`asyncio.gather`). | `council.stage1_collect_responses` |
| 2. Peer review | Answers are labelled `Response A/B/C…` (`chr(65+i)`), each model writes a free-text review ending in `FINAL RANKING:`; a regex parses it; average rank per model is computed. | `council.stage2_collect_rankings`, `parse_ranking_from_text`, `calculate_aggregate_rankings` |
| 3. Synthesis | The chairman sees all answers + reviews (with model names) and writes one answer. | `council.stage3_synthesize_final` |

**Frontend contract.** `POST /api/conversations/{id}/message/stream` returns Server-Sent Events: `stage1_start`, `stage1_complete {data}`, `stage2_start`, `stage2_complete {data, metadata: {label_to_model, aggregate_rankings}}`, `stage3_start`, `stage3_complete {data}`, `title_complete`, `complete`, `error`. The UI shows tabs per model and de-anonymises labels client-side.

**Storage.** One JSON file per conversation in `data/conversations/`: `{id, created_at, title, messages[]}`; assistant messages hold `{stage1, stage2, stage3}`. `metadata` is not persisted.

## Baseline run (2026-12-21)

Config patched temporarily (not committed) to free models: council `z-ai/glm-5.3:free`, `google/gemma-4-31b-it:free`, `prime-intellect/intellect-4:free`; chairman `nvidia/nemotron-3-ultra-550b-a55b:free`; title `google/gemma-4-26b-a4b-it:free`.

Result: **every call failed and the app reported success.** The stream ended with `complete`; stage 1 and 2 were empty lists, stage 3 contained the string `"Error: Unable to generate final synthesis."` stored as if it were an answer, and the title fell back to "New Conversation". The only hint was one server log line: `python-dotenv could not parse statement starting at line 1` (the local `.env` was malformed, so no API key was sent). The real error text from each model call (`print(...)`) never reached the UI. A successful baseline run is pending a valid `.env`.

## Known defects

From the task brief (all confirmed in code):

1. **Labels break past 26 members.** `chr(65+i)` gives `[`, `\`, … after `Z`; the parser regex `Response [A-Z]` cannot match them, and `Response A` also matches the prefix of a hypothetical `Response AB`.
2. **No conversation history.** Only the current message is sent (`messages = [{"role": "user", "content": user_query}]`).
3. **Hard-coded title model** `google/gemini-2.5-flash` in `generate_conversation_title`.
4. **Failed models are silently dropped** (`query_model` returns `None`, callers skip it; errors only `print`ed).
5. **No retry, backoff or rate limiting**; a fresh `httpx.AsyncClient` per call; all calls fire at once.

Found while reading / running:

6. **Default models no longer exist.** On the live models API (2026-12-21) `google/gemini-3-pro-preview` (the chairman), `x-ai/grok-4` and the title model `google/gemini-2.5-flash` are not listed.
7. **Total failure looks like success** (see baseline run): stage 2 and 3 still run when stage 1 is empty (wasted calls), and the chairman's failure is stored as a normal answer.
8. **SSE parser loses events.** `api.js` splits each network chunk on `\n`; an event split across two chunks fails `JSON.parse` and is dropped (only `console.error`).
9. **Windows encoding bug.** `open(path, 'w')` without `encoding='utf-8'` uses cp1252 on Windows; non-ASCII text can crash or corrupt saves. Writes are also not atomic.
10. **Unvalidated path input.** `conversation_id` from the URL is joined straight into a file path.
11. **Single-turn UI.** The input box is only rendered when a conversation has no messages.
12. **Metadata not persisted** (`label_to_model`, `aggregate_rankings` vanish on reload).
13. **Backend binds `0.0.0.0`**, exposing the app to the local network.
14. Minor: `datetime.utcnow()` is deprecated; `start.sh` is bash-only; `CLAUDE.md` refers to a `test_openrouter.py` that does not exist; no tests.

All of these are addressed by the Idea Council rewrite (Phases 2–6).
