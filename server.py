"""Web demo: the same call pipeline as main.py, driven from a browser over one WebSocket per call.

    .venv/bin/python server.py            # http://127.0.0.1:8080 (PORT=...); ngrok http 8080 makes it public

Protocol (JSON text frames, plus binary frames for audio):
  browser -> server   {"type": "start"}                    open the call (greeting is spoken)
                      <binary> int16 LE mono 16 kHz         one whole utterance (push-to-talk release)
                      {"type": "text", "text": "..."}       typed instead of spoken
                      {"type": "end"}                       hang up -> summary (+ Telegram/WhatsApp)
  server -> browser   {"type": "status", "state": ...}      idle | transcribing | thinking | speaking | summarising
                      {"type": "transcript", "text", "language"}
                      {"type": "delta", "text"}             streamed reply text
                      {"type": "audio", "text", "filler"}   followed by one binary frame: a WAV of that sentence
                      {"type": "turn_done", "timings", "tools", "model"}
                      {"type": "summary", ...} | {"type": "nospeech"} | {"type": "error", "message"}

Local models (STT, TTS, embeddings) run one at a time behind gpu.LOCK; LLM requests run in parallel.
"""
import asyncio
import io
import json
import queue
import threading
import time
from contextlib import asynccontextmanager

import numpy as np
import soundfile as sf
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from agent import language as language_mod
from agent import summary as summary_mod
from agent.end_detection import is_goodbye
from agent.llm import make_agent
from agent.pipeline import complete_turn, end_call, run_turn
from agent.prompts import GREETING, farewell
from agent.session import CallSession
from config import CONFIG, ROOT
from gpu import LOCK
import handoff
import notify
from rag.embed import warmup as warm_retrieval
from rag.retriever import retrieve
from voice import stt, tts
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
FILLERS = {"english": "One moment, let me check that.", "hinglish": "एक सेकंड, मैं चेक करती हूँ।"}

_cache: dict[str, list[tuple[str, bytes]]] = {}
_desk = handoff.Desk()  # the one support rep: at most one transfer ringing or live at a time


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)
_active = threading.Semaphore(MAX_ACTIVE_CALLS)


