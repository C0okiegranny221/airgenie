# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

AirGenie is a voice agent that answers IndiGo/DGCA airline-policy questions in Hindi, English and Hinglish from
public documents, with a web demo, an agent console with department tabs (`/console.html`), small self-service
booking changes, a "talk to a person" handover with a callback fallback, elderly mode, and call summaries. README.md has the
user-facing overview; PRODUCT.md and DESIGN.md hold product facts and the web UI's visual system.

## Commands

The repo path contains a space (`airline_voice_agent copy`): quote it in shell commands. Python 3.11 via `uv`;
always run through `.venv/bin/python`.

```bash
uv sync                                      # install (macOS Apple Silicon; also needs `brew install espeak-ng`)
.venv/bin/python -m ingest.run_all [--fetch] # build data/processed, data/lancedb, data/policy.db (PDFs are gitignored)
.venv/bin/python server.py                   # web demo on :8080 (PORT env); listens at once; models warm up in the background (~30-110 s) and calls are refused until /api/health says ready; starts without an API key too (calls then say it's missing)
.venv/bin/python chat.py                     # typed call in the terminal
.venv/bin/python main.py [--vad]             # voice call on the laptop mic/speakers
.venv/bin/python -m pytest                   # all tests: offline, no API key needed
.venv/bin/python -m pytest tests/test_handoff.py::test_caller_and_agent_talk_through_the_department_tab   # one test
.venv/bin/python -m rag.retriever "can I carry a power bank" --route domestic
.venv/bin/python -m eval.retrieval_experiments --ablations   # offline retrieval accuracy/latency
.venv/bin/python -m agent.provider_check     # live provider check (makes API calls)
```

There is no linter or build step. The web UI is plain HTML/CSS/JS in `web/` served by `server.py` (no bundler). After
changing `app.js`, `builder.js` or `styles.css`, bump its `?v=` number in `web/index.html` so browsers reload it.

Side effect to know: `reporting.py` appends every pytest run, call, benchmark and eval to `report/` (gitignored),
via `tests/conftest.py` for tests. Set `REPORT=0` for throwaway runs. Calls also write `calls/<call_id>/`.

## Architecture

**One caller turn** (shared by `server.py`, `chat.py`, `main.py`): `agent/pipeline.run_turn` →
`CallSession.note_details` (regex caller details in `agent/caller_details.py` plus language detection in
`agent/language.py`) → `_prefetch_booking` (if the words contain a demo PNR and that booking's last name,
`get_booking` runs locally and its result is injected as `<booking_lookup>`, saving a tool round) →
`rag/retriever.retrieve` (LanceDB BM25 + bge-m3 vectors, RRF; English turns reranked with MiniLM over the top
`rerank_candidates`) → `CallSession.add_user_turn` → `agent.respond()` streams text while running a manual tool
loop over `rag/tools.run_tool` → `complete_turn` writes the transcript record.

**LLM layer.** `agent/llm.make_agent` picks `agent/llm_openai.OpenAICompatAgent` (Gemini/Groq through the OpenAI
SDK; Gemini 3.5 Flash-Lite by default, Flash as fallback, see `config.PROVIDERS`) or `agent/llm.ClaudeAgent`.
Fallback behaviour lives in `llm_openai._stream`: 8 s read timeout per model, 25 s on the last model left, and a
model that returns 429 is skipped for 10 minutes. `agent/structured.parse` (summaries, eval judge) uses a 90 s
timeout. Tool schemas are Anthropic-style in `rag/tools.TOOL_SCHEMAS` and converted for OpenAI; `run_tool`
validates inputs itself, because streamed tool input skips API-side validation.

**Session memory** (`agent/session.py`): `api_messages` is the exact provider-format history and is append-only,
with one deliberate exception: passages older than `KEEP_PASSAGE_TURNS` are pruned from earlier user messages and
their chunk IDs become sendable again. Passages are otherwise sent once per call (`sent_chunk_ids`). The system
prompt (`agent/prompts.system_prompt`) must stay byte-identical across turns (caching): put per-call values in the
user turn.

**Answers must be grounded.** Figures come from passages or from `data/tables/*.csv`, built into `data/policy.db`
by `ingest/build_tables.py`, which checks each row's verbatim source quote against the parsed text. Disruption tools
compute entitlements so the model never does arithmetic. Demo bookings are in `data/mock/bookings.json`.

