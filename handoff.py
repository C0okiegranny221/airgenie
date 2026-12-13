"""Hand a caller over to a person, entirely in the browser (no phone network, no per-minute cost).

Flow: the caller asks for a person (or AirGenie offers one) -> the site shows "Talk to a person" -> on tap,
AirGenie routes the call to a department (ops/departments.py) -> the caller hears "please hold" -> the call rings
in that department's tab on the operations console (/console.html), and the department's Telegram chat (if set)
gets a briefing with a link to that tab -> an agent taps Answer in the tab -> the server relays live audio between
the caller's and the agent's WebSockets (16 kHz 16-bit mono PCM frames) -> either side ends it and the caller is
back with AirGenie.

Nobody answers within RING_TIMEOUT_S (or no agent is on duty for the department and Telegram isn't set up)? The
caller is not left on hold: AirGenie offers a callback instead, which becomes a ticket in the department's tab.

Why not a phone call: the Twilio free trial only places calls from its own Console, so a server-initiated call to
the rep's phone was refused (2026-11-28). Relaying through our own server also works on networks that block
browser-to-browser (WebRTC) audio.

The console is protected by CONSOLE_KEY, which travels in the URL fragment (#k=...): browsers never send a
fragment to the server or put it in access logs. Without CONSOLE_KEY a random key is made at start-up and the
console link is printed in the server log.

Settings (.env): CONSOLE_KEY, PUBLIC_URL, TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (optionally per department, see
notify/telegram.py). Limits: HANDOFF_MAX_SECONDS per transfer (default 600).
"""
import os
import re
import secrets
from functools import lru_cache
from urllib.parse import quote

from agent import languages
from ops import departments

RING_TIMEOUT_S = 45

# The caller asking for a person. "travel agent" is a booking channel, not a request.
ASK_RE = re.compile(
    r"(?<!travel )\b(agent|human|real person|a person|someone|somebody|representative|executive|operator|staff|"
    r"supervisor|manager|support|helpline|customer (care|service|support)|call ?centre|call ?center|transfer|"
    r"connect me|speak to|talk to)\b"
    r"|\b(insaan|aadmi|kisi se|baat karni|baat karna|baat karwa|baat kara|team se|support se)\b"
    r"|एजेंट|कस्टमर|सपोर्ट|किसी से|बात करनी|बात करा|इंसान"
    # the extra call languages' own phrases (agent/languages.py)
    + "".join(f"|\\b(?:{l.ask})\\b" if l.latin else f"|{l.ask}" for l in languages.EXTRA.values() if l.ask),
    re.I)
# AirGenie offering one. The system prompt makes it name the button ("Talk to a person"), in English or, in a
# Hinglish reply, in Devanagari, so these phrases are what it actually says.
OFFER_RE = re.compile(
    r"talk to a person|connect you (to|with)|customer service agent|support team"
    # the extra call languages' "support team" and button name (agent/languages.py; the prompt names the button)
    + "".join(f"|{alt}" for l in languages.EXTRA.values() for alt in (l.support_team, l.button) if alt) +
    r"|टॉक टू ए पर्सन|पर्सन बटन|सपोर्ट टीम|एजेंट से|कस्टमर सर्विस|कस्टमर सपोर्ट|कनेक्ट कर",
    re.I)

LINES = {
    "hold": {"english": "Connecting you to the AirGenie support team. Please stay on the line.",
             "hinglish": "मैं आपको एयरजीनी सपोर्ट टीम से जोड़ रही हूँ। कृपया लाइन पर बने रहें।"},
    "busy": {"english": "Sorry, nobody from the support team can take the call right now. I've passed your details "
                        "to them, and I'm still here to help.",
             "hinglish": "माफ़ कीजिए, अभी सपोर्ट टीम से कोई कॉल नहीं ले पा रहा है। आपकी जानकारी टीम तक पहुँचा दी गई है, "
                         "और मैं अभी भी आपकी मदद के लिए यहाँ हूँ।"},
    "back": {"english": "You're back with AirGenie. What else can I help you with?",
             "hinglish": "आप वापस एयरजीनी के साथ हैं। मैं और क्या मदद कर सकती हूँ?"},
    "callback_offer": {"english": "Sorry, everyone on the team is busy right now. Instead of waiting on hold, I can book a "
                                  "callback: enter your number on the screen. Or keep asking me.",
                       "hinglish": "माफ़ कीजिए, अभी टीम में सब व्यस्त हैं। होल्ड पर इंतज़ार करने की जगह मैं कॉलबैक बुक कर "
                                   "सकती हूँ: स्क्रीन पर अपना नंबर डालिए। या मुझसे पूछते रहिए।"},
    "callback_booked": {"english": "Done. Your callback is booked, and the team already has the notes from this call. "
                                   "Is there anything else I can help with?",
                        "hinglish": "हो गया। आपका कॉलबैक बुक हो गया है, और टीम के पास इस कॉल की जानकारी पहुँच गई है। "
                                    "क्या मैं और कुछ मदद कर सकती हूँ?"},
}


for _lang, _extra in languages.EXTRA.items():  # Spanish, French, Italian, Portuguese (agent/languages.py)
    for _kind, _line in _extra.handoff.items():
        LINES[_kind][_lang] = _line


