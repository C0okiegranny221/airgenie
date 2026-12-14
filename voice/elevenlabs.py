"""ElevenLabs text-to-speech, with a disk cache and the local voices (Kokoro / MMS) as the fallback.

On when ELEVENLABS_API_KEY is set (TTS=local turns it off). voice/tts.synthesize tries this first; None means "use
the local voice" (no key, ElevenLabs down, slow, out of credits, or a request it refused), so a call never goes
silent. Every clip it makes is saved under calls/tts_cache/, named by a hash of model, voice, text, speed and language:
fixed lines (greetings, fillers, farewells, handover lines, custom agents' greetings) are paid for once, ever, and
survive restarts; a repeated reply is free too.

Voices: one female and one male voice from the account (ELEVENLABS_VOICE_FEMALE / _MALE, defaults are ElevenLabs'
built-in "Sarah" and "George"), picked to match the gender of the local voice the call would have used, because the
prompts' first-person forms follow that gender (female AirGenie; male in the MMS languages; a custom agent's choice).
Flash v2.5 covers English, Hindi (and Urdu, sent as Hindi), Spanish, French, Italian and Portuguese; v3 Conversational
the five Indian languages Flash lacks. Any voice speaks any of them; `language_code` steers pronunciation.

    .venv/bin/python -m voice.elevenlabs --voices          # list the account's voices (ids for the env vars)
    .venv/bin/python -m voice.elevenlabs --say "Hola" spanish female
"""
import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

import numpy as np

from config import CONFIG, ROOT

log = logging.getLogger(__name__)

API = "https://api.elevenlabs.io/v1"
FORMAT = "pcm_24000"  # 16-bit mono at CONFIG.tts_rate: no decoding, no resampling (44.1 kHz PCM needs the Pro plan)
# Models, cheapest real-time tier only ($0.04 per 1,000 characters, half of v4 / v3 / Multilingual v2): Flash v2.5
# (~75 ms) for the languages it has, v3 Conversational for the Indian languages Flash lacks (kn, gu, ml, mr, pa).
# ELEVENLABS_MODEL forces one model for everything. A model the account refuses is skipped for the run.
FLASH = "eleven_flash_v2_5"
CONVERSATIONAL = "eleven_v3_conversational"
FLASH_LANGUAGES = set("en ja zh de hi fr ko pt it es id nl tr fil pl sv bg ro ar cs el fi hr ms sk da ta uk ru "
                      "hu no vi".split())
FORCED = os.getenv("ELEVENLABS_MODEL", "").strip()
_refused: set[str] = set()
VOICES = {"female": os.getenv("ELEVENLABS_VOICE_FEMALE", "EXAVITQu4vr4xnSDxMaL"),   # Sarah
          "male": os.getenv("ELEVENLABS_VOICE_MALE", "JBFqnCBsd6RMkjVDRZzb")}       # George
TIMEOUT_S = float(os.getenv("ELEVENLABS_TIMEOUT_S", "6"))   # past this a sentence is spoken locally instead
# Requested speaking speed. Flash read some sentences ~10% faster than Kokoro (21.8 vs ~20 chars/s, 2026-12-13);
# a touch slower sounds calmer on a phone call. Part of the cache key: changing it re-voices lines once.
BASE_SPEED = float(os.getenv("ELEVENLABS_SPEED", "0.95"))
# Silence around each sentence's clip. ElevenLabs clips start ~30 ms into speech and sometimes end ~20 ms after it,
# so a reply's sentences ran together and sounded rushed; Kokoro leaves ~0.8 s between sentences.
LEAD_S, TRAIL_S = 0.12, 0.38
# Steadier delivery from one sentence (one request) to the next: each sentence is its own request, and at the voice's
# default stability (0.5) neighbouring sentences came back with audibly different delivery (2026-12-13). v3 takes
# only 0.0 / 0.5 / 1.0 for stability. A fixed seed makes the same text come back the same way.
VOICE_SETTINGS = {FLASH: {"stability": 0.65, "similarity_boost": 0.8, "style": 0.0},
                  CONVERSATIONAL: {"stability": 0.5, "similarity_boost": 0.8}}
SEED = 7
PAUSE_S = 30.0          # after a timeout or server error, local voices only for this long (no stacked waits)
CACHE_DIR = Path(os.getenv("TTS_CACHE_DIR", str(ROOT / "calls" / "tts_cache")))

_lock = threading.Lock()
_state = {"paused_until": 0.0, "off": None, "chars": 0, "requests": 0, "cache_hits": 0, "fallbacks": 0,
          "logged_chars": 0}
_client = None


def api_key() -> str:
    return os.getenv("ELEVENLABS_API_KEY", "").strip()


