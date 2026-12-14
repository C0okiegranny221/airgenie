"""Text-to-speech: ElevenLabs when ELEVENLABS_API_KEY is set (voice/elevenlabs.py, disk-cached), else - and whenever
ElevenLabs gives no audio - local Kokoro-82M (24 kHz).

Each piece of text is routed by script: Devanagari (Hindi / Hinglish replies) goes to Kokoro's Hindi
pipeline and voice, anything else to the English one. A call in an extra language (agent/languages.py) is routed
by that language instead: Kokoro's Spanish, French, Italian or Portuguese pipeline and voice, Meta's MMS voice for
Kannada, Gujarati, Malayalam, Marathi and Punjabi (16 kHz, resampled to 24 kHz), or the Kokoro Hindi voice for Urdu
(written in Devanagari). All Kokoro pipelines share one copy of the model.
"""
import logging
import re
import threading
import time
from functools import lru_cache

import numpy as np

from config import CONFIG
from gpu import LOCK
from voice.hindi_words import DIGITS, LETTERS, SPELLING_FIXES, WORDS

log = logging.getLogger(__name__)

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
URDU_SCRIPT_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]+")

ENGLISH_REPLACEMENTS = [
    (r"(?:₹|\bRs\.?|\bINR)\s?([\d,]+(?:\.\d+)?)", r"\1 rupees"),
    (r"\b(\d+(?:\.\d+)?)\s?kgs?\b", r"\1 kilograms"),
    (r"\b(\d+(?:\.\d+)?)\s?km\b", r"\1 kilometres"),
    (r"\b(\d+(?:\.\d+)?)\s?(?:hrs?|hours?)\b", r"\1 hours"),
    (r"\b(\d+(?:\.\d+)?)\s?mins?\b", r"\1 minutes"),
    (r"\b(\d+(?:\.\d+)?)\s?ml\b", r"\1 millilitres"),
    (r"\b(\d+(?:\.\d+)?)\s?cm\b", r"\1 centimetres"),
    (r"(\d)\s?%", r"\1 percent"),
    (r"\b6E\b", "six E"),
    (r"\bDGCA\b", "D G C A"),
    (r"\bPNR\b", "P N R"),
    (r"\bCAR\b", "C A R"),
    (r"&", " and "),
]
HINDI_REPLACEMENTS = [
    (r"(?:₹|\bRs\.?|\bINR)\s?([\d,]+(?:\.\d+)?)", r"\1 रुपये"),
    (r"\b(\d+(?:\.\d+)?)\s?kgs?\b", r"\1 किलो"),
    (r"\b(\d+(?:\.\d+)?)\s?km\b", r"\1 किलोमीटर"),
    (r"\b(\d+(?:\.\d+)?)\s?(?:hrs?|hours?)\b", r"\1 घंटे"),
    (r"\b(\d+(?:\.\d+)?)\s?mins?\b", r"\1 मिनट"),
    (r"\b(\d+(?:\.\d+)?)\s?ml\b", r"\1 मिलीलीटर"),
    (r"(\d)\s?%", r"\1 प्रतिशत"),
    (r"&", " और "),
    (r"https?://\S+", "इंडिगो की वेबसाइट"),
]
COMMON = [(r"[*#_`>|]", " "), (r"https?://\S+", "the IndiGo website")]

# Latin-only edges: \b doesn't work next to Devanagari vowel signs, which Python doesn't count as word characters.
FLIGHT_RE = re.compile(r"(?<![A-Za-z0-9])6E(?:[\s-]?(\d{1,4}))?(?![A-Za-z0-9])", re.I)
CODE_RE = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z]*\d)(?=\d*[A-Za-z])[A-Za-z0-9]+(?![A-Za-z0-9])")  # letters + digits
LATIN_WORD_RE = re.compile(r"(?<![A-Za-z])[A-Za-z]+(?:'[A-Za-z]+)?(?![A-Za-z])")
DEVANAGARI_LETTER = r"[\u0900-\u0963\u0971-\u097F]"  # the block minus danda (।) and Devanagari digits
SPELLING_RE = re.compile(
    rf"(?<!{DEVANAGARI_LETTER})("
    + "|".join(sorted(map(re.escape, SPELLING_FIXES), key=len, reverse=True))
    + rf")(?!{DEVANAGARI_LETTER})"
)


