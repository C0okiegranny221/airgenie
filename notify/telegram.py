"""Send the end-of-call summary to a Telegram chat through a bot.

Setup (about 5 minutes):
  1. In Telegram, open @BotFather, send /newbot and pick a name; it replies with a bot token.
  2. Add TELEGRAM_BOT_TOKEN=<token> to .env.
  3. Open your new bot in Telegram and send it any message (e.g. /start).
  4. Run  .venv/bin/python -m notify.telegram --setup
     It finds your chat id, writes TELEGRAM_CHAT_ID to .env and sends one test message.
"""
import os
import sys

import httpx

from notify.text import format_summary

API = "https://api.telegram.org/bot{token}/{method}"


def _settings(department: str | None = None) -> dict | None:
    """Bot token and chat. A department can have its own bot and/or chat (TELEGRAM_BOT_TOKEN_REFUNDS,
    TELEGRAM_CHAT_ID_REFUNDS, ...: the department id in capitals); anything not set falls back to the defaults."""
    def env(name: str) -> str:
        if department:
            if v := os.getenv(f"{name}_{department.upper()}", "").strip():
                return v
        return os.getenv(name, "").strip()

    token, chat = env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID")
    return {"token": token, "chat": chat} if token and chat else None


def enabled(department: str | None = None) -> bool:
    return _settings(department) is not None


def _call(token: str, method: str, **data) -> dict:
    r = httpx.post(API.format(token=token, method=method), data=data, timeout=15)
    body = r.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {r.status_code}: {body.get('description', r.text)[:200]}")
    return body["result"]


def send_html(text: str, department: str | None = None) -> int | None:
    """Send one HTML-formatted message to the configured chat (the department's, if it has one); returns its
    message id (None on failure)."""
    s = _settings(department)
    if s is None:
        return None
    try:
        return _call(s["token"], "sendMessage", chat_id=s["chat"], text=text, parse_mode="HTML",
                     disable_web_page_preview="true")["message_id"]
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError):
        return None


def edit_html(message_id: int, text: str, department: str | None = None) -> bool:
    """Replace the text of a message sent earlier (e.g. to add a summary once it is ready). Never raises."""
    s = _settings(department)
    if s is None or not message_id:
        return False
    try:
        _call(s["token"], "editMessageText", chat_id=s["chat"], message_id=message_id, text=text, parse_mode="HTML",
              disable_web_page_preview="true")
        return True
    except (httpx.HTTPError, RuntimeError, ValueError):
        return False


def send_summary(summary: dict) -> dict:
    """Send the summary. Returns {"sent": bool, "body": plain text, "error"?}; never raises."""
    body = format_summary(summary, "plain")
    s = _settings()
    if s is None:
        return {"sent": False, "body": body, "error": "Telegram not configured (set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)"}
    try:
        _call(s["token"], "sendMessage", chat_id=s["chat"], text=format_summary(summary, "html"),
              parse_mode="HTML", disable_web_page_preview="true")
    except (httpx.HTTPError, RuntimeError, ValueError) as e:
        return {"sent": False, "body": body, "error": f"{type(e).__name__}: {e}"}
    return {"sent": True, "body": body}


def setup() -> None:
    """Find the chat that last messaged the bot, save its id to .env, and send one test message."""
    from dotenv import load_dotenv

    from config import ROOT

    env = ROOT / ".env"
    load_dotenv(env, override=True)
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("Add TELEGRAM_BOT_TOKEN=<token from @BotFather> to .env first.")
    me = _call(token, "getMe")
    updates = _call(token, "getUpdates")
    chats = [u["message"]["chat"] for u in updates if "message" in u]
    if not chats:
        sys.exit(f"No messages found. Open t.me/{me['username']} in Telegram, send it any message, then run this again.")
    chat = chats[-1]
    lines = [l for l in env.read_text().splitlines() if not l.startswith("TELEGRAM_CHAT_ID=")]
    env.write_text("\n".join(lines + [f"TELEGRAM_CHAT_ID={chat['id']}"]) + "\n")
    os.environ["TELEGRAM_CHAT_ID"] = str(chat["id"])
    print(f"Bot @{me['username']} -> chat with {chat.get('first_name') or chat.get('title')} saved to .env")
    r = send_summary({"started_at": "2026-11-28T00:00:00", "turns": 1, "escalation_recommended": False,
                      "caller_sentiment": "n/a", "narrative_summary": "Test message from the AirGenie demo server. "
                      "If you can read this, call summaries are working."})
    print("test message:", "sent" if r["sent"] else r["error"])


if __name__ == "__main__" and "--setup" in sys.argv:
    setup()
