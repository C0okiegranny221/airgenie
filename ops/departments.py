"""The four support departments and how AirGenie picks one for a call.

Routing is plain scoring over what already happened in the call (no extra LLM call, so it is instant and
predictable): which tools ran, what the caller said, the booking's flight status and the caller details. A topic
counts once per turn however many of its words appear, and turn n of N counts n / N, so the latest topic wins:
callers often open with one thing and then move on to what they actually need.
A call with no signal at all goes to Booking changes, the general desk; an agent can move it from the console.
"""
import re

from agent import languages

DEPARTMENTS = {
    "refunds": {"en": "Refunds", "hi": "रिफंड"},
    "baggage": {"en": "Baggage", "hi": "बैगेज"},
    "booking_changes": {"en": "Booking changes", "hi": "बुकिंग बदलाव"},
    "special_assistance": {"en": "Special assistance", "hi": "विशेष सहायता"},
}
DEFAULT = "booking_changes"

KEYWORDS = {
    "refunds": r"refund|money back|paisa wapas|paise wapas|pais[ae] (kab|kitne)|compensation|reimburs|claim|"
               r"रिफंड|पैसे वापस|कम्पेन्सेशन|मुआवज़ा",
    "baggage": r"baggage|luggage|\bbags?\b|suitcase|kilo|\bkgs?\b|excess|power ?bank|liquid|cabin bag|hand bag|"
               r"lost|damaged|samaan|saman|बैगेज|सामान|किलो",
    "booking_changes": r"\bchange|reschedul|\bcancel\b|cancellation|date change|name correction|spelling|\bseat\b|upgrade|"
                       r"another flight|earlier flight|later flight|look-?in|बदल|कैंसिल|सीट|तारीख",
    # "wheel" alone: speech recognition writes wheelchair as "wheel chaar", "wheel se service", "will chair" (2026-12-11)
    "special_assistance": r"wheel|will ?chair|assistance|escort|stairs|seedhi|chal nahi (sakt|pa)|disab|blind|visually|deaf|hearing|pregnan|infant|baby|"
                          r"elderly|senior|old (man|woman|lady|parents?|mother|father)|medical|oxygen|stretcher|"
                          r"unaccompanied|व्हील|सहायता|सीढ़ी|बुज़ुर्ग|गर्भवती",
}
# The extra call languages' topic words (agent/languages.py), so their calls route too.
KEYWORDS = {d: "|".join([p, *languages.TOPICS.get(d, {}).values()]) for d, p in KEYWORDS.items()}
_COMPILED = {d: re.compile(p, re.I) for d, p in KEYWORDS.items()}

TOOL_DEPARTMENT = {
    "get_refund_timeline": "refunds",
    "get_delay_entitlements": "refunds",
    "get_denied_boarding_compensation": "refunds",
    "get_cancellation_compensation": "refunds",
    "get_downgrade_reimbursement": "refunds",
    "request_refund": "refunds",
    "get_baggage_allowance": "baggage",
    "get_baggage_charges": "baggage",
    "get_change_cancellation_rules": "booking_changes",
    "update_contact_details": "booking_changes",
    "request_special_assistance": "special_assistance",
}
STATUS_DEPARTMENT = {"cancelled": "refunds", "denied_boarding": "refunds", "delayed": "refunds"}


def label(department: str | None) -> str:
    return DEPARTMENTS.get(department or "", {}).get("en", "Support")


def scores(turns: list[dict], caller_details: dict | None = None, elderly: bool = False) -> dict[str, float]:
    """Points per department: 2 for a topic the caller raised in a turn, 1.5 for a tool that ran for it, each
    times the turn's weight (n / N)."""
    out = {d: 0.0 for d in DEPARTMENTS}
    n = len(turns)
    for i, t in enumerate(turns, 1):
        w = i / n
        for d, rx in _COMPILED.items():
            if rx.search(t.get("user_text", "")):
                out[d] += 2 * w
        for d in {TOOL_DEPARTMENT.get(c.get("name")) for c in t.get("tool_calls", [])} - {None}:
            out[d] += 1.5 * w
    details = caller_details or {}
    if d := STATUS_DEPARTMENT.get(details.get("flight_status", "")):
        out[d] += 1
    if details.get("passenger_type") in ("reduced_mobility", "pregnant", "senior"):
        out["special_assistance"] += 1
    if elderly:
        out["special_assistance"] += 0.5  # a hint only: an elderly caller asking about baggage still goes to Baggage
    return out


def route(turns: list[dict], caller_details: dict | None = None, elderly: bool = False) -> tuple[str, str]:
    """(department, why) for a call so far."""
    s = scores(turns, caller_details, elderly)
    best = max(s, key=lambda d: s[d])
    if s[best] <= 0:
        return DEFAULT, "no clear topic yet, so the general desk"
    if best == "special_assistance" and s[best] <= 0.5 and elderly:
        return best, "elderly caller, no other topic yet"
    runner_up = sorted(s.values())[-2]
    name = DEPARTMENTS[best]["en"].lower()
    why = f"the call is about {name}" if s[best] >= 2 * max(runner_up, 0.01) else f"mostly about {name}"
    return best, why


def route_session(session) -> tuple[str, str]:
    return route(session.turns, session.caller_details, getattr(session, "elderly", False))