def spell(chars: str) -> str:
    """'M4D8RT' -> 'एम फ़ोर डी, एट आर टी': each letter and digit by name, a pause after every three of a long code
    so the caller can write it down."""
    names = [LETTERS.get(c.upper()) or DIGITS[c] for c in chars]
    if len(names) <= 4:
        return " ".join(names)
    return ", ".join(" ".join(names[i : i + 3]) for i in range(0, len(names), 3))


def _flight(m: re.Match) -> str:
    return "सिक्स ई" + (", " + " ".join(DIGITS[d] for d in m.group(1)) if m.group(1) else "")


def _code(m: re.Match) -> str:
    code = m.group(0)
    if len(code) >= 5:  # PNR or other reference: spell every character
        return spell(code)
    # seat, gate or terminal ("12A", "T2"): name the letters, let the voice read the number
    return " ".join(LETTERS[p.upper()] if p.isalpha() else p for p in re.findall(r"\d+|[A-Za-z]", code))


def _plural(word: str) -> str:
    if word.endswith("्"):
        return word + "स"
    return word + ("्स" if not re.search(r"[\u093E-\u094C]$", word) else "ज़")  # बैग -> बैग्स, विंडो -> विंडोज़


def _latin_word(m: re.Match) -> str:
    word = m.group(0)
    low = word.lower()
    if low in WORDS:
        return WORDS[low]
    if word.isupper() or len(word) == 1:  # acronym (PNR, DGCA, OTP) or a lone letter
        return spell(word)
    if low.endswith("s") and low[:-1] in WORDS:
        return _plural(WORDS[low[:-1]])
    log.info("hindi tts: no Devanagari spelling for %r (add it to voice/hindi_words.WORDS)", word)
    return word


# AirGenie speaks as a woman (prompt rule). Safety net for when the model slips into masculine first person:
# "-ता/-आ हूँ" and the "-ऊँगा" future only ever describe the speaker, so making them feminine can't touch the caller.
FIRST_PERSON_FEMININE = [
    (re.compile(r"(?<=[\u0900-\u097F])ता(\s+)(हूँ|हूं)"), r"ती\1\2"),         # करता हूँ -> करती हूँ
    (re.compile(r"(रह|सक|चुक)ा(\s+)(हूँ|हूं)"), r"\1ी\2\3"),                 # रहा / सका / चुका हूँ
    (re.compile(r"गया(\s+)(हूँ|हूं)"), r"गई\1\2"),                            # गया हूँ -> गई हूँ
    (re.compile(r"(ूँ|ूं|ऊँ|ऊं)गा(?![\u0900-\u0963\u0971-\u097F])"), r"\1गी"),            # बताऊँगा, करूँगा -> -गी
]


def feminine_first_person(text: str) -> str:
    for pattern, repl in FIRST_PERSON_FEMININE:
        text = pattern.sub(repl, text)
    return text


def normalize_hindi(text: str, feminine: bool = True) -> str:
    """Hindi-voice fixes: flight numbers and PNRs spelled out, English words in Latin script turned into Devanagari,
    and Devanagari loanword spellings the voice mispronounces corrected. feminine=False for a male voice (custom
    demo agents), which must not have its first person turned feminine."""
    if feminine:
        text = feminine_first_person(text)
    for pattern, repl in HINDI_REPLACEMENTS:  # first, so "7kg" and URLs aren't spelled as codes
        text = re.sub(pattern, repl, text)
    text = FLIGHT_RE.sub(_flight, text)
    text = CODE_RE.sub(_code, text)
    text = LATIN_WORD_RE.sub(_latin_word, text)
    return SPELLING_RE.sub(lambda m: SPELLING_FIXES[m.group(1)], text)


def is_hindi(text: str) -> bool:
    return bool(DEVANAGARI.search(text))


def normalize(text: str, feminine: bool = True, airline: bool = True) -> str:
    """Make text speakable: currency, units and acronyms spelled out; markdown stripped. airline=False (custom demo
    agents) doesn't say a URL is "the IndiGo website"."""
    if not airline:
        text = re.sub(r"https?://\S+", "वेबसाइट" if is_hindi(text) else "the website", text)
    if is_hindi(text):
        text = normalize_hindi(text, feminine)
    else:
        for pattern, repl in ENGLISH_REPLACEMENTS:
            text = re.sub(pattern, repl, text)
    for pattern, repl in COMMON:
        text = re.sub(pattern, repl, text)
    text = re.sub(r"(?<=\d),(?=\d)", "", text)  # 10,000 / 1,00,000 -> plain digits (read as a number)
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=1)
def _english():
    from kokoro import KPipeline

    return KPipeline(lang_code=CONFIG.tts_lang, repo_id="hexgrad/Kokoro-82M")


