# AirGenie

**A voice agent for Indian air travellers that you talk to in Hindi, English or Hinglish.** Ask about baggage,
refunds, delays, cancellations or denied boarding, and AirGenie answers out loud, from the actual policy
documents. It can look up a booking by PNR, hand you over to a person when you ask for one, and send the team a
summary of every call.

**Live demo:** https://ungreased-finale-unguarded.ngrok-free.dev (running until 3 December 2026; on ngrok's free
plan, click **Visit Site** once)

**Demo video:** https://www.youtube.com/watch?v=ELr3b5UEUgo

> An independent proof of concept built for the Whispr hackathon from public IndiGo and DGCA documents. It is not
> affiliated with or endorsed by IndiGo. The bookings are fictional and nothing can be changed.

![The AirGenie site: a bilingual name board with the live call console below it](docs/screenshots/desktop-home.png)

A live call: a Hinglish question, then a booking lookup. Each reply shows when the voice came back and when the
answer began, plus which policy tools it checked.

![A call in progress, with timing pins under each reply](docs/screenshots/desktop-call.png)

<table>
  <tr>
    <td width="33%"><img src="docs/screenshots/mobile-call.png" alt="AirGenie answering on a phone"></td>
    <td width="33%"><img src="docs/screenshots/mobile-handoff.png" alt="The caller ringing the support team after asking for a person"></td>
    <td width="33%"><img src="docs/screenshots/mobile-rep-desk.png" alt="The support desk page with the caller's briefing and a summary of the call so far"></td>
  </tr>
  <tr>
    <td>On a phone: answers are spoken and shown, with timings.</td>
    <td>Asking for a person: a hold message, then ringback while the support team is called.</td>
    <td>The support team's desk page (sample briefing): who's calling, what was asked, next steps and the caller's mood, then Answer.</td>
  </tr>
</table>

## Try it

1. Open the link and press **Start call**, or tap one of the sample questions.
2. Speak (tap to talk, tap again when done) or type. Try a Hinglish question such as
   *"Meri flight teen ghante late hai, mujhe kya milega?"*
3. Give a demo booking: *"My PNR is P5V1CJ, last name Das. I was denied boarding. What do I get?"*

   | PNR | Last name | Situation |
   |---|---|---|
   | K7Q2PX | Mehta | On time, booked on the website |
   | M4D8RT | Sharma | Delayed 3 h 10 min |
   | Z9F3LW | Qureshi | International flight cancelled with under 24 h notice |
   | T2H6NB | Iyer | Travelling with an infant, booked recently |
   | P5V1CJ | Das | Denied boarding (overbooked) |

4. Let AirGenie change something itself: *"My PNR is K7Q2PX, last name Mehta. I need a wheelchair to my seat."*
   Open the agent console (`/console.html`, link in the server log) to watch the record change during the call.
5. Ask for a person (*"Can I talk to someone from customer support?"*) and tap **Talk to a person**. Answer it from
   the department's tab in the console. If nobody answers, AirGenie offers a callback instead of more hold.
6. Turn on **Elderly mode**, or say *"please speak slowly"*; say *"repeat that"* to hear the last answer again.
7. Hang up to get the call summary.

Every reply shows how long it took: when the voice came back, and when the answer began.

## What it does

- **Bilingual voice.** A Whisper model fine-tuned for Hinglish writes what you say in Roman script. Replies to
  Hinglish callers are written in Devanagari and spoken by a Hindi voice; English callers get an English voice.
- **Grounded answers.** Hybrid search (keyword plus meaning) over five public policy documents. Every fee, weight
  or deadline comes from a retrieved passage or from a policy table whose figures are quoted word for word from the
  source. Policy tools compute entitlements (delay meals, cancellation and denied-boarding compensation, refund
  timelines) from the booking's facts, so the model never does the arithmetic.
- **Fast enough to feel like a call.** Answers are spoken sentence by sentence while the rest is still being
  written. If the model hasn't started after about 1.2 s, AirGenie says "one moment" in your language. A PNR and
  last name are looked up before the model is even asked, which saves a tool round trip.
- **Small changes with no human involved.** AirGenie can add special assistance (wheelchair, visual or hearing
  support, an escort for a senior citizen), change the phone number or email on a booking, and file a full refund
  when the airline cancelled the flight. It reads the change back and gets a yes first. Each change is saved on the
  booking and appears on the agent console while the call is still going. Anything bigger (date or name changes,
  compensation, complaints) becomes an open request for a person.
- **Departments and routing.** The agent console (`/console.html`) has a tab each for Refunds, Baggage, Booking
  changes and Special assistance. AirGenie routes every call to one of them from what was asked and which tools ran,
  and sends the end-of-call summary there as a ticket.
