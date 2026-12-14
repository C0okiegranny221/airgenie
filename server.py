"""Web demo: the same call pipeline as main.py, driven from a browser over one WebSocket per call.

    .venv/bin/python server.py            # http://127.0.0.1:8080 (PORT=...); ngrok http 8080 makes it public

Protocol (JSON text frames, plus binary frames for audio):
  browser -> server   {"type": "start", "elderly"?, "language"?}   open the call (greeting is spoken); language:
                                                            an extra language picked on the page (agent/languages.py:
                                                            spanish|french|italian|portuguese), fixed for the call;
                                                            without it English/Hindi is guessed from the first turn
                      {"type": "start", "agent", "voice", "language", "elderly"?}   a custom demo agent's call
                                                            (agent/custom.py): agent id from /api/agents, voice
                                                            female|male, language english|hindi|hinglish or an
                                                            extra language (agent/languages.py); it sets the
                                                            greeting, and how to reply to Hindi speakers)
                      <binary> int16 LE mono 16 kHz         one whole utterance, cut by Silero VAD in the page when
                                                            the caller pauses (push-to-talk release as a fallback)
                      {"type": "text", "text": "..."}       typed instead of spoken
                      {"type": "elderly", "on": bool}       elderly mode switch (slower, simpler replies)
                      {"type": "repeat"}                    say the last reply again (no LLM call)
                      {"type": "handoff_request"} | {"type": "handoff_end"}
                      {"type": "callback_request", "phone", "when"} | {"type": "callback_decline"}
                      {"type": "end"}                       hang up -> summary (+ Telegram/WhatsApp)
  server -> browser   {"type": "status", "state": ...}      idle | transcribing | thinking | speaking | summarising
                      {"type": "transcript", "text", "language"}
                      {"type": "delta", "text"}             streamed reply text
                      {"type": "audio", "text", "filler"}   followed by one binary frame: a WAV of that sentence
                      {"type": "turn_done", "timings", "tools", "model"}
                      {"type": "summary", ...} | {"type": "nospeech"} | {"type": "error", "message"}
                      {"type": "elderly", "on", "auto"}     elderly mode turned on by what the caller said
                      {"type": "handoff_offer" | "handoff_ringing" | "handoff_live" | "handoff_result", ...}
                      {"type": "callback_offer", "department", "phone"} | {"type": "callback_booked", ...}
                      {"type": "callback_invalid", "message"}
                      {"type": "booking", "pnr", "passengers", "flights", "status"}   a booking was found (PNR capture)
                      handoff_offer carries "reason": "upset" when the caller sounded upset (sentiment escalation)
                      In a custom-agent call "ready" carries "agent" {name, business}, and "summary" carries
                      "custom": true and the agent's after-call report; nothing reaches the console or Telegram.

HTTP: GET /api/agents/samples (hand-written example agents), POST /api/agents {"description"} (generate one),
GET /api/agents/{id}/preview?voice=&language= (the greeting as a WAV, for the card's "Hear it").

The operations console (web/console.html) has its own socket, /ws/console: see ops/console.py.

Local models (STT, TTS, embeddings) run one at a time behind gpu.LOCK; LLM requests run in parallel.
"""
import asyncio
import io
import json
import os
import queue
import threading
import time
from contextlib import asynccontextmanager

import numpy as np
import soundfile as sf
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from agent import caller_mode, fillers, languages
from agent import custom as custom_mod
from agent import summary as summary_mod
from agent.end_detection import is_goodbye
from agent.llm import make_agent
from agent.pipeline import complete_turn, end_call, run_turn
from agent.prompts import GREETING, farewell, greeting as greeting_line
from agent.session import CallSession
from config import CONFIG, ROOT
from gpu import LOCK
import handoff
import notify
from ops import console as console_mod
from ops import departments, records, tickets
from rag.embed import warmup as warm_retrieval
from rag.retriever import retrieve
from voice import elevenlabs, stt, tts
from voice.sentence_splitter import SentenceSplitter
from voice.vad import speech_seconds

MAX_ACTIVE_CALLS = 4  # free-tier LLM rate limits; more callers get a "busy" message
MAX_TURNS = 25
MAX_AUDIO_S = 30
MAX_TEXT_CHARS = 600
MIN_SPEECH_S = 0.3
# No reply text this long after the caller stopped speaking -> say a short "one moment" so the line never sounds
# dead. Measured from the end of speech (speech-to-text itself takes ~1-2 s), but never sooner than
# FILLER_MIN_WAIT_S after the model was asked, so a quick answer isn't preceded by a pointless filler.
FILLER_AFTER_S = 1.2
FILLER_MIN_WAIT_S = 0.4

_cache: dict[str, list[tuple[str, bytes]]] = {}
_hub = console_mod.Hub()  # the operations console: agents on duty, transfers, calls in progress
_hub.attach()  # ticket and record changes reach every open console


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)
_active = threading.Semaphore(MAX_ACTIVE_CALLS)