def enabled() -> bool:
    return bool(api_key()) and os.getenv("TTS", "").lower() != "local" and _state["off"] is None


def describe() -> str:
    """For the startup line and /api/health."""
    if not api_key() or os.getenv("TTS", "").lower() == "local":
        return "local (Kokoro/MMS)"
    if _state["off"]:
        return f"local (ElevenLabs off: {_state['off']})"
    return f"elevenlabs:{FORCED or FLASH + ' + ' + CONVERSATIONAL} (local fallback)"


def stats() -> dict:
    return {k: _state[k] for k in ("chars", "requests", "cache_hits", "fallbacks", "off")} | \
           {"models": FORCED or f"{FLASH} + {CONVERSATIONAL}", "refused": sorted(_refused)}


def models_for(code: str | None) -> list[str]:
    """Models to try for a language code, best first, minus any the account refused."""
    chain = [FORCED] if FORCED else ([FLASH, CONVERSATIONAL] if code is None or code in FLASH_LANGUAGES
                                     else [CONVERSATIONAL])
    return [m for m in chain if m not in _refused]


def gender(voice: str | None, voices: tuple[str, str] | None, language: str | None) -> str:
    """The gender of the local voice this text would get. Kokoro names say it in the second letter (af_heart,
    hm_omega, em_alex); MMS voices are male; AirGenie's default voices are female."""
    from agent import languages

    name = voice or (voices[0] if voices else "")
    if len(name) > 1 and name[1] in "fm" and name[2:3] == "_":
        return "female" if name[1] == "f" else "male"
    lang = languages.get(language)
    return "male" if lang and lang.tts == "mms" else "female"


CODE_RE = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z]*\d)(?=\d*[A-Za-z])[A-Za-z0-9]{5,}(?![A-Za-z0-9])")
DEVANAGARI_LETTER = re.compile(r"[\u0900-\u0963\u0971-\u097F]")   # the block minus the dandas and digits
URDU_SCRIPT_RE = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]+")


def _spelled(m: re.Match) -> str:
    """'M4D8RT' -> 'M 4 D, 8 R T': one symbol at a time, a pause after every three, so a PNR can be written down."""
    s = m.group(0).upper()
    return ", ".join(" ".join(s[i:i + 3]) for i in range(0, len(s), 3))


def prepare(text: str, language: str | None, female: bool, airline: bool = True) -> tuple[str, str | None]:
    """(text to send, language_code). ElevenLabs reads numbers, units and mixed scripts itself; this only removes
    markdown and URLs, spells booking codes, and keeps the Hindi feminine first-person safety net."""
    from agent import languages
    from voice.tts import feminine_first_person

    lang = languages.get(language)
    # Script decides only in English/Hindi calls. An extra language is that language whatever the script: Marathi
    # is Devanagari and Punjabi ends sentences with the danda (U+0964), and both were once sent as Hindi.
    hindi = bool(DEVANAGARI_LETTER.search(text)) if not lang else lang.tts == "hindi"
    if lang and lang.tts == "hindi":            # Urdu is written in Devanagari here: read it as Hindustani
        text = URDU_SCRIPT_RE.sub(" ", text)
    site = ("इंडिगो की वेबसाइट" if hindi else "the IndiGo website") if airline and not lang else \
           ("वेबसाइट" if hindi else "the website") if not lang else ""
    text = re.sub(r"https?://\S+", site, text)
    text = re.sub(r"[*#_`>|]", " ", text)
    text = CODE_RE.sub(_spelled, text)
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    if hindi and female and not lang:
        text = feminine_first_person(text)
    if lang:
        code = "hi" if hindi else lang.code
    elif airline:
        # One language code for the whole AirGenie call, whatever each sentence's script: the greeting is two Hindi
        # sentences and one English one, and sending the English one with no code switched accent and delivery
        # mid-greeting (2026-12-13). English callers' replies are English; everything else is read as Hindi.
        code = "en" if language == "english" else "hi"
    else:                                       # custom agents: one language per call, so the script decides
        code = "hi" if hindi else None
    return re.sub(r"\s+", " ", text).strip(), code


def _cache_path(model: str, voice_id: str, text: str, speed: float, code: str | None) -> Path:
    key = hashlib.sha256(json.dumps([model, voice_id, text, round(speed, 2), code, FORMAT,
                                     VOICE_SETTINGS.get(model), SEED], ensure_ascii=False).encode()).hexdigest()
    return CACHE_DIR / key[:2] / f"{key}.pcm"