- **Talk to a person.** When you ask for one (or AirGenie can't help), the call rings in the right department's tab
  with a briefing: the booking details, what was asked, unresolved points, next steps and your mood so far. An agent
  taps Answer and you talk through the browser; the audio is relayed by the server, so no phone network is needed.
  An agent can move a waiting caller to another department. Each department can also get a Telegram ping with a
  link to its tab.
- **Callback instead of hold.** If nobody answers within 45 s, or nobody is on duty for that department, AirGenie
  offers to book a callback instead. The callback lands in the department's tab with your number and the call notes.
- **Elderly mode.** A switch on the page, or saying "please speak slowly" or "I'm a senior citizen", gives slower
  speech, shorter and simpler sentences, and key figures repeated. "Repeat that" or "phir se boliye" replays the
  last answer word for word, instantly, with no model call.
- **Call summaries.** When you hang up, a structured summary (questions, answers, sources, unresolved items,
  follow-ups, sentiment) is written, every figure in it is checked against what was actually said, and it is sent
  to the team on Telegram.

## How it works

```
browser mic ──► push-to-talk, 16 kHz ──► speech check (Silero VAD) ──► Hinglish Whisper (local)
   ──► language + caller details (PNR, route, fare, delay) ──► booking prefetch
   ──► hybrid retrieval: LanceDB BM25 + bge-m3 vectors, RRF, English rerank (local, CPU)
   ──► Gemini 3.5 Flash-Lite, streamed, with policy and booking tools (cloud; Flash as fallback)
   ──► sentence splitter ──► Kokoro TTS, Hindi or English voice (local) ──► browser speaker

self-service tools (assistance, contact, refund) ──► record changes ──► live on the agent console
"Talk to a person": route to a department ──► rings in its console tab (+ optional Telegram ping)
   ──► agent answers ──► server relays 16 kHz PCM both ways; no answer ──► callback ticket
hang up: structured summary ──► figure check ──► Telegram
```

Everything except the language model runs locally on one MacBook (Apple Silicon); the web server, speech models
and search share it, with one lock so concurrent calls take turns on the GPU.

## Measured

From the project's test runs (16 Oct and 28 Nov 2026). Speech figures use synthetic voices.

| | Result |
|---|---|
| Words misheard (word error rate) | 2.2% English, 3.4% Hinglish |
| Answers judged correct | 30 of 32 (2 partly right, none wrong) |
| Right passage in the top 4 | 18 of 20 English, 10 of 12 Hinglish |
| Speech to text | about 0.9-1.9 s per utterance |
| Speech synthesis | about 0.65 s per sentence |
| Booking question, end of speech to answer audio | 3.2 s (was 10.1 s before the booking prefetch) |

The language model is the slowest and most variable step: on the free tier its first words take anywhere from
about 1.5 s to over 10 s depending on load.

## Run it with Docker

The quickest way to run your own copy, on any machine with [Docker](https://docs.docker.com/get-docker/):

```bash
git clone https://github.com/C0okiegranny221/airgenie.git && cd airgenie
cp .env.example .env        # then add your free GEMINI_API_KEY from aistudio.google.com
docker compose up --build   # then open http://localhost:8080
```

- The site opens straight away. The first start then downloads about 5 GB of speech and search models into a
  Docker volume, so calls only work once the logs say "server ready". Until then, Start call says the models are
  still loading. Later starts take about a minute.
- The `.env` file is optional. Without it everything still starts, and Start call says the Gemini key is not set.
- The search index is included in the repo, so there is nothing else to build.
- Spoken questions are slow in Docker (see below); typed questions are not. For full-speed voice, use the live demo
  or run it natively on a Mac.
- The microphone works at `http://localhost`. Browsers only allow it on localhost or HTTPS.
- Telegram summaries and department pings switch on when `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are set in
  `.env` (`PUBLIC_URL` adds console links to them). The agent console works without them.
- To use another port, run `AIRGENIE_PORT=9000 docker compose up`.

### Why voice is slower in Docker

Docker gives the same answers as the live demo, because it runs the same models, code and search index. In our
test, spoken questions were transcribed word for word and answered the same way. Only the speed differs.
Measured on a 10-core Apple Silicon Mac:

| Step | Native on the Mac | In Docker on the same Mac |
|---|---|---|
| Speech to text | about 1-2 s | about 19 s |
| Policy search | about 0.4-0.6 s | about 2-4 s |
| Gemini, first words | about 1-3 s | about 1-3 s (runs in the cloud either way) |

The reasons:

- **No GPU in the container.** On a Mac, Docker runs containers inside a Linux virtual machine, and macOS does not
  let that machine use the Apple GPU. Natively, the speech model runs on the GPU (`mps`). In Docker the same code
  falls back to the CPU.
- **A large speech model.** Speech recognition uses a Hinglish fine-tune of Whisper large-v3-turbo (about 809
  million parameters). A GPU runs it in parallel; a CPU is roughly 10-20 times slower for a model this size.
- **Heavier arithmetic on the CPU.** The model runs in 16-bit floating point on the GPU but 32-bit on the CPU,
  where 16-bit is slow or unsupported.
- **Virtual machine overhead.** The container shares the Mac's CPU and a fixed memory allowance with everything else
  running, so search is slower too.

On an Intel or AMD laptop without a GPU, expect speech recognition to be about as slow, or slower. The image is
CPU-only, so an NVIDIA GPU is not used either.

## Run it yourself

Requirements: macOS on Apple Silicon, Python 3.11, [`uv`](https://docs.astral.sh/uv/), `brew install espeak-ng`,
and a free Gemini API key from aistudio.google.com. The first run downloads about 5 GB of models.

```bash
uv sync
cp .env.example .env                       # add GEMINI_API_KEY
# the search index and policy tables are included; rebuild with `.venv/bin/python -m ingest.run_all --fetch`
.venv/bin/python server.py                 # web demo on http://127.0.0.1:8080
```

Other ways in:

```bash
.venv/bin/python chat.py          # a call in the terminal, typed
.venv/bin/python main.py          # a voice call on the laptop mic and speakers (push-to-talk; --vad for hands-free)
.venv/bin/python -m pytest        # unit tests: no network, no API key
```

To make the web demo public, put a tunnel in front of port 8080 (e.g. `ngrok http 8080`) and set `PUBLIC_URL`.

### Settings (`.env`)

| Setting | What it does |
|---|---|
| `PROVIDER`, `MODEL` | `gemini` (default, Flash-Lite), `groq` or `claude`; `MODEL` overrides the provider's default |
| `GEMINI_API_KEY` / `GROQ_API_KEY` / `ANTHROPIC_API_KEY` | Key for the chosen provider |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Where call summaries and "talk to a person" briefings go. Create a bot with @BotFather, message it once, then run `.venv/bin/python -m notify.telegram --setup` |
| `PUBLIC_URL` | The public address of the demo; used for console links in Telegram pings |
| `CONSOLE_KEY` | Key for the agent console (`/console.html#k=<key>`). Without it a random key is made at start-up and the console link is printed in the server log |
| `TELEGRAM_CHAT_ID_REFUNDS` etc. | Optional per-department Telegram chat (`_REFUNDS`, `_BAGGAGE`, `_BOOKING_CHANGES`, `_SPECIAL_ASSISTANCE`); `TELEGRAM_BOT_TOKEN_<DEPT>` likewise. Unset ones fall back to the defaults |
| `HANDOFF_MAX_SECONDS` | Longest call with a person (default 600) |
| `STT_ENGINE` | `hinglish` (default) or `english` |
| `TTS_VOICE_HINDI`, `TTS_VOICE` | Kokoro voices for Hindi and English replies |
| `EMBED_DEVICE` | `cpu` (default; steadier) or `mps` for the search models |

## Code map

| Path | What it does |
|---|---|
| `server.py` | Web server: one WebSocket per call, streaming speech in and out, the console socket and audio relay |
| `web/` | The site (`index.html`, `app.js`), live audio (`live-audio.js`) and the agent console (`console.html`, `console.js`) |
| `ops/` | Departments and routing, the self-service record changes, tickets, and the console's live state |
| `agent/` | Call memory, prompts, the LLM loops with tools, booking prefetch, caller details, call summary |
| `rag/` | Hybrid retrieval and the policy and booking tools |
| `voice/` | Whisper STT, Kokoro TTS, Silero VAD, sentence splitter |
| `handoff.py` | "Talk to a person": detection, fixed hold/callback lines, briefings, the console key |
| `notify/` | Telegram (and optional WhatsApp) messages |
| `ingest/` | Source documents to sections, chunks, the search index and the policy tables |
| `data/tables/`, `data/mock/` | Policy figures with source quotes; the fictional demo bookings |
| `eval/`, `tests/` | Retrieval, voice and answer evaluations; unit and integration tests |

## Limitations

- Sources: DGCA CAR Section 3 Series M Part IV and IndiGo's Conditions of Carriage, passenger-rights notices and
  baggage policy, as retrieved on 16 October 2026. Change and cancellation fee amounts and per-kg excess baggage
  rates are not in those documents. The policy tables are checked against the source text automatically but still
  need human review.
- The free Gemini tier is rate-limited, and its speed varies with load.
- Callbacks are tickets for a person to act on: the demo doesn't dial phone numbers.
- Routing uses keyword and tool rules, not a model; an agent can move a misrouted caller from the console.
- Self-service changes apply to the fictional demo bookings only (saved in `calls/records.json`).
- Code-mixed speech quality has been checked by ear on a limited set of samples.
- Don't send real customer data through a free LLM tier.