def wav_bytes(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.asarray(audio, dtype=np.float32), CONFIG.tts_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _sentences(text: str) -> list[str]:
    splitter = SentenceSplitter()
    return splitter.feed(text + " ") + splitter.flush()


def _speak_local(text: str, speed: float = 1.0, voices: tuple[str, str] | None = None,
                 language: str | None = None, voice: str | None = None) -> list[tuple[str, bytes]]:
    return [(s, wav_bytes(tts.synthesize(s, voice=voice, speed=speed, voices=voices, airline=voices is None,
                                         language=language, local=True)))
            for s in _sentences(text)]


def _all_on_disk(text: str, voices, language, voice) -> bool:
    return all(elevenlabs.is_cached(s, voice, 1.0, voices, voices is None, language) for s in _sentences(text))


# Fixed lines currently held in their local-voice version, waiting for ElevenLabs: tag -> (args, store, next try).
# Without this, a line that fell back once (network down at its first use) stayed local for the whole run.
_placeholders: dict = {}
_upgrading: set = set()
UPGRADE_RETRY_S = 30.0
# How long a fixed line that isn't on disk yet waits for its ElevenLabs version before the local voice speaks it.
# Without a wait, a line's first use was always the local voice: at handover the "please hold" line switched to the
# old voice mid-call (2026-12-13). Lines are still made only when a call first needs them, never ahead of time.
FIXED_WAIT_S = float(os.getenv("FIXED_LINE_WAIT_S", "3"))


def _upgrade(tag, args: tuple, store) -> tuple[threading.Event, dict] | None:
    """Make the ElevenLabs version of a fixed line in the background and swap it in; retried later if it fails.
    Returns (done, box): box["clips"] holds the ElevenLabs version once done is set, if it worked. None if this line
    is already being made."""
    if tag in _upgrading:
        return None
    _upgrading.add(tag)
    done, box = threading.Event(), {}

    def run():
        try:
            better = _speak(*args)
            if _all_on_disk(args[0], args[2], args[3], args[4]):
                box["clips"] = better
                store(better)
                _placeholders.pop(tag, None)
                return
        except Exception as e:
            log(f"[lines] ElevenLabs version failed: {type(e).__name__}: {e}")
        _placeholders[tag] = (args, store, time.monotonic() + UPGRADE_RETRY_S)
    try:
        threading.Thread(target=lambda: (run(), _upgrading.discard(tag), done.set()), daemon=True).start()
    except Exception:
        _upgrading.discard(tag)
        return None
    return done, box


def _retry_placeholder(tag) -> None:
    """A cached line is being used again: if it's still the local version, try ElevenLabs again (rate-limited)."""
    p = _placeholders.get(tag)
    if p and time.monotonic() >= p[2] and _lazy():
        _upgrade(tag, p[0], p[1])


def _speak_fixed(text: str, speed: float, voices, language, voice, store, tag=None) -> list[tuple[str, bytes]]:
    """A fixed line, made the first time a call needs it. With ElevenLabs, if every sentence is already on disk it's
    read from there; otherwise ElevenLabs makes it now, and the line waits up to FIXED_WAIT_S for it, so its first use
    is in the same voice as the rest of the call. Past that (slow network) the local voice speaks it and the
    ElevenLabs version is swapped in for next time via `store(clips)` (retried every UPGRADE_RETRY_S while it fails):
    a greeting must never hang on a slow network (2026-12-13: a call waited 7 s for a connect timeout)."""
    if not _lazy() or _all_on_disk(text, voices, language, voice):
        return _speak(text, speed, voices, language, voice)
    args = (text, speed, voices, language, voice)
    job = _upgrade(tag or args, args, store) if elevenlabs.available() else None
    if job is not None and job[0].wait(FIXED_WAIT_S) and "clips" in job[1]:
        return job[1]["clips"]
    clips = _speak_local(text, speed, voices, language, voice)
    if job is None and not elevenlabs.available():
        _upgrade(tag or args, args, store)              # network paused: no wait now; swapped in or retried later
    return clips


def _speak(text: str, speed: float = 1.0, voices: tuple[str, str] | None = None,
           language: str | None = None, voice: str | None = None) -> list[tuple[str, bytes]]:
    """Text -> [(sentence, wav)], one entry per sentence so Hindi and English get the right voice. voices: a custom
    demo agent's (English, Hindi) pair. language: an extra language's voice (agent/languages.py); voice: another
    voice of that language (a custom agent's, custom.tts_voice)."""
    splitter = SentenceSplitter()
    return [(s, wav_bytes(tts.synthesize(s, voice=voice, speed=speed, voices=voices, airline=voices is None,
                                         language=language)))
            for s in splitter.feed(text + " ") + splitter.flush()]


# Custom demo agents' fixed lines (greetings, fillers, goodbyes) per voice, language and speed, made on first use
# and kept. language: an extra call language (agent/languages.py), or None for English/Hindi.
_custom_clips: dict[tuple, list[tuple[str, bytes]]] = {}
_custom_clips_lock = threading.Lock()


def _extra(language: str | None) -> str | None:
    return language if languages.get(language) else None


def custom_speak(text: str, voice: str, speed: float = 1.0, language: str | None = None) -> list[tuple[str, bytes]]:
    language = _extra(language)
    key = (voice, language, text, speed)
    with _custom_clips_lock:
        if key in _custom_clips:
            _retry_placeholder(("custom", key))
            return _custom_clips[key]
    def store(better):
        with _custom_clips_lock:
            _custom_clips[key] = better
    clips = _speak_fixed(text, speed, custom_mod.VOICES[voice], language, custom_mod.tts_voice(language, voice), store,
                         ("custom", key))
    with _custom_clips_lock:
        if len(_custom_clips) > 400:
            _custom_clips.clear()
        _custom_clips[key] = clips
    return clips


def custom_cached(text: str, voice: str, speed: float = 1.0, language: str | None = None) -> list[tuple[str, bytes]] | None:
    with _custom_clips_lock:
        return _custom_clips.get((voice, _extra(language), text, speed))


def prepare_custom_lines(voice: str, speed: float, language: str | None = None) -> None:
    """Fillers and goodbyes for this voice and the call's language, in the background after the greeting, so
    they're ready when needed."""
    try:
        if language := _extra(language):
            stt.warm_language(language)  # load its recogniser before the caller's first words
            sets = [language]
        else:
            sets = ["english", "hinglish"]
        if _lazy():  # ElevenLabs: each filler is made the first time it's wanted (custom_filler), not all now
            return
        for key in sets:
            for line in [*custom_mod.FILLERS[key], custom_mod.FAREWELL[key]]:
                custom_speak(line, voice, speed, language)
    except Exception as e:  # a missing filler is skipped, never fatal
        log(f"[custom] preparing lines failed: {type(e).__name__}: {e}")


# key -> (text, language) of every fixed line, so a line that isn't made yet can be made when first needed.
_line_text: dict[str, tuple[str, str | None]] = {}


def _lazy() -> bool:
    """With ElevenLabs, fixed lines are voiced the first time a call needs one (then kept in memory and on disk in
    calls/tts_cache), not all at startup: nothing is billed for lines no call uses. Local voices cost nothing, so
    they still make everything at startup and calls never wait."""
    return elevenlabs.enabled()


def _cache_line(key: str, text: str, language: str | None = None) -> None:
    """A fixed line at normal speed, and at elderly-mode speed under "<key>:slow". Lazy mode only registers it."""
    _line_text[key] = (text, language)
    if _lazy():
        return
    _cache[key] = _speak(text, language=language)
    _cache[f"{key}:slow"] = _speak(text, caller_mode.ELDERLY_SPEED, language=language)


def make_line(key: str, slow: bool = False) -> list[tuple[str, bytes]]:
    """One registered fixed line at one speed, made now if it isn't cached yet."""
    want = f"{key}:slow" if slow else key
    if want not in _cache:
        text, language = _line_text[key]
        _cache[want] = _speak_fixed(text, caller_mode.ELDERLY_SPEED if slow else 1.0, None, language, None,
                                    lambda better: _cache.__setitem__(want, better), want)
    else:
        _retry_placeholder(want)
    return _cache[want]


_making: set[str] = set()


def make_line_later(key: str, slow: bool = False) -> None:
    """Make a line in the background (a filler that wasn't ready this time will be next time)."""
    want = f"{key}:slow" if slow else key
    if want in _making or want in _cache or key not in _line_text:
        return
    _making.add(want)

    def run():
        try:
            make_line(key, slow)
        except Exception as e:
            log(f"[lines] making {want} failed: {type(e).__name__}: {e}")
        finally:
            _making.discard(want)
    threading.Thread(target=run, daemon=True).start()


def language_lines(lang: str) -> list[tuple[str, str]]:
    """(cache key, text) of an extra language's fixed lines, other than the greeting."""
    lines = [(f"farewell:{lang}", farewell(lang))]
    lines += [(f"handoff_{kind}:{lang}", by_lang[lang]) for kind, by_lang in handoff.LINES.items()]
    return lines + fillers.keys((lang,))


_prepared: set[str] = set()
_prepare_lock = threading.Lock()


def prepare_greeting(lang: str) -> None:
    """An extra language's greeting, made when the first call in it starts (~1 s), then kept. Its other lines are
    registered too, so a call can make any of them on demand before prepare_language reaches it."""
    with _prepare_lock:
        for key, text in language_lines(lang):
            _line_text.setdefault(key, (text, lang))
        if f"greeting:{lang}" not in _line_text:
            _cache_line(f"greeting:{lang}", greeting_line(lang), lang)


def prepare_language(lang: str) -> None:
    """Everything else for an extra language, in the background while the greeting plays: its speech recogniser
    (Whisper-turbo, loaded on first use) and its fixed lines. Once per server start."""
    with _prepare_lock:
        if lang in _prepared:
            return
        _prepared.add(lang)
    t0 = time.perf_counter()
    try:
        stt.warm_language(lang)
        for key, text in language_lines(lang):
            if key not in _cache:
                _cache_line(key, text, lang)          # lazy mode: registered only, made when first used
        log(f"[languages] {lang} ready in {time.perf_counter() - t0:.1f} s")
    except Exception as e:  # a missing line is made on demand or skipped, never fatal
        _prepared.discard(lang)
        log(f"[languages] preparing {lang} failed: {type(e).__name__}: {e}")


def warm_search() -> None:
    """Touch the search models and index again. After a few idle minutes macOS pages the ~2 GB embedding model out
    of memory, and the next search's vector step took ~2.5 s instead of ~0.1 s (median of real calls, 2026-12-12:
    searches more than 2 minutes after the previous one). A call's first question almost always comes after such a
    gap, so every call start runs this in the background while the greeting plays."""
    for q, lang in (("can I carry a power bank in checked baggage", "english"), ("meri flight late hai, kya milega", "hinglish")):
        retrieve(q, None, {}, language=lang)


def _warm() -> None:
    t0 = time.perf_counter()
    warm_retrieval()
    # Real searches, not just the embedder: the first LanceDB vector/keyword search loads the index (~2 s),
    # which would otherwise land on the first caller's first question.
    for q, lang in (("can I carry a power bank in checked baggage", "english"), ("meri flight late hai, kya milega", "hinglish")):
        retrieve(q, None, {}, language=lang)
        retrieve(q, None, {"route_type": "domestic"}, language=lang)
    tts.warmup()
    stt.warmup()
    for key, line in fillers.keys():  # topic-matched "one moment" lines (agent/fillers.py)
        _cache_line(key, line)
    for lang in ("english", "hinglish"):
        _cache_line(f"farewell:{lang}", farewell(lang))
        for kind, lines in handoff.LINES.items():
            _cache_line(f"handoff_{kind}:{lang}", lines[lang])
    _cache_line("greeting", GREETING)
    _ready.set()  # last: calls can start
    if _lazy():  # the main greeting in the ElevenLabs voice before the first call, in the background (once ever)
        threading.Thread(target=make_line, args=("greeting",), daemon=True).start()
    print(f"[server ready in {time.perf_counter() - t0:.1f} s · {CONFIG.provider}:{CONFIG.model} · "
          f"summaries -> {notify.channel() or 'nowhere (not configured)'} · voice -> {elevenlabs.describe()}]")


_warm_error: str | None = None
_ready = threading.Event()


def _warm_in_background() -> None:
    """Load the models after the web server is already listening, so the page opens at once (on a first Docker
    start the models are still downloading). Calls are turned away with a "still loading" message until then."""
    global _warm_error
    try:
        _warm()
    except Exception as e:
        _warm_error = f"{type(e).__name__}: {e}"
        import traceback
        traceback.print_exc()
        print(f"[warm-up FAILED: {_warm_error}]", flush=True)


def _unavailable() -> str | None:
    """Why calls can't start yet, or None when they can."""
    if not CONFIG.api_key():
        key = CONFIG.provider_info["key_env"]
        return (f"Gemini key not set: add {key} to the .env file and restart the server." if CONFIG.provider == "gemini"
                else f"API key not set: add {key} to the .env file and restart the server (PROVIDER={CONFIG.provider}).")
    if _warm_error:
        return "The voice and search models failed to load, so calls can't start. Check the server log."
    if not _ready.is_set():
        return ("AirGenie is still loading its speech and search models. The first start downloads about 5 GB, "
                "so this can take several minutes. Try again shortly.")
    return None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not CONFIG.api_key():
        print(f"[warning] {CONFIG.provider_info['key_env']} is not set (PROVIDER={CONFIG.provider}): the page will "
              f"load, but calls will say the key is missing. Copy .env.example to .env and add it.", flush=True)
    threading.Thread(target=_warm_in_background, name="warm-up", daemon=True).start()
    print(f"[operations console: {handoff.console_link(base=handoff.public_url() or 'http://127.0.0.1:' + os.getenv('PORT', '8080'))}]",
          flush=True)
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/api/health")
def health():
    return JSONResponse({"ok": True, "provider": CONFIG.provider, "model": CONFIG.model,
                         "summaries": notify.channel(), "handoff": handoff.enabled(), "console": True,
                         "languages": list(languages.EXTRA), "voice": elevenlabs.describe(),
                         "elevenlabs": elevenlabs.stats(),
                         "ready": _ready.is_set(), "key_set": bool(CONFIG.api_key()),
                         "problem": _unavailable()})


@app.get("/api/agents/samples")
def agent_samples():
    """The hand-written example agents for the "Build your own agent" chips (no LLM call)."""
    return JSONResponse({"samples": [{"id": k, "label": p["label"], "description": p["description"],
                                      "profile": custom_mod.public(p)}
                                     for k, p in custom_mod.SAMPLES.items()]})


@app.get("/api/agents/{agent_id}/preview")
async def agent_preview(agent_id: str, voice: str = "female", language: str = "english"):
    """The agent's greeting as one WAV, in the chosen voice and language (the card's "Hear it"). Uses the same
    cache as the call, so a call started after a preview opens with no synthesis wait."""
    profile = custom_mod.STORE.get(agent_id)
    if profile is None or voice not in custom_mod.VOICES or language not in custom_mod.LANGUAGES:
        return JSONResponse({"error": "Unknown agent, voice or language."}, 404)
    if not _ready.is_set():
        return JSONResponse({"error": "The voices are still loading. Try again in a minute."}, 503)
    voice = custom_mod.voice_for(language, voice)
    try:
        text = await asyncio.to_thread(custom_mod.greeting, profile, voice, language)
    except Exception as e:  # a generated agent's greeting in a new language needs one LLM call
        log(f"[custom] {language} greeting failed: {type(e).__name__}: {e}")
        return JSONResponse({"error": "Couldn't prepare the greeting in that language just now."}, 503)
    clips = await asyncio.to_thread(custom_speak, text, voice, 1.0, language)
    pause = np.zeros(int(CONFIG.tts_rate * 0.15), dtype=np.float32)
    parts = []
    for _, wav in clips:
        audio, _rate = sf.read(io.BytesIO(wav), dtype="float32")
        parts += [audio, pause]
    return Response(wav_bytes(np.concatenate(parts) if parts else pause), media_type="audio/wav",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/agents/{agent_id}/greeting")
def agent_greeting(agent_id: str, language: str):
    """Both voices' greetings in an extra language, for the card. A generated agent's first request for a language
    makes one small LLM call (custom.ensure_language); samples and repeats cost none."""
    profile = custom_mod.STORE.get(agent_id)
    if profile is None or language not in custom_mod.LANGUAGES:
        return JSONResponse({"error": "Unknown agent or language."}, 404)
    try:
        return JSONResponse({"language": language,
                             "greetings": {v: custom_mod.greeting(profile, v, language) for v in custom_mod.VOICES}})
    except Exception as e:
        log(f"[custom] {language} greeting failed: {type(e).__name__}: {e}")
        return JSONResponse({"error": "Couldn't prepare the greeting in that language just now. Try again."}, 503)


@app.post("/api/agents")
def create_agent(body: dict, request: Request):
    """Generate a custom demo agent from a description (one LLM call). Sync: FastAPI runs it in a worker thread."""
    description = " ".join(str(body.get("description") or "").split())
    if len(description) < 15:
        return JSONResponse({"error": "Describe the business and what the agent should do in a sentence or two."}, 400)
    if len(description) > 800:
        return JSONResponse({"error": "Please keep the description under 800 characters."}, 400)
    if hidden := custom_mod.hidden_match(description):  # a hand-written agent not shown as a chip: no LLM call
        log(f"[custom] routed to hidden agent {hidden}")
        return JSONResponse({"id": hidden, "profile": custom_mod.public(custom_mod.HIDDEN_SAMPLES[hidden])})
    if not CONFIG.api_key():
        return JSONResponse({"error": "The language model isn't configured on this server."}, 503)
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "?")
    if not custom_mod.LIMIT.allow(ip):
        return JSONResponse({"error": "That's a lot of new agents. Try one of the examples, or come back in a while."}, 429)
    try:
        out = custom_mod.generate(description)
    except Exception as e:
        log(f"[custom] generation failed: {type(e).__name__}: {e}")
        return JSONResponse({"error": "The model is busy right now. Please try again in a minute, or pick an example."}, 503)
    log(f"[custom] {'refused' if out.get('refused') else 'created ' + out['id'] + ': ' + out['profile']['business']}")
    if not out.get("refused"):
        out = {**out, "profile": custom_mod.public(out["profile"])}
    return JSONResponse(out)


class Call:
    """One browser call: session memory, agent, and the socket it talks to."""

    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.session = CallSession(mode="web")
        self.agent = make_agent()
        self.loop = asyncio.get_running_loop()
        self.ended = False
        self.handoff_offered = False
        # {"requested_at", "status", "department", "answered_at", "duration_s"} once the caller asks for a person
        self.handoff: dict = {}
        self.callback_offered = False
        self.department, self.route_why = departments.DEFAULT, "no clear topic yet"
        self.last_reply: tuple[str, list[tuple[str, bytes]]] | None = None  # (text, clips) for "say that again"
        self.fillers = fillers.Picker()  # cycles the filler lines so the caller doesn't hear the same one twice
        self.shown_pnrs: set[str] = set()  # bookings already shown on the caller's page
        self.escalation_sent = False
        self.custom: dict | None = None  # a custom demo agent's profile (agent/custom.py); None for AirGenie
        self.voice = "female"
        self.custom_fillers = 0

    @property
    def transfer(self) -> "console_mod.Transfer | None":
        return _hub.transfers.get(self.session.call_id)

    async def send(self, kind: str, **payload) -> None:
        await self.ws.send_text(json.dumps({"type": kind, **payload}, ensure_ascii=False))

    async def play(self, clips: list[tuple[str, bytes]], filler: bool = False) -> None:
        for sentence, audio in clips:
            await self.send("audio", text=sentence, filler=filler)
            await self.ws.send_bytes(audio)

    def warm_llm(self) -> None:
        """Warm this call's LLM connection and prompt cache (OpenAICompatAgent.warm) without delaying the greeting.
        Also opens the ElevenLabs connection, so the first reply doesn't pay its TLS handshake."""
        threading.Thread(target=elevenlabs.warm, daemon=True).start()
        warm = getattr(self.agent, "warm", None)
        if warm is None:
            return

        def run():
            r = warm()
            log(f"[{self.session.call_id}] LLM warm-up {r['model']}: {r['ms']} ms{' ' + r['error'] if r['error'] else ''}")
        threading.Thread(target=run, daemon=True).start()

    @property
    def speed(self) -> float:
        return caller_mode.ELDERLY_SPEED if self.session.elderly else 1.0

    async def start_custom(self, data: dict) -> bool:
        """Open a custom demo agent's call: its prompt, voice and greeting. False if the agent id is unknown."""
        profile = custom_mod.STORE.get(data.get("agent"))
        if profile is None:
            await self.send("unavailable", message="This demo agent has expired. Create it again below and start a new call.")
            return False
        self.custom = profile
        language = data.get("language") if data.get("language") in custom_mod.LANGUAGES else "english"
        self.voice = custom_mod.voice_for(language, data.get("voice"))  # a one-voice language fixes it
        if languages.get(language):  # an extra language: fixed for the call, like AirGenie's picker
            self.session.set_language(language)
        try:
            text = await asyncio.to_thread(custom_mod.greeting, profile, self.voice, language)
        except Exception as e:  # a generated agent's first call in a new language: its greeting needs the LLM
            log(f"[{self.session.call_id}] custom {language} greeting failed: {type(e).__name__}: {e}")
            await self.send("unavailable", message="Couldn't prepare this agent in that language just now. Try again "
                                                   "in a moment, or pick another language.")
            return False
        self.agent = custom_mod.make_agent(profile, self.voice, "hindi" if language == "hindi" else "hinglish",
                                           language if languages.get(language) else None)
        self.session.mode = "custom"
        log(f"[{self.session.call_id}] custom agent: {profile['business']} ({self.voice} voice, {language})")
        await self.send("ready", call_id=self.session.call_id, summaries=None,
                        agent={"name": custom_mod.name(profile, self.voice), "business": profile["business"]})
        self.warm_llm()
        await self.send("delta", text=text)
        await self.send("status", state="speaking")
        await self.play(await asyncio.to_thread(custom_speak, text, self.voice, self.speed, self.session.language))
        await self.send("turn_done", timings=None, tools=[], model=None)
        await self.send("status", state="idle")
        threading.Thread(target=prepare_custom_lines, args=(self.voice, self.speed, self.session.language),
                         daemon=True).start()
        return True

    def custom_filler(self, lang: str) -> list[tuple[str, bytes]] | None:
        lines = custom_mod.FILLERS[custom_mod.line_key(lang)]
        line = lines[self.custom_fillers % len(lines)]
        self.custom_fillers += 1
        clips = custom_cached(line, self.voice, self.speed, self.session.language)
        if clips is None and _lazy():  # not made yet: make it in the background for the next pause
            threading.Thread(target=custom_speak, args=(line, self.voice, self.speed, self.session.language),
                             daemon=True).start()
        return clips

    def synth(self, sentence: str) -> bytes:
        if self.custom:
            return wav_bytes(tts.synthesize(sentence, voice=custom_mod.tts_voice(_extra(self.session.language), self.voice),
                                            speed=self.speed, voices=custom_mod.VOICES[self.voice], airline=False,
                                            language=_extra(self.session.language)))
        return wav_bytes(tts.synthesize(sentence, speed=self.speed, language=self.session.language))

    def clips(self, key: str) -> list[tuple[str, bytes]]:
        """A fixed line, at elderly-mode speed when that is on, made now if it isn't cached yet (an extra
        language's line before its background preparation, or any line in lazy ElevenLabs mode). Blocking: call it
        through `line()` from the event loop."""
        if key in _line_text:
            return make_line(key, self.session.elderly)
        return (self.session.elderly and _cache.get(f"{key}:slow")) or _cache[key]

    def ready_clips(self, key: str) -> list[tuple[str, bytes]] | None:
        """A fixed line only if it's already made; otherwise None, and it's made in the background for next time."""
        want = f"{key}:slow" if self.session.elderly else key
        if want in _cache:
            return _cache[want]
        make_line_later(key, self.session.elderly)
        return None

    async def line(self, key: str) -> list[tuple[str, bytes]]:
        return await asyncio.to_thread(self.clips, key)

    async def set_elderly(self, on: bool, auto: bool = False) -> None:
        if self.session.elderly == on:
            return
        self.session.elderly = on
        log(f"[{self.session.call_id}] elderly mode {'on' if on else 'off'}{' (asked by the caller)' if auto else ''}")
        await self.send("elderly", on=on, auto=auto)
        await self.track()

    async def track(self, last_caller: str = "") -> None:
        """Re-route the call and show it on the console (AirGenie calls only)."""
        if self.custom:
            return
        self.department, self.route_why = departments.route_session(self.session)
        await _hub.update_call(self.session, self.department, self.route_why, last_caller)

    async def utterance(self, data: bytes) -> None:
        audio = np.frombuffer(data[: len(data) - len(data) % 2], dtype="<i2").astype(np.float32) / 32768.0
        heard_s = len(audio) / CONFIG.mic_rate
        # Keep the end of an over-long turn: in a noisy room it starts on room sound and the question comes last.
        audio = audio[-MAX_AUDIO_S * CONFIG.mic_rate:]
        t_input = time.perf_counter()
        await self.send("status", state="transcribing")
        speech = {"s": None}

        def transcribe():
            with LOCK:
                speech["s"] = speech_seconds(audio, CONFIG.mic_rate)
                if speech["s"] < MIN_SPEECH_S:
                    return ""
            return stt.transcribe(audio, language=self.session.language)

        text = await asyncio.to_thread(transcribe)
        stt_ms = round((time.perf_counter() - t_input) * 1000)
        # Every caller turn is logged, including dropped ones, so audio problems at a venue can be traced.
        outcome = (f"{len(text)} chars" if text else
                   "dropped: no speech found" if speech["s"] is not None and speech["s"] < MIN_SPEECH_S else
                   "dropped: transcribed as nothing")
        log(f"[{self.session.call_id}] audio in: {heard_s:.1f} s"
            + (f" (kept the last {MAX_AUDIO_S} s)" if heard_s > MAX_AUDIO_S else "")
            + f", speech {speech['s'] or 0:.1f} s, {outcome}, {stt_ms} ms")
        if not text:
            await self.send("nospeech")
            await self.send("status", state="idle")
            return
        await self.turn(text, t_input, stt_ms)

    async def repeat_last(self, text: str | None = None) -> bool:
        """Play the last reply again, word for word, without asking the LLM. False when there is nothing to repeat."""
        if not self.last_reply:
            return False
        if text is not None:
            await self.send("transcript", text=text, language=self.session.decide_language(text))
        reply, clips = self.last_reply
        await self.send("delta", text=reply)
        await self.send("status", state="speaking")
        await self.play(clips)
        await self.send("turn_done", timings=None, tools=[], model="repeat (no LLM call)")
        await self.send("status", state="idle")
        log(f"[{self.session.call_id}] repeated the last reply")
        return True

    async def turn(self, text: str, t_input: float, stt_ms: int | None = None) -> None:
        lang = self.session.decide_language(text)  # fixed for the call once decided
        if caller_mode.asks_to_repeat(text) and await self.repeat_last(text):
            return
        await self.send("transcript", text=text, language=lang)
        if is_goodbye(text):
            if self.custom:
                line = custom_mod.FAREWELL[custom_mod.line_key(lang)]
                await self.send("delta", text=line)
                await self.play(await asyncio.to_thread(custom_speak, line, self.voice, self.speed, self.session.language))
            else:
                await self.send("delta", text=farewell(lang))
                await self.play(await self.line(f"farewell:{lang}"))
            await self.finish("goodbye")
            return
        if len(self.session.turns) >= MAX_TURNS:
            await self.send("error", message="This demo call has reached its turn limit. Hang up to get the summary.")
            return
        await self.send("status", state="thinking")
        # Console first, so the department sees what the caller just said at once instead of after the whole
        # spoken reply (track() runs again at the end with the routing and mood this turn produced).
        await self.track(text)
        was_elderly = self.session.elderly

        out: asyncio.Queue = asyncio.Queue()
        put = lambda *item: self.loop.call_soon_threadsafe(out.put_nowait, item)
        sentences: queue.Queue = queue.Queue()
        first_text = threading.Event()

        def llm_worker():
            try:
                splitter = SentenceSplitter()
                for piece in (custom_mod.run_turn if self.custom else run_turn)(self.session, self.agent, text):
                    first_text.set()
                    put("delta", piece)
                    for s in splitter.feed(piece):
                        sentences.put(s)
                for s in splitter.flush():
                    sentences.put(s)
                put("record", complete_turn(self.session, self.agent, {"stt": stt_ms, "transport": "web"}))
            except Exception as e:  # keep the call alive; the caller hears the error line instead
                put("llm_error", f"{type(e).__name__}: {e}")
            finally:
                first_text.set()
                sentences.put(None)

        def tts_worker():
            try:
                wait = max(FILLER_MIN_WAIT_S, FILLER_AFTER_S - (time.perf_counter() - t_input))
                if not first_text.wait(wait):
                    put("filler", lang)
                while (s := sentences.get()) is not None:
                    # self.synth reads the speed per sentence: "please speak slowly" turns elderly mode on before
                    # the reply is spoken
                    put("audio", s, self.synth(s))
            except Exception as e:
                put("tts_error", f"speech synthesis failed: {type(e).__name__}: {e}")
            finally:
                put("tts_done")

        threading.Thread(target=llm_worker, daemon=True).start()
        threading.Thread(target=tts_worker, daemon=True).start()

        record, first_audio_ms, llm_done, tts_done, spoken = None, None, False, False, []
        while not (llm_done and tts_done):
            kind, *rest = await out.get()
            if kind == "delta":
                await self.send("delta", text=rest[0])
            elif kind in ("audio", "filler"):
                filler_clips = None
                if kind == "filler":
                    if self.custom:
                        filler_clips = self.custom_filler(rest[0])
                    else:  # an extra language's filler that isn't made yet is skipped rather than waited for
                        key = self.fillers.next(text, rest[0])
                        filler_clips = self.ready_clips(key)
                    if not filler_clips:
                        continue  # a custom voice's fillers aren't made yet: stay quiet rather than wait
                if first_audio_ms is None:
                    first_audio_ms = round((time.perf_counter() - t_input) * 1000)
                    await self.send("status", state="speaking")
                if kind == "filler":
                    await self.play(filler_clips, filler=True)
                else:
                    spoken.append((rest[0], rest[1]))
                    await self.play([(rest[0], rest[1])])
            elif kind == "record":
                record, llm_done = rest[0], True
            elif kind in ("llm_error", "tts_error"):
                llm_done = llm_done or kind == "llm_error"
                await self.send("error", message="Something went wrong on our side. Please try again.")
                print(f"[turn {kind}] {rest[0]}")
            elif kind == "tts_done":
                tts_done = True

        if record and spoken:
            self.last_reply = (record.get("assistant_text", ""), spoken)
        lat = (record or {}).get("latency_ms", {})
        timings = {"stt_ms": stt_ms, "retrieval_ms": lat.get("retrieval"), "retrieval_detail": lat.get("retrieval_detail"),
                   "first_text_ms": lat.get("llm_first_text"),
                   "first_audio_ms": first_audio_ms, "total_ms": round((time.perf_counter() - t_input) * 1000)}
        tools = [c["name"] for c in (record or {}).get("tool_calls", [])]
        log(f"[{self.session.call_id}] turn {len(self.session.turns)} {lang}: {timings} tools={tools} "
            f"model={(record or {}).get('model')} stop={(record or {}).get('stop_reason')}")
        await self.send("turn_done", timings={**timings},
            tools=[c["name"] for c in (record or {}).get("tool_calls", [])], model=(record or {}).get("model"))
        if self.session.elderly and not was_elderly:
            await self.send("elderly", on=True, auto=True)
        if not self.custom:  # booking cards, console, escalation and handover are AirGenie's
            await self.show_bookings(record)
            await self.track(text)
            await self.maybe_escalate()
            await self.maybe_offer_handoff(text, (record or {}).get("assistant_text", ""))
        await self.send("status", state="idle")

    async def show_bookings(self, record: dict | None) -> None:
        """PNR capture: the first time a booking is found in this call (looked up ahead of the turn or by the model),
        show it on the caller's page."""
        for call in (record or {}).get("tool_calls", []):
            out = call.get("output") or {}
            if call.get("name") != "get_booking" or not out.get("found"):
                continue
            card = booking_card(out)
            if card["pnr"] in self.shown_pnrs:
                continue
            self.shown_pnrs.add(card["pnr"])
            await self.send("booking", **card)

    async def maybe_escalate(self) -> None:
        """Sentiment escalation (agent/sentiment.py): once the caller sounds angry, or upset twice, offer a person
        and flag the call on the console (track() already sent the flag). Once per call."""
        if not self.session.escalated or self.escalation_sent:
            return
        self.escalation_sent = True
        log(f"[{self.session.call_id}] escalated: caller sounds upset ({self.session.upset_turns} upset turns)")
        if not self.handoff_offered and handoff.enabled():
            self.handoff_offered = True
            await self.send("handoff_offer", available=True, department=self.department,
                            department_label=departments.label(self.department), reason="upset")

    async def maybe_offer_handoff(self, caller_text: str, reply: str) -> None:
        """Show "Talk to a person" once AirGenie calls connect_to_person, or (fallback) the caller's words or the
        reply match ASK_RE / OFFER_RE. connect_to_person(connect_now=true), the caller asking by voice in any
        language, also rings the support team straight away, as if they had tapped the button."""
        request, self.session.person_request = self.session.person_request, None
        if not handoff.enabled():
            return
        if not self.handoff_offered and (request or handoff.ASK_RE.search(caller_text) or handoff.OFFER_RE.search(reply)):
            self.handoff_offered = True
            await self.send("handoff_offer", available=True, department=self.department,
                            department_label=departments.label(self.department), voice=request == "connect")
        if request == "connect" and self.transfer is None:
            log(f"[{self.session.call_id}] caller asked for a person by voice: ringing the team")
            await self.request_handoff()

    async def _try_send(self, kind: str, **payload) -> None:
        try:
            await self.send(kind, **payload)
        except Exception:
            pass  # the caller's page may already be gone

    async def _say(self, kind: str) -> None:
        try:
            await self.play(await self.line(f"handoff_{kind}:{self.session.language}"))
        except Exception:
            pass

    # ---------- talk to a person: route, ring the department's tab, relay, or offer a callback ----------

    async def request_handoff(self) -> None:
        if not (self.handoff_offered and handoff.enabled()) or self.transfer is not None or self.ended:
            return
        dept, why = departments.route_session(self.session)
        t = console_mod.Transfer(self, dept, why)
        _hub.transfers[self.session.call_id] = t
        self.handoff = {"requested_at": time.time(), "status": "ringing", "department": dept}
        log(f"[{self.session.call_id}] handoff -> {dept} ({why}); agents on duty: {_hub.on_duty()[dept]}")
        # Nobody could possibly pick up: no agent on duty for it and no Telegram ping. Don't make the caller hold.
        if not _hub.can_answer(dept) and not notify.telegram.enabled(dept):
            _hub.transfers.pop(self.session.call_id, None)
            self.handoff["status"] = "nobody on duty"
            await self.send("handoff_result", status="nobody on duty", duration_s=0)
            await self.offer_callback(dept)
            return
        t.ticket_id = tickets.create(dept, "handover", "Caller waiting for a person", status="open",
                                     call_id=self.session.call_id, pnr=self.session.caller_details.get("pnr"),
                                     language=self.session.language, elderly=self.session.elderly,
                                     detail=f"Routed here: {why}.")["id"]
        # The hold message first (the caller hears something at once), then "ringing": the page starts its
        # ringback only after the queued hold message has finished playing.
        await self._say("hold")
        await self.send("handoff_ringing", wait_s=handoff.RING_TIMEOUT_S, department=dept,
                        department_label=departments.label(dept))
        await _hub.push_transfer(t)
        asyncio.create_task(self._notify_department(t, dept))
        if self.session.turns:
            asyncio.create_task(self._brief_with_summary(t))
        asyncio.create_task(self._ring_timeout(t))

    async def _notify_department(self, t: "console_mod.Transfer", dept: str) -> None:
        """Telegram ping for the department (optional): a briefing with a link to its console tab."""
        if not notify.telegram.enabled(dept):
            return
        link = handoff.console_link(dept) if handoff.public_url() else ""
        msg_id = await asyncio.to_thread(notify.telegram.send_html,
                                         handoff.briefing(self.session, link, t.summary,
                                                          summary_pending=bool(self.session.turns) and not t.summary,
                                                          department=dept), dept)
        log(f"[{self.session.call_id}] telegram ping to {dept}: {'sent' if msg_id else 'FAILED'}")
        if msg_id:
            t.telegram[dept] = msg_id

    async def _brief_with_summary(self, t: "console_mod.Transfer") -> None:
        t0 = time.perf_counter()
        try:
            summary = await asyncio.to_thread(summary_mod.summarise_so_far, self.session)
        except Exception as e:
            log(f"[{self.session.call_id}] handoff summary failed: {type(e).__name__}: {e}")
            summary = None
        log(f"[{self.session.call_id}] handoff summary {'added' if summary else 'unavailable'} "
            f"({round((time.perf_counter() - t0) * 1000)} ms)")
        t.summary = summary
        if self.transfer is t:
            await _hub.push_transfer(t)
        if summary and t.ticket_id:
            tickets.update(t.ticket_id, summary=handoff.summary_data(summary))
        for dept, msg_id in list(t.telegram.items()):
            # On failure, still replace the "on its way" line (the message then shows the last exchanges instead).
            link = handoff.console_link(dept) if handoff.public_url() else ""
            await asyncio.to_thread(notify.telegram.edit_html, msg_id,
                                    handoff.briefing(self.session, link, summary, department=dept), dept)

    async def _ring_timeout(self, t: "console_mod.Transfer") -> None:
        await asyncio.sleep(handoff.RING_TIMEOUT_S)
        if self.transfer is t and t.status == "ringing":
            await self.end_handoff("no answer")

    async def handoff_answered(self, agent: "console_mod.Agent") -> None:
        t = self.transfer
        t.status, t.agent, t.answered_at = "live", agent, time.time()
        agent.transfer = t
        self.handoff.update(status="live", answered_at=t.answered_at, agent=agent.name, department=t.department)
        log(f"[{self.session.call_id}] handoff answered by {agent.name} ({t.department})")
        await agent.send("live", call_id=self.session.call_id, max_s=handoff.max_seconds())
        await self._try_send("handoff_live", max_s=handoff.max_seconds(), agent=agent.name,
                             department_label=departments.label(t.department))
        await _hub.push_transfer(t)
        if t.ticket_id:
            tickets.update(t.ticket_id, title=f"Talking to {agent.name}", note=f"Answered by {agent.name}")
        asyncio.create_task(self._time_limit(t))

    async def _time_limit(self, t: "console_mod.Transfer") -> None:
        await asyncio.sleep(handoff.max_seconds())
        if self.transfer is t and t.status == "live":
            await self.end_handoff("time limit")

    async def end_handoff(self, reason: str) -> None:
        """End a ringing or live transfer, tell both sides, and hand the caller back to AirGenie (offering a
        callback when nobody picked up)."""
        t = _hub.transfers.pop(self.session.call_id, None)
        if t is None:
            return
        was_live = t.status == "live"
        h = self.handoff
        if was_live:
            h.update(status="completed", duration_s=round(time.time() - t.answered_at), ended_by=reason)
        else:
            h["status"] = reason
        log(f"[{self.session.call_id}] handoff ended: {reason} ({h.get('duration_s', 0)} s live)")
        if t.agent is not None:
            t.agent.transfer = None
            await t.agent.send("ended", call_id=self.session.call_id, reason=reason)
        await _hub.broadcast({"type": "transfer_gone", "call_id": self.session.call_id, "reason": reason})
        if t.ticket_id:
            if was_live:
                tickets.update(t.ticket_id, status="done", title=f"Spoke with {h.get('agent', 'an agent')} "
                               f"for {h['duration_s']} s", note=f"Ended: {reason}")
            else:
                tickets.update(t.ticket_id, status="closed", title="Caller stopped waiting" if reason.startswith("caller")
                               else "Nobody answered in time", note=f"Ended: {reason}")
        if self.ended:
            return
        await self._try_send("handoff_result", status=h["status"], duration_s=h.get("duration_s", 0))
        if reason == "caller chose a callback":
            return  # book_callback speaks next
        if was_live or reason.startswith("caller"):
            await self._say("back")
            await self._try_send("status", state="idle")
        else:  # nobody picked up: offer a callback instead of more hold
            await self.offer_callback(t.department)

    # ---------- callback instead of hold ----------

    def known_phone(self) -> str | None:
        pnr = self.session.caller_details.get("pnr")
        return records.changes(pnr).get("contact", {}).get("phone") if pnr else None

    async def offer_callback(self, dept: str) -> None:
        self.callback_offered = True
        self.handoff["department"] = dept
        await self._try_send("callback_offer", department=dept, department_label=departments.label(dept),
                             phone=self.known_phone())
        await self._say("callback_offer")
        await self._try_send("status", state="idle")

    async def book_callback(self, phone: str, when: str) -> None:
        number = records.normalize_phone(str(phone or ""))
        if not number:
            await self.send("callback_invalid", message="That doesn't look like a mobile number. Please check it.")
            return
        if self.transfer is not None:  # "call me back instead" while it was still ringing
            await self.end_handoff("caller chose a callback")
        dept = self.handoff.get("department") or departments.route_session(self.session)[0]
        when = str(when or "as soon as possible")[:40]
        brief = None
        if self.session.turns:
            try:
                brief = await asyncio.to_thread(summary_mod.summarise_so_far, self.session)
            except Exception as e:
                log(f"[{self.session.call_id}] callback summary failed: {type(e).__name__}: {e}")
        ticket = tickets.create(dept, "callback", f"Call back {number} ({when})", status="open",
                                call_id=self.session.call_id, pnr=self.session.caller_details.get("pnr"),
                                phone=number, when=when, language=self.session.language, elderly=self.session.elderly,
                                summary=handoff.summary_data(brief),
                                detail="Nobody was free, so the caller booked a callback instead of holding.")
        self.handoff.update(status="callback booked", callback=number, callback_ticket=ticket["id"])
        self.callback_offered = False
        log(f"[{self.session.call_id}] callback booked for {dept} ({when})")
        await self.send("callback_booked", phone=number, when=when, department_label=departments.label(dept))
        if notify.telegram.enabled(dept):
            from html import escape as h

            link = handoff.console_link(dept) if handoff.public_url() else ""
            text = (f"🔁 <b>{h(departments.label(dept))}: callback booked</b>\nCall back <b>{h(number)}</b>, {h(when)}."
                    + (f"\n\n{h(brief['narrative_summary'])}" if brief else "")
                    + (f'\n\n<a href="{h(link)}">Open the {h(departments.label(dept))} tab</a>' if link else ""))
            asyncio.create_task(asyncio.to_thread(notify.telegram.send_html, text, dept))
        await self._say("callback_booked")
        await self.send("status", state="idle")

    # ---------- hang-up ----------

    async def finish(self, reason: str) -> None:
        if self.ended:
            return
        self.ended = True
        await _hub.end_call(self.session.call_id)
        if not self.session.turns:
            await self.send("summary", summary=None, notify=None)
            await self.send("status", state="ended")  # or the page stays on "Writing the call summary"
            return
        await self.send("status", state="summarising")
        if self.custom:
            await self.finish_custom(reason)
            return
        summary = await asyncio.to_thread(end_call, self.session, reason)
        _add_handoff(summary, self)
        _summary_ticket(summary, self)
        sent = await asyncio.to_thread(notify.send_summary, summary) if summary else None
        log(f"[{self.session.call_id}] ended ({reason}): summary={'yes' if summary else 'no'} "
            f"sent={(sent or {}).get('sent')} {(sent or {}).get('error') or ''}")
        await self.send("summary", summary=summary, notify=sent)
        await self.send("status", state="ended")


    async def finish_custom(self, reason: str) -> None:
        """A custom demo agent's after-call report, shown on the page only (no console, Telegram or tickets)."""
        try:
            report = await asyncio.to_thread(custom_mod.report, self.session, self.custom)
        except Exception as e:
            log(f"[{self.session.call_id}] custom report failed: {type(e).__name__}: {e}")
            report = None
        log(f"[{self.session.call_id}] custom call ended ({reason}): report={'yes' if report else 'no'}")
        await self.send("summary", summary=report and {**report, "fields": [f["name"] for f in self.custom["report_fields"]]},
                        notify=None, custom=True, business=self.custom["business"])
        await self.send("status", state="ended")


def _add_handoff(summary: dict | None, call: "Call") -> None:
    h = call.handoff
    if summary is None or not h:
        return
    dept = departments.label(h.get("department"))
    if h.get("status") == "completed":
        summary["handoff"] = f"yes ({dept}), spoke for {h.get('duration_s', 0)} s"
    elif h.get("status") == "callback booked":
        summary["handoff"] = f"callback booked with {dept} ({h.get('callback')})"
    else:
        summary["handoff"] = f"requested ({dept}), not answered ({h.get('status', 'cancelled')})"


def _summary_ticket(summary: dict | None, call: "Call") -> None:
    """The end-of-call summary goes to the department the call was routed to."""
    if summary is None:
        return
    dept = call.handoff.get("department") or departments.route_session(call.session)[0]
    needs_person = bool(summary.get("escalation_recommended") or summary.get("unresolved"))
    tickets.create(dept, "call_summary", (summary.get("caller_intents") or ["Call with AirGenie"])[0][:120],
                   status="open" if needs_person else "done", call_id=call.session.call_id,
                   pnr=call.session.caller_details.get("pnr"), language=call.session.language,
                   elderly=call.session.elderly, detail=summary.get("narrative_summary", ""),
                   summary=handoff.summary_data(summary), handoff=summary.get("handoff"))


def booking_card(out: dict) -> dict:
    """The few booking facts the caller's page shows when a booking is found."""
    b, segs = out.get("booking") or {}, out.get("segments") or []
    first = segs[0] if segs else {}
    return {"pnr": b.get("pnr"), "passengers": [p.get("name") for p in b.get("passengers", [])],
            "flights": [{k: s.get(k) for k in ("flight_no", "from_city", "to_city", "scheduled_departure", "status",
                                                "delay_minutes")} for s in segs],
            "status": first.get("status")}


async def _finish_in_background(call: "Call") -> None:
    """Socket closed without a hang-up: still save the summary and send it on."""
    await _hub.end_call(call.session.call_id)
    if call.ended or not call.session.turns or call.custom:  # custom demo calls: the page is gone, skip the report
        return
    call.ended = True
    summary = await asyncio.to_thread(end_call, call.session, "browser closed")
    _add_handoff(summary, call)
    _summary_ticket(summary, call)
    sent = await asyncio.to_thread(notify.send_summary, summary) if summary else None
    log(f"[{call.session.call_id}] ended (socket closed): sent={(sent or {}).get('sent')} {(sent or {}).get('error') or ''}")


@app.websocket("/ws")
async def ws_call(ws: WebSocket):
    await ws.accept()
    if problem := _unavailable():
        await ws.send_text(json.dumps({"type": "unavailable", "message": problem}))
        await ws.close()
        return
    if not _active.acquire(blocking=False):
        await ws.send_text(json.dumps({"type": "busy", "message": "All demo lines are busy. Please try again in a minute."}))
        await ws.close()
        return
    call = None
    close_reason = "client closed"
    try:
        call = Call(ws)
        ua = ws.headers.get("user-agent", "")
        browser = next((b for b in ("Edg/", "Chrome/", "Firefox/", "Safari/") if b in ua), "?").rstrip("/")
        log(f"[{call.session.call_id}] open from {ws.client.host if ws.client else '?'} ({browser}"
            f"{', mobile' if 'Mobile' in ua else ''})")
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            t = call.transfer
            if msg.get("bytes") is not None:
                if t is not None and t.status == "live":
                    try:  # live with a person: relay the caller's voice to the agent
                        await t.agent.ws.send_bytes(msg["bytes"])
                    except Exception:
                        pass
                elif not call.ended and t is None:
                    await call.utterance(msg["bytes"])
                continue
            try:
                data = json.loads(msg.get("text") or "{}")
            except ValueError:
                data = None
            if not isinstance(data, dict):  # one bad frame shouldn't drop the call
                continue
            kind = data.get("type")
            if kind == "start" and data.get("agent"):
                call.session.elderly = bool(data.get("elderly"))
                await call.start_custom(data)
            elif kind == "start":
                call.session.elderly = bool(data.get("elderly"))
                lang = data.get("language") if languages.get(data.get("language")) else None
                if lang:  # picked on the page: fixed for the whole call (agent/languages.py)
                    call.session.set_language(lang)
                    log(f"[{call.session.call_id}] language picked: {lang}")
                    await asyncio.to_thread(prepare_greeting, lang)
                    threading.Thread(target=prepare_language, args=(lang,), daemon=True).start()
                await call.send("ready", call_id=call.session.call_id, summaries=notify.channel(), language=lang)
                call.warm_llm()  # in the background, while the greeting plays
                threading.Thread(target=warm_search, daemon=True).start()  # same: search models paged out when idle
                await call.send("delta", text=greeting_line(lang))
                await call.send("status", state="speaking")
                await call.play(await call.line(f"greeting:{lang}" if lang else "greeting"))
                await call.send("turn_done", timings=None, tools=[], model=None)
                await call.send("status", state="idle")
                await call.track()
            elif kind == "text" and not call.ended and t is None:
                text = str(data.get("text", "")).strip()[:MAX_TEXT_CHARS]
                if text:
                    await call.turn(text, time.perf_counter())
            elif kind == "elderly":
                await call.set_elderly(bool(data.get("on")))
            elif kind == "repeat" and not call.ended and t is None:
                if not await call.repeat_last():
                    await call.send("status", state="idle")
            elif kind == "end":
                await call.end_handoff("caller hung up")
                await call.finish("hung up")
            elif kind == "handoff_request" and not call.ended:
                await call.request_handoff()
            elif kind == "handoff_end":
                await call.end_handoff("caller ended")
            elif kind == "callback_request" and not call.ended:
                await call.book_callback(data.get("phone"), data.get("when"))
            elif kind == "callback_decline":
                call.callback_offered = False
    except WebSocketDisconnect as e:
        close_reason = f"disconnect code={e.code}"
    except Exception as e:  # anything else would drop the line silently: log it
        close_reason = f"server error {type(e).__name__}: {e}"
        import traceback
        traceback.print_exc()
    finally:
        if call is not None:
            log(f"[{call.session.call_id}] socket closed: {close_reason}")
        _active.release()
        if call is not None:
            asyncio.create_task(_close_call(call))


async def _close_call(call: "Call") -> None:
    if call.transfer is not None:
        call.ended = True  # don't try to talk to a closed page
        await call.end_handoff("caller left")
        call.ended = False
    await _finish_in_background(call)


@app.websocket("/ws/console")
async def ws_console(ws: WebSocket):
    """An agent's operations console (web/console.html#k=<CONSOLE_KEY>): department queues, tickets, records, and
    the live audio of a transfer the agent answered. Protocol in ops/console.py."""
    await ws.accept()
    try:
        first = json.loads(await ws.receive_text())
    except (WebSocketDisconnect, ValueError):
        return
    if first.get("type") != "hello" or not handoff.key_ok(first.get("key")):
        await ws.send_text(json.dumps({"type": "invalid", "message": "This console link is missing its key or the key "
                                                                     "is wrong. Use the link from the server log or Telegram."}))
        await ws.close()
        return
    agent = console_mod.Agent(ws, first.get("name"))
    if isinstance(first.get("departments"), list):
        agent.on_duty = {d for d in first["departments"] if d in departments.DEPARTMENTS}
    if isinstance(first.get("languages"), list):
        agent.languages = {lang for lang in first["languages"] if languages.get(lang)}
    _hub.agents.add(agent)
    log(f"[console] {agent.name} connected, on duty for {sorted(agent.on_duty)}, speaks {sorted(agent.languages)}")
    await agent.send("snapshot", **_hub.snapshot())
    await _hub.push_agents()
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            t = agent.transfer
            if msg.get("bytes") is not None:
                if t is not None and t.status == "live":
                    try:  # relay the agent's voice to the caller
                        await t.call.ws.send_bytes(msg["bytes"])
                    except Exception:
                        pass
                continue
            try:
                data = json.loads(msg.get("text") or "{}")
            except ValueError:
                data = None
            if not isinstance(data, dict):
                continue
            kind = data.get("type")
            if kind == "duty" and isinstance(data.get("departments"), list):
                agent.on_duty = {d for d in data["departments"] if d in departments.DEPARTMENTS}
                await _hub.push_agents()
            elif kind == "languages" and isinstance(data.get("languages"), list):
                agent.languages = {lang for lang in data["languages"] if languages.get(lang)}
                await _hub.push_agents()
            elif kind == "answer":
                target = _hub.transfers.get(str(data.get("call_id")))
                if agent.transfer is not None:
                    await agent.send("notice", message="Finish your current call first.")
                elif target is None or target.status != "ringing":
                    await agent.send("notice", message="That caller is no longer waiting.")
                else:
                    await target.call.handoff_answered(agent)
            elif kind == "end" and t is not None:
                await t.call.end_handoff("agent ended")
            elif kind == "move":
                target, dept = _hub.transfers.get(str(data.get("call_id"))), data.get("department")
                if target is not None and dept in departments.DEPARTMENTS and dept != target.department:
                    old, target.department = target.department, dept
                    target.why = f"moved from {departments.label(old)} by {agent.name}"
                    target.call.handoff["department"] = dept
                    if target.ticket_id:
                        tickets.update(target.ticket_id, department=dept, note=target.why)
                    await _hub.push_transfer(target)
                    if target.status == "ringing":
                        asyncio.create_task(target.call._notify_department(target, dept))
            elif kind == "ticket":
                if data.get("status") in ("open", "done", "closed") or data.get("note"):
                    fields = {"status": data["status"]} if data.get("status") in ("open", "done", "closed") else {}
                    note = str(data.get("note") or "").strip()[:300] or (f"Marked {data.get('status')} by {agent.name}"
                                                                         if fields else None)
                    tickets.update(str(data.get("id")), note=note, **fields)
            elif kind == "reset_records":
                await asyncio.to_thread(records.clear)
                log(f"[console] {agent.name} reset the demo records")
    except WebSocketDisconnect:
        pass
    finally:
        _hub.agents.discard(agent)
        agent.close()
        if agent.transfer is not None and agent.transfer.status == "live":
            await agent.transfer.call.end_handoff("agent disconnected")
        log(f"[console] {agent.name} disconnected")
        await _hub.push_agents()


@app.middleware("http")
async def cache_vendor_files(request, call_next):
    """The VAD model and WebAssembly runtime (~17 MB, web/vendor/) change only with a library update, so browsers
    keep them for a week: the page prefetches them, and a later Start call finds them in the cache."""
    response = await call_next(request)
    if request.url.path.startswith("/vendor/"):
        response.headers["Cache-Control"] = "public, max-age=604800"
    return response


app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")


if __name__ == "__main__":
    import uvicorn

    # PORT must match where a tunnel forwards (ngrok http 8080 -> PORT=8080). For in-person demos without a tunnel,
    # HOST=0.0.0.0 lets other devices on the same Wi-Fi/hotspot connect, and SSL_CERTFILE + SSL_KEYFILE serve HTTPS,
    # which browsers require for the microphone anywhere but localhost (make a cert with scripts/make_local_cert.sh).
    cert, key = os.getenv("SSL_CERTFILE") or None, os.getenv("SSL_KEYFILE") or None
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8080")),
                ssl_certfile=cert, ssl_keyfile=key if cert else None, ws_ping_interval=20, ws_ping_timeout=30)
