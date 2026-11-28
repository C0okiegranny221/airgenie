"""Where end-of-call summaries go: Telegram when it is configured, else WhatsApp (Twilio), else nowhere
(the site still shows the summary and the message that would have been sent)."""
from notify import telegram, whatsapp
from notify.text import format_summary

NAMES = {"telegram": "Telegram", "whatsapp": "WhatsApp"}


def channel() -> str | None:
    if telegram.enabled():
        return "telegram"
    if whatsapp.enabled():
        return "whatsapp"
    return None


def send_summary(summary: dict) -> dict:
    ch = channel()
    if ch is None:
        return {"sent": False, "channel": "telegram", "body": format_summary(summary), "error": "not configured"}
    result = (telegram if ch == "telegram" else whatsapp).send_summary(summary)
    if ch == "whatsapp":
        result["body"] = format_summary(summary)  # the site shows the plain version
    return {**result, "channel": ch}
