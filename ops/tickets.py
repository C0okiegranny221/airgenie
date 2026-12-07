"""Tickets on the console: one per thing a department should see.

kind:   self_service  AirGenie changed a record on its own during a call (status "done")
        request       AirGenie took a request it may not complete itself (status "open")
        handover      a caller asked for a person (status follows the transfer)
        callback      nobody could answer, so the caller booked a callback (status "open" until marked called)
        call_summary  the end-of-call summary, sent to the department the call was routed to
status: done | open | closed

Kept in memory and saved to calls/tickets.json (calls/ is gitignored), newest last, capped at MAX_TICKETS.
"""
import datetime as dt
import json
import threading
import uuid

from config import CONFIG
from ops import events

MAX_TICKETS = 300
_lock = threading.Lock()
_tickets: dict[str, dict] | None = None


def _path():
    return CONFIG.calls_dir / "tickets.json"


def _load() -> dict[str, dict]:
    global _tickets
    if _tickets is None:
        try:
            _tickets = {t["id"]: t for t in json.loads(_path().read_text())}
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            _tickets = {}
    return _tickets


def _save() -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(list(_tickets.values()), ensure_ascii=False, indent=1))


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def reset() -> None:
    """Forget the in-memory copy (tests point CONFIG at a fresh directory)."""
    global _tickets
    with _lock:
        _tickets = None


def create(department: str, kind: str, title: str, status: str = "open", **fields) -> dict:
    with _lock:
        tickets = _load()
        t = {"id": uuid.uuid4().hex[:8], "department": department, "kind": kind, "status": status, "title": title,
             "created_at": _now(), "updated_at": _now(), "notes": [], **fields}
        tickets[t["id"]] = t
        while len(tickets) > MAX_TICKETS:
            tickets.pop(next(iter(tickets)))
        _save()
    events.emit("ticket", t)
    return t


def update(ticket_id: str, note: str | None = None, **fields) -> dict | None:
    with _lock:
        t = _load().get(ticket_id)
        if t is None:
            return None
        t.update(fields, updated_at=_now())
        if note:
            t["notes"].append({"at": _now(), "text": note})
        _save()
    events.emit("ticket", t)
    return t


def get(ticket_id: str) -> dict | None:
    with _lock:
        return _load().get(ticket_id)


def all_tickets() -> list[dict]:
    with _lock:
        return list(_load().values())
