"""Local text-to-speech with Kokoro-82M (24 kHz).

Each piece of text is routed by script: Devanagari (Hindi / Hinglish replies) goes to Kokoro's Hindi
pipeline and voice, anything else to the English one. Both pipelines share one copy of the model.
"""
import logging
import re
import time
from functools import lru_cache

import numpy as np

from config import CONFIG
from gpu import LOCK
from voice.hindi_words import DIGITS, LETTERS, SPELLING_FIXES, WORDS

log = logging.getLogger(__name__)

DEVANAGARI = re.compile(r"[ऀ-ॿ]")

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


def synthesize(text: str, voice: str | None = None, speed: float = 1.0, voices: tuple[str, str] | None = None,
               airline: bool = True) -> np.ndarray:
    """Float32 mono audio at CONFIG.tts_rate for one piece of text. speed < 1 speaks more slowly (elderly mode).
    voices: an (English, Hindi) voice pair, picked by the text's script (custom demo agents); a male pair ("hm_")
    also turns off the feminine first-person fix."""
    hindi = is_hindi(text) or (voice or "").startswith(("hf_", "hm_"))
    pipeline = _hindi() if hindi else _english()
    if voices and not voice:
        voice = voices[1] if hindi else voices[0]
    voice = voice or (CONFIG.tts_voice_hindi if hindi else CONFIG.tts_voice)
    feminine = not (voices and voices[1].startswith("hm_"))
    with LOCK:
        chunks = [r.audio for r in pipeline(normalize(text, feminine, airline), voice=voice, speed=speed)
                  if r.audio is not None]
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate([np.asarray(c, dtype=np.float32) for c in chunks])


def warmup() -> float:
    t0 = time.perf_counter()
    synthesize("Hello.")
    synthesize("नमस्ते।")
    return time.perf_counter() - t0