def wav_bytes(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.asarray(audio, dtype=np.float32), CONFIG.tts_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _speak(text: str) -> list[tuple[str, bytes]]:
    """Text -> [(sentence, wav)], one entry per sentence so Hindi and English get the right voice."""
    splitter = SentenceSplitter()
    return [(s, wav_bytes(tts.synthesize(s))) for s in splitter.feed(text + " ") + splitter.flush()]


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
    _cache["greeting"] = _speak(GREETING)
    for lang, line in FILLERS.items():
        _cache[f"filler:{lang}"] = _speak(line)
    for lang in ("english", "hinglish"):
        _cache[f"farewell:{lang}"] = _speak(farewell(lang))
        for kind, lines in handoff.LINES.items():
            _cache[f"handoff_{kind}:{lang}"] = _speak(lines[lang])
    print(f"[server ready in {time.perf_counter() - t0:.1f} s · {CONFIG.provider}:{CONFIG.model} · "
          f"summaries -> {notify.channel() or 'nowhere (not configured)'}]")


_warm_error: str | None = None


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
    if "greeting" not in _cache:
        return ("AirGenie is still loading its speech and search models. The first start downloads about 5 GB, "
                "so this can take several minutes. Try again shortly.")
    return None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not CONFIG.api_key():
        print(f"[warning] {CONFIG.provider_info['key_env']} is not set (PROVIDER={CONFIG.provider}): the page will "
              f"load, but calls will say the key is missing. Copy .env.example to .env and add it.", flush=True)
    threading.Thread(target=_warm_in_background, name="warm-up", daemon=True).start()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/api/health")
def health():
    return JSONResponse({"ok": True, "provider": CONFIG.provider, "model": CONFIG.model,
                         "summaries": notify.channel(), "handoff": handoff.enabled(),
                         "ready": "greeting" in _cache, "key_set": bool(CONFIG.api_key()),
                         "problem": _unavailable()})


class Call:
    """One browser call: session memory, agent, and the socket it talks to."""

    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.session = CallSession(mode="web")
        self.agent = make_agent()
        self.loop = asyncio.get_running_loop()
        self.ended = False
        self.handoff_offered = False
        self.handoff: dict = {}  # {"requested_at", "status", "answered_at", "duration_s"} once the caller asks
        self.handoff_summary: dict | None = None  # summary of the call so far, for the rep

    async def send(self, kind: str, **payload) -> None:
        await self.ws.send_text(json.dumps({"type": kind, **payload}, ensure_ascii=False))

    async def play(self, clips: list[tuple[str, bytes]], filler: bool = False) -> None:
        for sentence, audio in clips:
            await self.send("audio", text=sentence, filler=filler)
            await self.ws.send_bytes(audio)

    async def utterance(self, data: bytes) -> None:
        audio = np.frombuffer(data[: len(data) - len(data) % 2], dtype="<i2").astype(np.float32) / 32768.0
        audio = audio[: MAX_AUDIO_S * CONFIG.mic_rate]
        t_input = time.perf_counter()
        await self.send("status", state="transcribing")

        def transcribe():
            with LOCK:
                if speech_seconds(audio, CONFIG.mic_rate) < MIN_SPEECH_S:
                    return ""
            return stt.transcribe(audio)

        text = await asyncio.to_thread(transcribe)
        stt_ms = round((time.perf_counter() - t_input) * 1000)
        if not text:
            await self.send("nospeech")
            await self.send("status", state="idle")
            return
        await self.turn(text, t_input, stt_ms)

    async def turn(self, text: str, t_input: float, stt_ms: int | None = None) -> None:
        lang = language_mod.detect(text)
        await self.send("transcript", text=text, language=lang)
        if is_goodbye(text):
            await self.send("delta", text=farewell(lang))
            await self.play(_cache[f"farewell:{lang}"])
            await self.finish("goodbye")
            return
        if len(self.session.turns) >= MAX_TURNS:
            await self.send("error", message="This demo call has reached its turn limit. Hang up to get the summary.")
            return
        await self.send("status", state="thinking")

        out: asyncio.Queue = asyncio.Queue()
        put = lambda *item: self.loop.call_soon_threadsafe(out.put_nowait, item)
        sentences: queue.Queue = queue.Queue()
        first_text = threading.Event()

        def llm_worker():
            try:
                splitter = SentenceSplitter()
                for piece in run_turn(self.session, self.agent, text):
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
                    put("audio", s, wav_bytes(tts.synthesize(s)))
            except Exception as e:
                put("tts_error", f"speech synthesis failed: {type(e).__name__}: {e}")
            finally:
                put("tts_done")

        threading.Thread(target=llm_worker, daemon=True).start()
        threading.Thread(target=tts_worker, daemon=True).start()

        record, first_audio_ms, llm_done, tts_done = None, None, False, False
        while not (llm_done and tts_done):
            kind, *rest = await out.get()
            if kind == "delta":
                await self.send("delta", text=rest[0])
            elif kind in ("audio", "filler"):
                if first_audio_ms is None:
                    first_audio_ms = round((time.perf_counter() - t_input) * 1000)
                    await self.send("status", state="speaking")
                if kind == "filler":
                    await self.play(_cache[f"filler:{rest[0]}"], filler=True)
                else:
                    await self.play([(rest[0], rest[1])])
            elif kind == "record":
                record, llm_done = rest[0], True
            elif kind in ("llm_error", "tts_error"):
                llm_done = llm_done or kind == "llm_error"
                await self.send("error", message="Something went wrong on our side. Please try again.")
                print(f"[turn {kind}] {rest[0]}")
            elif kind == "tts_done":
                tts_done = True

        lat = (record or {}).get("latency_ms", {})
        timings = {"stt_ms": stt_ms, "retrieval_ms": lat.get("retrieval"), "retrieval_detail": lat.get("retrieval_detail"),
                   "first_text_ms": lat.get("llm_first_text"),
                   "first_audio_ms": first_audio_ms, "total_ms": round((time.perf_counter() - t_input) * 1000)}
        tools = [c["name"] for c in (record or {}).get("tool_calls", [])]
        log(f"[{self.session.call_id}] turn {len(self.session.turns)} {lang}: {timings} tools={tools} "
            f"model={(record or {}).get('model')} stop={(record or {}).get('stop_reason')}")
        await self.send("turn_done", timings={**timings},
            tools=[c["name"] for c in (record or {}).get("tool_calls", [])], model=(record or {}).get("model"))
        await self.maybe_offer_handoff(text, (record or {}).get("assistant_text", ""))
        await self.send("status", state="idle")

    async def maybe_offer_handoff(self, caller_text: str, reply: str) -> None:
        """Show "Talk to a person" once the caller asks for one or AirGenie offers one."""
        if self.handoff_offered or not handoff.enabled():
            return
        if handoff.ASK_RE.search(caller_text) or handoff.OFFER_RE.search(reply):
            self.handoff_offered = True
            await self.send("handoff_offer", available=not _desk.busy())

    async def _try_send(self, kind: str, **payload) -> None:
        try:
            await self.send(kind, **payload)
        except Exception:
            pass  # the caller's page may already be gone

    async def _say(self, kind: str) -> None:
        try:
            await self.play(_cache[f"handoff_{kind}:{self.session.language}"])
        except Exception:
            pass

    async def request_handoff(self) -> None:
        """Ring the rep: Telegram briefing with a one-time join link, hold message for the caller."""
        if not (self.handoff_offered and handoff.enabled()) or _desk.busy():
            await self.send("handoff_result", status="busy", duration_s=0)
            await self._say("busy")
            await self.send("status", state="idle")
            return
        token = _desk.ring(self)
        self.handoff = {"requested_at": time.time(), "status": "ringing"}
        # The hold message first (the caller hears something at once), then the briefing, then "ringing": the page
        # starts its ringback only after the queued hold message has finished playing.
        await self._say("hold")
        link, has_turns = handoff.join_link(token), bool(self.session.turns)
        # The briefing goes out at once; the summary of the call so far takes a few seconds, so it is added to
        # the same Telegram message (and the rep page) when it is ready.
        sent = await asyncio.to_thread(notify.telegram.send_html,
                                       handoff.briefing(self.session, link, summary_pending=has_turns))
        log(f"[{self.session.call_id}] handoff ringing the rep (telegram {'sent' if sent else 'FAILED'})")
        if sent and has_turns:
            asyncio.create_task(self._brief_with_summary(link, sent))
        if not sent:
            _desk.free()
            self.handoff["status"] = "rep not reachable"
            await self.send("handoff_result", status="busy", duration_s=0)
            await self._say("busy")
            await self.send("status", state="idle")
            return
        await self.send("handoff_ringing", wait_s=handoff.RING_TIMEOUT_S)
        asyncio.create_task(self._ring_timeout(token))

    async def _brief_with_summary(self, link: str, message_id: int) -> None:
        t0 = time.perf_counter()
        try:
            summary = await asyncio.to_thread(summary_mod.summarise_so_far, self.session)
        except Exception as e:
            log(f"[{self.session.call_id}] handoff summary failed: {type(e).__name__}: {e}")
            summary = None
        # On failure, still replace the "on its way" line (the message then shows the last exchanges instead).
        await asyncio.to_thread(notify.telegram.edit_html, message_id, handoff.briefing(self.session, link, summary))
        log(f"[{self.session.call_id}] handoff summary {'added' if summary else 'unavailable'} "
            f"({round((time.perf_counter() - t0) * 1000)} ms)")
        if not summary:
            return
        self.handoff_summary = summary
        if _desk.call is self and _desk.rep is not None:
            try:
                await _desk.rep.send_text(json.dumps({"type": "summary", **handoff.summary_data(summary)}, ensure_ascii=False))
            except Exception:
                pass

    async def _ring_timeout(self, token: str) -> None:
        await asyncio.sleep(handoff.RING_TIMEOUT_S)
        if _desk.matches(token) and _desk.status == "ringing":
            await self.end_handoff("no answer")

    async def handoff_answered(self) -> None:
        token = _desk.token
        self.handoff.update(status="live", answered_at=time.time())
        log(f"[{self.session.call_id}] handoff answered by the rep")
        await self._try_send("handoff_live", max_s=handoff.max_seconds())
        asyncio.create_task(self._time_limit(token))

    async def _time_limit(self, token: str) -> None:
        await asyncio.sleep(handoff.max_seconds())
        if _desk.matches(token) and _desk.status == "live":
            await self.end_handoff("time limit")

    async def end_handoff(self, reason: str) -> None:
        """End a ringing or live transfer, tell both sides, and hand the caller back to AirGenie."""
        if _desk.call is not self:
            return
        rep, was_live = _desk.rep, _desk.status == "live"
        _desk.free()
        h = self.handoff
        if was_live:
            h.update(status="completed", duration_s=round(time.time() - h["answered_at"]), ended_by=reason)
        else:
            h["status"] = reason
        log(f"[{self.session.call_id}] handoff ended: {reason} ({h.get('duration_s', 0)} s live)")
        if rep is not None:
            try:
                await rep.send_text(json.dumps({"type": "ended", "reason": reason}))
            except Exception:
                pass
        if not self.ended:
            await self._try_send("handoff_result", status=h["status"], duration_s=h.get("duration_s", 0))
            # "busy" only when the team didn't pick up; a caller who stopped waiting is simply back with AirGenie.
            await self._say("back" if was_live or reason.startswith("caller") else "busy")
            await self._try_send("status", state="idle")

    async def finish(self, reason: str) -> None:
        if self.ended:
            return
        self.ended = True
        if not self.session.turns:
            await self.send("summary", summary=None, notify=None)
            return
        await self.send("status", state="summarising")
        summary = await asyncio.to_thread(end_call, self.session, reason)
        _add_handoff(summary, self)
        sent = await asyncio.to_thread(notify.send_summary, summary) if summary else None
        log(f"[{self.session.call_id}] ended ({reason}): summary={'yes' if summary else 'no'} "
            f"sent={(sent or {}).get('sent')} {(sent or {}).get('error') or ''}")
        await self.send("summary", summary=summary, notify=sent)
        await self.send("status", state="ended")


def _add_handoff(summary: dict | None, call: "Call") -> None:
    h = call.handoff
    if summary is None or not h:
        return
    if h.get("status") == "completed":
        summary["handoff"] = f"yes, spoke for {h.get('duration_s', 0)} s"
    else:
        summary["handoff"] = f"requested, not answered ({h.get('status', 'cancelled')})"


async def _finish_in_background(call: "Call") -> None:
    """Socket closed without a hang-up: still save the summary and send it on."""
    if call.ended or not call.session.turns:
        return
    call.ended = True
    summary = await asyncio.to_thread(end_call, call.session, "browser closed")
    _add_handoff(summary, call)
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
        log(f"[{call.session.call_id}] open from {ws.client.host if ws.client else '?'}")
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                if _desk.call is call and _desk.status == "live":
                    try:  # live with a person: relay the caller's voice to the rep
                        await _desk.rep.send_bytes(msg["bytes"])
                    except Exception:
                        pass
                elif not call.ended and _desk.call is not call:
                    await call.utterance(msg["bytes"])
                continue
            data = json.loads(msg.get("text") or "{}")
            if data.get("type") == "start":
                await call.send("ready", call_id=call.session.call_id, summaries=notify.channel())
                await call.send("delta", text=GREETING)
                await call.send("status", state="speaking")
                await call.play(_cache["greeting"])
                await call.send("turn_done", timings=None, tools=[], model=None)
                await call.send("status", state="idle")
            elif data.get("type") == "text" and not call.ended and _desk.call is not call:
                text = str(data.get("text", "")).strip()[:MAX_TEXT_CHARS]
                if text:
                    await call.turn(text, time.perf_counter())
            elif data.get("type") == "end":
                await call.end_handoff("caller hung up")
                await call.finish("hung up")
            elif data.get("type") == "handoff_request" and not call.ended:
                await call.request_handoff()
            elif data.get("type") == "handoff_end":
                await call.end_handoff("caller ended")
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
    if _desk.call is call:
        call.ended = True  # don't try to talk to a closed page
        await call.end_handoff("caller left")
        call.ended = False
    await _finish_in_background(call)


@app.websocket("/ws/rep")
async def ws_rep(ws: WebSocket):
    """The support rep's side of a transfer, opened from the Telegram link (rep.html#t=<token>)."""
    await ws.accept()
    try:
        first = json.loads(await ws.receive_text())
    except (WebSocketDisconnect, ValueError):
        return
    if (first.get("type") != "join" or not _desk.matches(first.get("token")) or _desk.status != "ringing"
            or _desk.rep is not None):
        await ws.send_text(json.dumps({"type": "invalid", "message": "This link has expired or was already used."}))
        await ws.close()
        return
    _desk.rep, call = ws, _desk.call
    left = max(0, round(handoff.RING_TIMEOUT_S - (time.time() - _desk.since)))
    await ws.send_text(json.dumps({"type": "briefing", "wait_left_s": left,
                                   **handoff.briefing_data(call.session, call.handoff_summary)}, ensure_ascii=False))
    log(f"[{call.session.call_id}] rep opened the join link")
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                if _desk.call is call and _desk.status == "live":
                    try:  # relay the rep's voice to the caller
                        await call.ws.send_bytes(msg["bytes"])
                    except Exception:
                        pass
                continue
            kind = json.loads(msg.get("text") or "{}").get("type")
            if kind == "answer" and _desk.call is call and _desk.status == "ringing":
                _desk.status = "live"
                await ws.send_text(json.dumps({"type": "live", "max_s": handoff.max_seconds()}))
                await call.handoff_answered()
            elif kind == "end":
                await call.end_handoff("rep ended")
                break
    except WebSocketDisconnect:
        pass
    finally:
        if _desk.rep is ws:
            if _desk.status == "live":
                await call.end_handoff("rep disconnected")
            else:
                _desk.rep = None  # still ringing: the rep may reopen the link


app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")


if __name__ == "__main__":
    import uvicorn

    import os

    # PORT must match where the tunnel forwards (ngrok http 8080 -> PORT=8080).
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT", "8080")), ws_ping_interval=20, ws_ping_timeout=30)