def stretch(x: np.ndarray, rate: float, rate_hz: int = CONFIG.tts_rate) -> np.ndarray:
    """Play speech at `rate` times its speed without changing its pitch (WSOLA: overlap-add of ~40 ms windows, each
    nudged by up to ~10 ms to the best-matching spot so the waveform stays continuous). Elderly mode uses it on the
    normal-speed clip, so a slow line costs no second ElevenLabs request and shares the normal line's cache."""
    if abs(rate - 1.0) < 1e-3 or len(x) < 4096:
        return x
    win = int(rate_hz * 0.04) // 2 * 2
    hop_out, tol = win // 2, int(rate_hz * 0.01)
    hop_in = hop_out * rate
    w = np.hanning(win).astype(np.float32)
    x = np.concatenate([x, np.zeros(win, dtype=np.float32)])        # so the last window reaches the real end
    n = int((len(x) - win) / hop_in) + 1
    y = np.zeros(n * hop_out + win, dtype=np.float32)
    norm = np.zeros_like(y)
    start = 0
    for k in range(n):
        centre = min(int(k * hop_in), len(x) - win)
        if k and start + hop_out + win <= len(x):
            natural = x[start + hop_out: start + hop_out + win]        # what would follow the last window
            lo, hi = max(0, centre - tol), min(len(x) - win, centre + tol)
            corr = np.correlate(x[lo: hi + win], natural, "valid")
            start = lo + int(np.argmax(corr))
        else:
            start = centre
        y[k * hop_out: k * hop_out + win] += x[start: start + win] * w
        norm[k * hop_out: k * hop_out + win] += w
    y = y / np.maximum(norm, 1e-3)
    return y[: int(round((len(x) - win) / rate))]


