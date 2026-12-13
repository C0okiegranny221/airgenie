"""Short "one moment" lines played when the reply is slow to start (see FILLER_AFTER_S in server.py).

Hard-coded and synthesised once at start-up, so a filler costs nothing at call time. Which set is used comes from a
keyword match on what the caller just said (the routing keywords in ops/departments.py plus PNR mentions), not from
the LLM; within a set the lines are taken in turn, so a call never hears the same filler twice in a row.
Hindi lines use feminine first person: AirGenie speaks as a woman (see the prompt).
"""
import re

from agent import languages
from ops.departments import _COMPILED as TOPIC_RE

LINES = {
    "booking": {
        "english": ["Let me pull up your booking.", "One moment, I'm finding your booking."],
        "hinglish": ["मैं आपकी बुकिंग देख रही हूँ।", "एक पल, मैं आपकी बुकिंग निकाल रही हूँ।"],
    },
    "refunds": {
        "english": ["Let me check what you're entitled to.", "One moment, I'm checking the refund rules."],
        "hinglish": ["मैं देखती हूँ कि आपको क्या मिलेगा।", "एक पल, मैं रिफ़ंड के नियम देख रही हूँ।"],
    },
    "baggage": {
        "english": ["Let me check the baggage rules for you.", "One moment, I'm looking up the baggage allowance."],
        "hinglish": ["मैं बैगेज के नियम देख रही हूँ।", "एक पल, मैं बैगेज अलाउंस चेक करती हूँ।"],
    },
    "booking_changes": {
        "english": ["Let me check the rules for that change.", "One moment, I'm checking the change and cancellation rules."],
        "hinglish": ["मैं बदलाव के नियम देख रही हूँ।", "एक पल, मैं कैंसिलेशन के नियम चेक करती हूँ।"],
    },
    "special_assistance": {
        "english": ["Of course. Let me see how we can help.", "One moment, I'm checking the assistance options."],
        "hinglish": ["ज़रूर, मैं देखती हूँ कि हम कैसे मदद कर सकते हैं।", "एक पल, मैं सहायता के विकल्प देख रही हूँ।"],
    },
    "general": {
        "english": ["One moment, let me check that.", "Sure, give me a second.", "Let me look into that for you."],
        "hinglish": ["एक सेकंड, मैं चेक करती हूँ।", "जी, बस एक पल।", "मैं अभी देखती हूँ।"],
    },
}
for _lang, _extra in languages.EXTRA.items():  # Spanish, French, Italian, Portuguese (agent/languages.py)
    for _topic, _lines in _extra.fillers.items():
        LINES[_topic][_lang] = _lines

# A PNR in the words means a booking lookup is coming, whatever else is asked.
PNR_RE = re.compile(r"\bpnr\b|पीएनआर|पी एन आर|(?<![a-z0-9])(?=[a-z]*\d)(?=\d*[a-z])[a-z0-9]{6}(?![a-z0-9])", re.I)
TOPIC_ORDER = ["special_assistance", "refunds", "baggage", "booking_changes"]  # first match wins


def topic(text: str) -> str:
    if PNR_RE.search(text):
        return "booking"
    return next((t for t in TOPIC_ORDER if TOPIC_RE[t].search(text)), "general")


def keys(langs: tuple[str, ...] = ("english", "hinglish")) -> list[tuple[str, str]]:
    """(cache key, line) for every filler in these languages. English and Hinglish go in the start-up cache; an extra
    language's fillers are made when the first call in it starts."""
    return [(f"filler:{t}:{lang}:{i}", line)
            for t, by_lang in LINES.items() for lang, lines in by_lang.items() if lang in langs
            for i, line in enumerate(lines)]


class Picker:
    """Per call: the next filler's cache key for what the caller said, cycling through each topic's lines."""

    def __init__(self):
        self.used: dict[tuple[str, str], int] = {}

    def next(self, text: str, language: str) -> str:
        t = topic(text)
        lang = language if language in LINES[t] else "english"
        n = self.used.get((t, lang), 0)
        self.used[(t, lang)] = n + 1
        return f"filler:{t}:{lang}:{n % len(LINES[t][lang])}"
