"""Send the end-of-call summary to WhatsApp through Twilio's WhatsApp sandbox (or an approved sender).

Settings (.env):
    TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN   from console.twilio.com
    TWILIO_WHATSAPP_FROM                    sandbox number, default whatsapp:+14155238886
    WHATSAPP_TO                             your number with country code, e.g. +9198XXXXXXXX
    WHATSAPP_MAX_SENDS                      hard cap on messages ever sent (default 60; Twilio trial quota is 100)
The recipient must have joined the sandbox and messaged it within the last 24 hours: outside that window
WhatsApp only accepts approved templates and Twilio answers "ContentSid Required".
Successful sends are counted in calls/whatsapp_sent.json, which survives restarts.
"""
import json
import os
import threading

import httpx

from config import CONFIG
from notify.text import format_summary as _format

SANDBOX_FROM = "whatsapp:+14155238886"
_COUNTER = CONFIG.calls_dir / "whatsapp_sent.json"
_count_lock = threading.Lock()


def _max_sends() -> int:
    return int(os.getenv("WHATSAPP_MAX_SENDS", "60"))


def sent_count() -> int:
    try:
        return int(json.loads(_COUNTER.read_text())["sent"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def _record_send() -> None:
    _COUNTER.parent.mkdir(parents=True, exist_ok=True)
    _COUNTER.write_text(json.dumps({"sent": sent_count() + 1}))


def _settings() -> dict | None:
    sid, token, to = (os.getenv(k, "").strip() for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "WHATSAPP_TO"))
    if not (sid and token and to):
        return None
    sender = os.getenv("TWILIO_WHATSAPP_FROM", "").strip() or SANDBOX_FROM
    wa = lambda n: n if n.startswith("whatsapp:") else f"whatsapp:{n}"
    return {"sid": sid, "token": token, "from": wa(sender), "to": wa(to)}


def enabled() -> bool:
    return _settings() is not None


def format_summary(summary: dict) -> str:
    return _format(summary, "whatsapp")


def send_summary(summary: dict) -> dict:
    """Send the summary. Returns {"sent": bool, "body": str, "error"/"sid": ...}; never raises."""
    body = format_summary(summary)
    s = _settings()
    if s is None:
        return {"sent": False, "body": body, "error": "WhatsApp not configured (set TWILIO_* and WHATSAPP_TO in .env)"}
    with _count_lock:  # one send at a time, so concurrent calls can't overshoot the cap
        if sent_count() >= _max_sends():
            return {"sent": False, "body": body, "error": f"WhatsApp send limit reached ({_max_sends()} messages)"}
        try:
            r = httpx.post(f"https://api.twilio.com/2010-04-01/Accounts/{s['sid']}/Messages.json",
                           auth=(s["sid"], s["token"]), data={"From": s["from"], "To": s["to"], "Body": body}, timeout=15)
        except httpx.HTTPError as e:
            return {"sent": False, "body": body, "error": f"{type(e).__name__}: {e}"}
        if r.status_code >= 300:
            try:
                msg = r.json().get("message", r.text)
            except ValueError:
                msg = r.text
            return {"sent": False, "body": body, "error": f"Twilio {r.status_code}: {msg[:200]}"}
        _record_send()
        return {"sent": True, "body": body, "sid": r.json().get("sid")}