**Bilingual output.** The reply language is decided once per call (`CallSession.decide_language`: the first turn
that is Hindi or has 3+ words) and then fixed; `turn_language` still tracks each turn for retrieval's English-only
reranker. Hinglish callers get replies written in Devanagari (prompt rule). `voice/tts.py` routes each
sentence by script to Kokoro's Hindi or English voice, and `voice/sentence_splitter.py` releases speakable pieces
early (including at the Hindi danda `।`).

**Web server** (`server.py`), one WebSocket per call at `/ws`:
- JSON frames carry control and text. Binary frames from the browser are one whole 16 kHz int16 utterance, except
  during a live handover, when they are relayed PCM. The protocol is in the module docstring.
- The caller page is hands-free: Silero VAD runs in the browser (`hands` in `web/app.js`; library, model and ONNX
  runtime vendored in `web/vendor/vad/`, see its README) and sends each utterance when the caller pauses
  (`PAUSE_MS` 1.3 s, elderly 2 s; 0.8 s cut callers off mid-sentence). While
  AirGenie's audio plays, stricter thresholds apply and confident speech stops playback (barge-in). If the VAD can't
  load, the page falls back to push-to-talk. The talk button is a mic on/off switch in hands-free mode.
- Each turn runs `llm_worker` and `tts_worker` threads joined by queues. If no text arrives about 1.2 s after the
  end of speech, a cached "one moment" filler plays: `agent/fillers.py` picks a
  topic set (booking, refunds, baggage, changes, assistance, general) by keyword and cycles its lines per call.
- `gpu.LOCK` serialises the GPU models (STT, TTS). The search models run on the CPU behind their own lock in
  `rag/embed.py`, so concurrent calls only queue for GPU work while LLM calls run in parallel.
- Fixed lines (greeting, fillers, farewells, handover lines) are synthesised once at startup into `_cache`, at
  normal speed and at elderly-mode speed (`<key>:slow`); `Call.clips` picks one.
- Sentiment escalation (`agent/sentiment.py`, keyword rules): an upset turn adds `<caller_mood>upset</caller_mood>`
  (acknowledge first, per the prompt); one angry or two upset turns set the sticky `session.escalated`, and
  `Call.maybe_escalate` offers "Talk to a person" (`handoff_offer` with `reason: "upset"`); the console sorts and tags
  the call. PNR capture: the greeting asks for PNR + last name, and `Call.show_bookings` sends a `booking` card to the
  page the first time each booking is found.
- Elderly mode (`agent/caller_mode.py`): a page switch or "speak slowly"-type phrases set `session.elderly`; the
  user turn then carries `<caller_mode>elderly</caller_mode>` (the system prompt explains it once, so it stays
  cached) and TTS runs at `ELDERLY_SPEED`. A short "repeat that" replays the last reply's clips with no LLM call.

**Operations console** (`ops/`, `server.py` `/ws/console`, `web/console.html`/`console.js`/`console.css`):
- `ops/departments.py` routes a call to refunds / baggage / booking_changes / special_assistance by keyword and
  tool scoring (latest turn weighs most; no signal goes to booking_changes). Re-run after every turn (`Call.track`).
- `ops/records.py` holds the self-service tools (`request_special_assistance`, `update_contact_details`,
  `request_refund`), registered in `rag/tools.TOOL_SCHEMAS`. They write a layer over the demo bookings
  (`calls/records.json`; `get_booking` shows it) and create tickets (`ops/tickets.py`, `calls/tickets.json`).
  `run_tool(name, args, session)` passes the session so changes carry the call id.
- `ops/events.py` is a thread-safe bus: tools run in the LLM worker thread and emit; `ops/console.Hub` posts each
  event to every console socket on that socket's own event loop (`Agent.post`), so nothing assumes one loop.
- The console needs `CONSOLE_KEY` in the URL fragment (`#k=`); without it a random key is made per start and the
  link is printed in the log.

**Talk to a person** (`handoff.py` plus `server.py` plus `web/console.*`, `web/live-audio.js`):
- A request routes the call, creates a `console.Transfer` (several can wait per department) and a handover ticket,
  and rings that department's tab. An optional Telegram ping (per-department chat via `TELEGRAM_CHAT_ID_<DEPT>`)
  links to the tab and is edited with the "call so far" summary from `agent/summary.summarise_so_far`.