def public_url() -> str:
    return os.getenv("PUBLIC_URL", "").strip().rstrip("/")


def enabled() -> bool:
    """The console is always there to take a transfer (and a callback covers the case where nobody answers)."""
    return True


def max_seconds() -> int:
    return int(os.getenv("HANDOFF_MAX_SECONDS", "600"))


@lru_cache(maxsize=1)
def console_key() -> str:
    return os.getenv("CONSOLE_KEY", "").strip() or secrets.token_urlsafe(12)


def key_ok(key) -> bool:
    return isinstance(key, str) and bool(key) and secrets.compare_digest(key, console_key())


def console_link(department: str | None = None, base: str | None = None) -> str:
    """Link to the console (a department's tab when given). Relative when there's no PUBLIC_URL."""
    tab = f"&d={quote(department)}" if department else ""
    return f"{base if base is not None else public_url()}/console.html#k={quote(console_key())}{tab}"


def _facts(session) -> dict:
    d = session.caller_details
    return {k: d[k] for k in ("pnr", "flight", "flight_status", "route_type", "payment_mode", "delay_hours") if d.get(k)}


def briefing(session, link: str, summary: dict | None = None, summary_pending: bool = False,
             department: str | None = None) -> str:
    """What the department reads on Telegram (HTML), with a link to its console tab. Sent at once without
    `summary`, then edited in place once the summary of the call so far is ready."""
    from html import escape as h

    lines = [f"📞 <b>{h(departments.label(department)) + ': a' if department else 'A'} caller wants to talk to a person</b>",
             f"Call {h(session.call_id)} · speaks {h(languages.english_name(session.language))}"
             + (" · 👴 <b>elderly mode: speak slowly</b>" if getattr(session, "elderly", False) else "")
             + (" · 😟 <b>caller is upset: start by acknowledging it</b>" if getattr(session, "escalated", False) else "")]
    if link:
        lines += ["", f'👉 <a href="{h(link)}">Answer in the console</a> (opens the {h(departments.label(department))} tab; tap Answer)']
    if facts := _facts(session):
        lines += ["", "<b>Known details</b>"] + [f"• {h(f'{k}: {v}')}" for k, v in facts.items()]
    if summary:
        lines += ["", f"<b>So far</b>: {h(summary.get('narrative_summary', '').strip())}"]
        if summary.get("qa"):
            lines += ["", "<b>What was asked</b>"]
            lines += [f"• {h(qa['question'])} → {h(qa['answer_given'])}" for qa in summary["qa"][:4]]
        if summary.get("unresolved"):
            lines += ["", "<b>Unresolved</b>"] + [f"• {h(u)}" for u in summary["unresolved"][:3]]
        if summary.get("follow_up_actions"):
            lines += ["", "<b>Next steps</b>"] + [f"• {h(a)}" for a in summary["follow_up_actions"][:3]]
        lines += ["", f"<b>Sentiment</b>: {h(str(summary.get('caller_sentiment', '-')))}"]
        if summary.get("turns_in_english"):
            lines += ["", "<b>The conversation in English</b>"]
            for t in summary["turns_in_english"][-3:]:
                lines += [f"• Caller: {h(t['caller'][:200])}", f"  AirGenie: {h(t['airgenie'][:200])}"]
    elif summary_pending:
        lines += ["", "<i>⏳ Summary of the call so far (what was asked, next steps, sentiment) is on its way…</i>"]
    if session.turns and not summary:
        lines += ["", "<b>Last exchanges</b>"]
        for t in session.turns[-3:]:
            lines.append(f"• Caller: {h(t['user_text'][:200])}")
            lines.append(f"  AirGenie: {h(t['assistant_text'][:200])}")
    lines += ["", f"<i>The caller waits {RING_TIMEOUT_S} s. Demo: bookings are fictional.</i>"]
    return "\n".join(lines)


def summary_data(summary: dict | None) -> dict | None:
    """The parts of the call-so-far summary the console shows."""
    if not summary:
        return None
    return {"narrative": summary.get("narrative_summary", ""),
            "asked": [{"q": qa["question"], "a": qa["answer_given"]} for qa in summary.get("qa", [])[:4]],
            "unresolved": summary.get("unresolved", [])[:3], "next_steps": summary.get("follow_up_actions", [])[:3],
            "sentiment": summary.get("caller_sentiment", ""),
            # an extra-language call's conversation in English (agent/summary.TranslatedHandoffBrief), last 4 turns
            "in_english": [{"caller": t["caller"][:300], "airgenie": t["airgenie"][:300]}
                           for t in summary.get("turns_in_english", [])[-4:]]}


def briefing_data(session, summary: dict | None = None) -> dict:
    """The same facts for the console."""
    return {"call_id": session.call_id, "language": session.language,
            "language_name": languages.english_name(session.language), "elderly": getattr(session, "elderly", False),
            "escalated": getattr(session, "escalated", False),
            "details": _facts(session),
            "turns": [{"caller": t["user_text"][:300], "airgenie": t["assistant_text"][:300]} for t in session.turns[-4:]],
            "summary": summary_data(summary)}