@lru_cache(maxsize=1)
def _hindi():
    from kokoro import KPipeline

    return KPipeline(lang_code="h", repo_id="hexgrad/Kokoro-82M", model=_english().model)


@lru_cache(maxsize=None)
def _extra(lang_code: str):
    from kokoro import KPipeline

    return KPipeline(lang_code=lang_code, repo_id="hexgrad/Kokoro-82M", model=_english().model)


def normalize_extra(text: str, language: str) -> str:
    """Speakable text for an extra language: its units and acronyms, markdown and URLs removed."""
    from agent import languages

    for pattern, repl in languages.get(language).replacements:
        text = re.sub(pattern, repl, text)
    text = re.sub(r"[*#_`>|]", " ", re.sub(r"https?://\S+", "", text))
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # 10,000 -> 10000
    return re.sub(r"\s+", " ", text).strip()


_mms_lock = threading.Lock()  # MMS runs on the CPU; one model object per language, its settings set per call


@lru_cache(maxsize=None)
def _mms(model_id: str):
    from transformers import AutoTokenizer, VitsModel

    return AutoTokenizer.from_pretrained(model_id), VitsModel.from_pretrained(model_id).eval()


@lru_cache(maxsize=None)
def _spell_tables(code: str) -> tuple[dict, list]:
    from rag.pnr_speech import _data

    return _data()["letters"].get(code, {}), _data()["digits"].get(code, [])


def normalize_mms(text: str, language: str) -> str:
    """Speakable text for an MMS voice, which silently drops anything outside its own alphabet: units become words,
    and any digits or letter+digit codes the reply still has are spelled one symbol at a time in the language
    (the prompt asks for numbers as words; this only catches slips). Other Latin words are left (MMS skips them)."""
    from agent import languages

    lang = languages.get(language)
    for pattern, repl in lang.replacements:
        text = re.sub(pattern, repl, text)
    letters, digits = _spell_tables(lang.code)
    spell = lambda s: " ".join(letters.get(ch.upper(), "") if ch.isalpha() else digits[int(ch)] for ch in s if ch.isalnum())
    text = re.sub(r"(?<=\d)[,.](?=\d)", "", text)
    text = CODE_RE.sub(lambda m: f" {spell(m.group(0))} ", text)
    text = re.sub(r"\d", lambda m: f" {digits[int(m.group(0))]} ", text)
    text = re.sub(r"[*#_`>|]", " ", re.sub(r"https?://\S+", "", text))
    return re.sub(r"\s+", " ", text).strip()


def _synthesize_mms(text: str, language: str, speed: float) -> np.ndarray:
    import torch
    from scipy.signal import resample_poly

    from agent import languages

    lang = languages.get(language)
    tok, model = _mms(lang.mms)
    ids = tok(normalize_mms(text, language), return_tensors="pt")
    if ids["input_ids"].shape[1] == 0:  # nothing left the voice can say
        return np.zeros(0, dtype=np.float32)
    with _mms_lock, torch.no_grad():
        settings = lang.mms_settings
        model.speaking_rate = settings.get("rate", 1.0) * speed  # speed < 1 (elderly mode) speaks more slowly
        model.noise_scale = settings.get("noise", model.config.noise_scale)
        model.noise_scale_duration = settings.get("noise_dur", model.config.noise_scale_duration)
        wav = model(**ids).waveform[0].numpy().astype(np.float32)
    return resample_poly(wav, CONFIG.tts_rate, model.config.sampling_rate).astype(np.float32)


def _synthesize_extra(text: str, language: str, speed: float, voice: str | None = None) -> np.ndarray:
    """voice: another Kokoro voice of that language (a custom agent's male voice); MMS languages have one."""
    from agent import languages

    lang = languages.get(language)
    if lang.tts == "mms":
        return _synthesize_mms(text, language, speed)
    with LOCK:
        chunks = [r.audio for r in _extra(lang.kokoro)(normalize_extra(text, language), voice=voice or lang.voice, speed=speed)
                  if r.audio is not None]
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate([np.asarray(c, dtype=np.float32) for c in chunks])