def _pcm(data: bytes) -> np.ndarray:
    return _pad(np.frombuffer(data[: len(data) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0)


def _pad(a: np.ndarray, rate: int = CONFIG.tts_rate) -> np.ndarray:
    """The same silence before and after every sentence (LEAD_S / TRAIL_S), whatever the clip came with."""
    loud = np.flatnonzero(np.abs(a) > 0.01)
    if not len(loud):
        return a
    margin = int(0.03 * rate)                       # keep soft onsets and tails just under the threshold
    start, end = max(0, loud[0] - margin), min(len(a), loud[-1] + 1 + margin)
    lead = max(0, int(LEAD_S * rate) - (loud[0] - start))       # kept margin counts towards the pause
    trail = max(0, int(TRAIL_S * rate) - (end - loud[-1] - 1))
    return np.concatenate([np.zeros(lead, np.float32), a[start:end],
                           np.zeros(trail, np.float32)]).astype(np.float32)


def available() -> bool:
    """On and not pausing after a network failure."""
    return enabled() and time.monotonic() >= _state["paused_until"]


def _http():
    global _client
    if _client is None:
        import httpx

        _client = httpx.Client(base_url=API, timeout=httpx.Timeout(TIMEOUT_S, connect=2.0),
                               headers={"xi-api-key": api_key()})
    return _client


def warm() -> None:
    """Open the connection (TCP + TLS) before the first reply needs it: on a slow network the TLS handshake alone
    took 7 s (2026-12-13, venue Wi-Fi). Free: no text, no credits. Run in the background at call start."""
    if not enabled() or time.monotonic() < _state["paused_until"]:
        return
    try:
        _http().get("/models", timeout=8.0)
    except Exception as e:
        log.info("elevenlabs warm-up: %s", type(e).__name__)


def is_cached(text: str, voice: str | None = None, speed: float = 1.0, voices: tuple[str, str] | None = None,
              airline: bool = True, language: str | None = None) -> bool:
    """True if this text's clip is already on disk (so speaking it needs no network)."""
    if not enabled():
        return False
    sex = gender(voice, voices, language)
    sent, code = prepare(text, language, sex == "female", airline)
    if not re.search(r"\w", sent):
        return True
    return any(_cache_path(m, VOICES[sex], sent, BASE_SPEED, code).exists() for m in models_for(code))


def _turn_off(reason: str) -> None:
    if _state["off"] is None:
        _state["off"] = reason
        print(f"[elevenlabs off for this run: {reason}; using the local voices]", flush=True)


def _count(chars: int) -> None:
    with _lock:
        _state["chars"] += chars
        _state["requests"] += 1
        if _state["chars"] - _state["logged_chars"] >= 2000:
            _state["logged_chars"] = _state["chars"]
            print(f"[elevenlabs: {_state['chars']} characters billed this run, {_state['requests']} requests, "
                  f"{_state['cache_hits']} from the disk cache]", flush=True)


def synthesize(text: str, voice: str | None = None, speed: float = 1.0, voices: tuple[str, str] | None = None,
               airline: bool = True, language: str | None = None) -> np.ndarray | None:
    """Float32 mono audio at CONFIG.tts_rate, or None to use the local voice. Same arguments as tts.synthesize.
    A slower speed (elderly mode) is the normal clip slowed down here: ElevenLabs' own speed setting would bill
    every line again."""
    if not enabled():
        return None
    if abs(speed - 1.0) > 1e-3:
        audio = synthesize(text, voice, 1.0, voices, airline, language)
        return None if audio is None else stretch(audio, speed)
    sex = gender(voice, voices, language)
    sent, code = prepare(text, language, sex == "female", airline)
    if not re.search(r"\w", sent):
        return np.zeros(0, dtype=np.float32)
    voice_id = VOICES[sex]
    speed = BASE_SPEED
    for model in models_for(code):
        path = _cache_path(model, voice_id, sent, speed, code)
        if path.exists():
            with _lock:
                _state["cache_hits"] += 1
            return _pcm(path.read_bytes())
        if time.monotonic() < _state["paused_until"]:
            break
        body = {"text": sent, "model_id": model, "voice_settings": {**VOICE_SETTINGS.get(model, {}), "speed": speed},
                "seed": SEED}
        if model == FLASH:                      # off by default on Flash: prices, dates and times read badly
            body["apply_text_normalization"] = "on"
        if code:
            body["language_code"] = code
        t0 = time.perf_counter()
        try:
            r = _http().post(f"/text-to-speech/{voice_id}", params={"output_format": FORMAT}, json=body)
        except Exception as e:                  # timeout, no network: local voices for a while
            _state["paused_until"] = time.monotonic() + PAUSE_S
            log.warning("elevenlabs: %s after %.1f s; local voices for %d s", type(e).__name__,
                        time.perf_counter() - t0, PAUSE_S)
            print(f"[elevenlabs: {type(e).__name__} after {time.perf_counter() - t0:.1f} s; "
                  f"local voices for {PAUSE_S:.0f} s]", flush=True)
            break
        if r.status_code == 200 and r.content:
            _count(len(sent))
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(r.content)
            tmp.replace(path)
            return _pcm(r.content)                      # cached raw; padded on every read
        detail = r.text[:300]
        if r.status_code in (401, 403) or "quota" in detail.lower():
            _turn_off(f"HTTP {r.status_code}: {detail[:160]}")
            break
        if r.status_code in (400, 404, 422) and "model" in detail.lower():
            print(f"[elevenlabs: model {model} refused ({detail[:120]}); not used again this run]", flush=True)
            _refused.add(model)
            continue
        if r.status_code in (400, 422) and "normalization" in detail.lower() and model == FLASH:
            print(f"[elevenlabs: Flash refused number normalisation ({detail[:120]}); using {CONVERSATIONAL}]", flush=True)
            _refused.add(model)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            _state["paused_until"] = time.monotonic() + (5.0 if r.status_code == 429 else PAUSE_S)
        log.warning("elevenlabs: HTTP %s %s", r.status_code, detail)
        print(f"[elevenlabs: HTTP {r.status_code} {detail[:160]}]", flush=True)
        break
    with _lock:
        _state["fallbacks"] += 1
    return None


def _main() -> None:
    import argparse

    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    p = argparse.ArgumentParser()
    p.add_argument("--voices", action="store_true", help="list the account's voices")
    p.add_argument("--say", nargs=3, metavar=("TEXT", "LANGUAGE", "GENDER"), help="speak one line to calls/tts_test.wav")
    a = p.parse_args()
    if not api_key():
        raise SystemExit("ELEVENLABS_API_KEY is not set in .env")
    if a.voices:
        r = _http().get("/voices")
        r.raise_for_status()
        for v in r.json().get("voices", []):
            labels = v.get("labels") or {}
            print(f"{v['voice_id']}  {v['name']:<28} {labels.get('gender', ''):<8} {labels.get('accent', '')} "
                  f"({v.get('category', '')})")
    if a.say:
        import soundfile as sf

        text, language, sex = a.say
        voice = {"female": "af_x", "male": "am_x"}[sex]
        t0 = time.perf_counter()
        audio = synthesize(text, voice=voice, language=None if language in ("english", "hindi") else language)
        if audio is None:
            raise SystemExit(f"ElevenLabs gave no audio ({_state['off'] or 'see the message above'})")
        out = ROOT / "calls" / "tts_test.wav"
        sf.write(out, audio, CONFIG.tts_rate)
        print(f"{len(audio) / CONFIG.tts_rate:.1f} s of audio in {time.perf_counter() - t0:.1f} s -> {out}")


if __name__ == "__main__":
    _main()