- An agent answers from the tab; the caller's `/ws` and the agent's `/ws/console` relay PCM frames. Agents can move
  a transfer to another department. One live transfer per console.
- No answer within `RING_TIMEOUT_S`, or nobody on duty and no Telegram: the caller is offered a callback
  (`callback_offer` → form → callback ticket) instead of more hold.
- The button only appears after `ASK_RE` (caller asks) or `OFFER_RE` (AirGenie offers) matches. `OFFER_RE` is
  tied to the prompt's exact button wording ("Talk to a person" / "टॉक टू ए पर्सन"): change both together.
- Twilio voice was tried and abandoned: the free trial can't place server-initiated calls.

**Custom demo agents** ("Build your own agent" on the home page; `agent/custom.py`, `web/builder.js`):
- A visitor describes a business; `POST /api/agents` makes one structured LLM call (`custom.generate`, rate-limited
  per visitor) that returns an agent profile or a refusal. The seven example chips are hand-written `custom.SAMPLES`
  (`GET /api/agents/samples`): no LLM call. Generated profiles live in memory (`custom.STORE`, newest 300); a call
  names its agent by id, so the page can't hand the server an unchecked profile.
- A custom call is the same `/ws` call (`start` with `agent`, `voice`, `language`): `Call.custom` set, the agent gets
  `custom.system_prompt` (profile inside a fixed template whose rules come last and always apply) and no tools, and
  `custom.run_turn` skips search and booking lookup. Male or female Kokoro voice pairs (`custom.VOICES`); a male
  voice turns off the feminine first-person fix in `voice/tts.py`. No console, handover, booking cards or Telegram;
  at hang-up `custom.report` makes the after-call report the profile defines, shown on the page only.
- The page runs the call in the main call panel (`window.AirGenieCall.startCustom` in `web/app.js`), with a "Demo
  agent" banner, the profile's "Try saying" lines, and a "Want this for your business?" panel after the report.
- Hidden agents: `custom.HIDDEN_SAMPLES` are hand-written agents that are never listed as chips.
  `custom.hidden_match` (rules in `HIDDEN_ROUTES`) sends a matching description straight to one, with no LLM call
  and no rate-limit use; today a hiring screen for a software/SDE role → `sample-hiring-sde`.
- Languages: `custom.LANGUAGES` is english / hindi / hinglish. The card's choice picks the greeting and sets the
  Hindi reply style (`system_prompt(..., style)`); every sample needs all three greetings, Hindi and Hinglish in
  Devanagari only (tested). "Hear it" on the card plays `GET /api/agents/{id}/preview?voice=&language=`, built from
  the same per-voice clip cache the call uses, so a call started after a preview greets with no wait.

**Summaries and notifications.** `agent/summary.generate` runs at hang-up, checks that every quoted figure appears
in what was said or returned by a tool, and saves `summary.json`/`summary.md`. `notify.send_summary` sends to
Telegram if it is configured, otherwise to WhatsApp (Twilio sandbox, capped by `WHATSAPP_MAX_SENDS`). Message text
for all channels is built in `notify/text.py`.

## Tests

Tests are offline: LLM streams are faked with real SDK types (`tests/test_llm_openai.py`, `test_llm_loop.py`), and
the handover relay, console, routing and callbacks are driven end to end through `server.app` with FastAPI's
TestClient and a stubbed Telegram (`tests/test_handoff.py`, `tests/test_ops.py`). TestClient gives each WebSocket its
own event loop, which is why console sends go through `Agent.post`. Tests that touch tickets or records
monkeypatch `ops.tickets.CONFIG` / `ops.records.CONFIG` and call their `reset()`. Tests that build a `CallSession` monkeypatch `agent.session.CONFIG` to a tmp dir.

## Operating notes

- The live demo runs on the developer's Mac behind ngrok (`PUBLIC_URL` in `.env`). Restarting `server.py` drops
  active calls; the page loads at once, but calls say "still loading" until warm-up finishes.
- The server log contains binary progress-bar bytes: read it with `grep -a`.
- The Gemini free tier is rate-limited per day. Heavy testing can exhaust Flash, and then everything runs on
  Flash-Lite.
