"""Hand a caller over to a person, entirely in the browser (no phone network, no per-minute cost).

Flow: the caller asks for a person (or AirGenie offers one) -> the site shows "Talk to a person" -> on tap, the
server makes a one-time join token and sends the rep a Telegram briefing with a link to /rep.html#t=<token> ->
the caller hears "please hold" -> the rep opens the link on their phone and taps Answer -> the server relays live
audio between the two WebSockets (16 kHz 16-bit mono PCM frames) -> either side ends it and the caller is back
with AirGenie. No answer within RING_TIMEOUT_S -> "nobody can take the call right now".

Why not a phone call: the Twilio free trial only places calls from its own Console, so a server-initiated call to
the rep's phone was refused (2026-11-28). Relaying through our own server also works on networks that block
browser-to-browser (WebRTC) audio.

The token travels in the URL fragment (#t=...), which browsers never send to the server or put in access logs;
it is valid for one transfer only. One rep, so one transfer at a time.

Settings (.env): TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (the rep's chat), PUBLIC_URL.
Limits: HANDOFF_MAX_SECONDS per transfer (default 600).
"""
import os
import re
import secrets
import time

RING_TIMEOUT_S = 45

# The caller asking for a person. "travel agent" is a booking channel, not a request.
ASK_RE = re.compile(
    r"(?<!travel )\b(agent|human|real person|a person|someone|somebody|representative|executive|operator|staff|"
    r"supervisor|manager|support|helpline|customer (care|service|support)|call ?centre|call ?center|transfer|"
    r"connect me|speak to|talk to)\b"
    r"|\b(insaan|aadmi|kisi se|baat karni|baat karna|baat karwa|baat kara|team se|support se)\b"
    r"|एजेंट|कस्टमर|सपोर्ट|किसी से|बात करनी|बात करा|इंसान",
    re.I)
# AirGenie offering one. The system prompt makes it name the button ("Talk to a person"), in English or, in a
# Hinglish reply, in Devanagari, so these phrases are what it actually says.
OFFER_RE = re.compile(
    r"talk to a person|connect you (to|with)|customer service agent|support team"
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
}


def public_url() -> str:
    return os.getenv("PUBLIC_URL", "").strip().rstrip("/")


def enabled() -> bool:
    from notify import telegram

    return telegram.enabled() and bool(public_url())


def max_seconds() -> int:
    return int(os.getenv("HANDOFF_MAX_SECONDS", "600"))


def join_link(token: str) -> str:
    return f"{public_url()}/rep.html#t={token}"


class Desk:
    """The single rep's desk: at most one transfer ringing or live at a time."""

    def __init__(self):
        self.free()

    def busy(self) -> bool:
        return self.status != "free"

    def ring(self, call) -> str:
        self.token, self.call, self.rep, self.status, self.since = secrets.token_urlsafe(18), call, None, "ringing", time.time()
        return self.token

    def matches(self, token: str) -> bool:
        return bool(token) and self.token is not None and secrets.compare_digest(str(token), self.token)

    def free(self) -> None:
        self.token, self.call, self.rep, self.status, self.since = None, None, None, "free", 0.0


def _facts(session) -> dict:
    d = session.caller_details
    return {k: d[k] for k in ("pnr", "flight", "flight_status", "route_type", "payment_mode", "delay_hours") if d.get(k)}


def briefing(session, link: str, summary: dict | None = None, summary_pending: bool = False) -> str:
    """What the rep reads on Telegram (HTML), with the join link. Sent at once without `summary`, then edited
    in place once the summary of the call so far is ready."""
    from html import escape as h

    lines = ["📞 <b>A caller wants to talk to a person</b>",
             f"Call {h(session.call_id)} · speaks {h(session.language)}",
             "", f'👉 <a href="{h(link)}">Join the call</a> (opens in your browser; tap Answer)']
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
    """The parts of the call-so-far summary the rep page shows."""
    if not summary:
        return None
    return {"narrative": summary.get("narrative_summary", ""),
            "asked": [{"q": qa["question"], "a": qa["answer_given"]} for qa in summary.get("qa", [])[:4]],
            "unresolved": summary.get("unresolved", [])[:3], "next_steps": summary.get("follow_up_actions", [])[:3],
            "sentiment": summary.get("caller_sentiment", "")}


def briefing_data(session, summary: dict | None = None) -> dict:
    """The same facts for the rep page."""
    return {"call_id": session.call_id, "language": session.language, "details": _facts(session),
            "turns": [{"caller": t["user_text"][:300], "airgenie": t["assistant_text"][:300]} for t in session.turns[-4:]],
            "summary": summary_data(summary)}
