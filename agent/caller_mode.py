"""Elderly mode and "say that again", detected from what the caller says (keyword rules, no LLM call).

Elderly mode makes AirGenie speak more slowly (TTS speed) and reply in shorter, simpler sentences (prompt rule
driven by <caller_mode>elderly</caller_mode> in the user turn). The caller page has a switch; saying "please speak
slowly" or "I am a senior citizen" turns it on too.

A short repeat request ("can you repeat that?", "phir se boliye") replays the last reply's audio exactly, with no
LLM call, so it is instant and word-for-word identical. Longer requests ("repeat the baggage fee for Dubai") go
to the LLM as a normal turn, which answers from the call's memory.
"""
import re

ELDERLY_SPEED = 0.8  # Kokoro speed for elderly mode (1.0 = normal)

ELDERLY_RE = re.compile(
    r"\b(speak|talk|go)\s+(more\s+)?slow(ly|er)?\b|\bslow\s+down\b|\btoo\s+fast\b|\bnot\s+so\s+fast\b"
    r"|\bsenior\s+citizen\b|\bi\s*(am|'m)\s+(an?\s+)?(old|elderly|senior)\b|\bi\s*(am|'m)\s+([7-9]\d|1[01]\d)\s+(years|yrs)\b"
    r"|\bmy\s+age\s+is\s+([7-9]\d)\b|\bhard\s+of\s+hearing\b"
    r"|\bdheere\b|\bdhire\b|\baaram\s+se\s+bol|\bbuzurg\b|\bbujurg\b"
    r"|धीरे|आराम से बोल|बुज़ुर्ग|बुजुर्ग|वरिष्ठ नागरिक",
    re.I)

REPEAT_RE = re.compile(
    r"\b(repeat|say\s+(that|it)\s+again|say\s+again|once\s+more|one\s+more\s+time|come\s+again|pardon"
    r"|didn'?t\s+(catch|hear)|did\s+not\s+(catch|hear)|what\s+did\s+you\s+say|sorry\s*\??$)"
    r"|\b(phir\s+se|fir\s+se|dobara|dubara|ek\s+baar\s+aur)\b"
    r"|फिर से|दोबारा|एक बार और|दुबारा",
    re.I)
MAX_REPEAT_WORDS = 9


def asks_for_elderly_mode(text: str) -> bool:
    return bool(ELDERLY_RE.search(text))


def asks_to_repeat(text: str) -> bool:
    """A short utterance that is only a repeat request (a longer one carries a real question for the LLM)."""
    return len(text.split()) <= MAX_REPEAT_WORDS and bool(REPEAT_RE.search(text))