# Every sentence leaves at the same loudness, whichever voice made it. ElevenLabs clips came at about -10 dBFS
# speech level and peaked at full scale; Kokoro's English and Hindi voices at about -24 and -16; so a call started
# very loud (the greeting) and the level jumped between sentences (2026-12-13).
TARGET_DBFS = -16.0     # -20 was too quiet on phones, whose mic mode already lowers playback
PEAK_MAX = 0.89          # -1 dBFS


def level(audio: np.ndarray) -> np.ndarray:
    """Scale to TARGET_DBFS measured over speech only (20 ms frames above -40 dBFS), never past PEAK_MAX."""
    if audio is None or not len(audio):
        return audio
    n = len(audio) // 480 * 480
    if n == 0:
        return audio
    frames = np.sqrt(np.mean(audio[:n].reshape(-1, 480) ** 2, axis=1))
    speech = frames[frames > 0.01]
    peak = float(np.abs(audio).max())
    if not len(speech) or peak <= 0:
        return audio
    gain = 10 ** (TARGET_DBFS / 20) / float(np.sqrt(np.mean(speech ** 2)))
    gain = min(gain, PEAK_MAX / peak)
    return (audio * gain).astype(np.float32)


def synthesize(text: str, voice: str | None = None, speed: float = 1.0, voices: tuple[str, str] | None = None,
               airline: bool = True, language: str | None = None, local: bool = False) -> np.ndarray:
    """Float32 mono audio at CONFIG.tts_rate for one piece of text, levelled (see `level`). Arguments: `_synthesize`."""
    return level(_synthesize(text, voice, speed, voices, airline, language, local))


def _synthesize(text: str, voice: str | None = None, speed: float = 1.0, voices: tuple[str, str] | None = None,
                airline: bool = True, language: str | None = None, local: bool = False) -> np.ndarray:
    """Float32 mono audio at CONFIG.tts_rate for one piece of text. speed < 1 speaks more slowly (elderly mode).
    voices: an (English, Hindi) voice pair, picked by the text's script (custom demo agents); a male pair ("hm_")
    also turns off the feminine first-person fix. language: the call's language; an extra one (agent/languages.py)
    picks that language's voice, whatever the script (or `voice`, when it names another voice of that language).
    ElevenLabs is tried first when configured; local=True skips it (warm-up, which must load the fallback voices)."""
    from agent import languages
    from voice import elevenlabs

    if not local and elevenlabs.enabled():
        audio = elevenlabs.synthesize(text, voice=voice, speed=speed, voices=voices, airline=airline, language=language)
        if audio is not None:
            return audio
    extra = languages.get(language)
    if extra and extra.tts != "hindi":
        return _synthesize_extra(text, language, speed, voice)
    if extra:  # Urdu: Devanagari Hindustani, read by the Hindi voice whatever the script check says
        voice = voice or CONFIG.tts_voice_hindi
        # The Hindi voice reads Urdu script as a string of letter names (2026-12-13: "اٹھارہ اکتوبر" in a reply).
        # The prompt forbids it; if the model slips, leave those words out rather than spell them.
        text = URDU_SCRIPT_RE.sub(" ", text)
        if not text.strip(" ,.।?!"):
            return np.zeros(0, dtype=np.float32)
    hindi = is_hindi(text) or (voice or "").startswith(("hf_", "hm_"))
    pipeline = _hindi() if hindi else _english()
    if voices and not voice:
        voice = voices[1] if hindi else voices[0]
    voice = voice or (CONFIG.tts_voice_hindi if hindi else CONFIG.tts_voice)
    feminine = not ((voices and voices[1].startswith("hm_")) or voice.startswith("hm_"))
    with LOCK:
        chunks = [r.audio for r in pipeline(normalize(text, feminine, airline), voice=voice, speed=speed)
                  if r.audio is not None]
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate([np.asarray(c, dtype=np.float32) for c in chunks])


def warmup() -> float:
    t0 = time.perf_counter()
    synthesize("Hello.", local=True)        # the local voices load either way: they are ElevenLabs' fallback
    synthesize("नमस्ते।", local=True)
    return time.perf_counter() - t0
