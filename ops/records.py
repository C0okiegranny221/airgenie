"""Passenger records, and the small changes AirGenie may make to them on its own during a call.

The demo bookings in data/mock/bookings.json stay untouched. Changes live in a layer on top, saved to
calls/records.json, and get_booking shows them, so a later lookup in the same or another call sees the change.
Each change also creates a ticket in the right department and is pushed to the live console at once
(ops.events), so an agent watching the console sees the record change while the call is still going.

What AirGenie may do without a person (each needs the PNR and a passenger's last name, like get_booking):
  request_special_assistance  wheelchair, visual/hearing support, escort for a senior citizen, expectant mother
  update_contact_details      the phone number and/or email on the booking
  request_refund              only when the airline cancelled the flight: a full refund to the original payment
                              mode is filed at once. Any other refund (passenger cancelling, compensation, a
                              disputed charge) becomes an open request for the Refunds team instead.
Everything else (date or name changes, payments, complaints) is for a person.
"""
import datetime as dt
import json
import re
import threading

from config import CONFIG
from ops import events, tickets

ASSISTANCE = {
    "wheelchair_to_aircraft_door": "Wheelchair to the aircraft door (can climb the aircraft steps)",
    "wheelchair_to_seat": "Wheelchair all the way to the seat (cannot walk or climb steps)",
    "visually_impaired": "Assistance for a visually impaired passenger",
    "hearing_impaired": "Assistance for a hearing impaired passenger",
    "senior_citizen_escort": "Escort through the airport for a senior citizen",
    "expectant_mother": "Assistance for an expectant mother",
}

_BOOKING_ID = {
    "pnr": {"type": "string", "description": "6-character booking reference, e.g. K7Q2PX."},
    "last_name": {"type": "string", "description": "A passenger's last name on the booking."},
}

SCHEMAS = [
    {
        "name": "request_special_assistance",
        "description": "Add a special assistance request (wheelchair, visual or hearing support, senior citizen escort, "
                       "expectant mother) to a booking. AirGenie may do this on its own; the change is saved on the "
                       "booking and the Special assistance team sees it at once. Confirm the type and the passenger "
                       "with the caller first.",
        "input_schema": {
            "type": "object",
            "properties": {
                **_BOOKING_ID,
                "assistance": {"type": "string", "enum": list(ASSISTANCE),
                               "description": "wheelchair_to_aircraft_door if they can manage steps, "
                                              "wheelchair_to_seat if they cannot walk at all."},
                "passenger_first_name": {"type": ["string", "null"],
                                         "description": "Which passenger it is for, or null if there is only one."},
            },
            "required": ["pnr", "last_name", "assistance", "passenger_first_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_contact_details",
        "description": "Change the mobile number and/or email address on a booking (where flight updates are sent). "
                       "AirGenie may do this on its own. Read the new number or email back to the caller and get a "
                       "yes before calling this.",
        "input_schema": {
            "type": "object",
            "properties": {
                **_BOOKING_ID,
                "phone": {"type": ["string", "null"], "description": "New mobile number with country code if given, or null."},
                "email": {"type": ["string", "null"], "description": "New email address, or null."},
            },
            "required": ["pnr", "last_name", "phone", "email"],
            "additionalProperties": False,
        },
    },
    {
        "name": "request_refund",
        "description": "Ask for a refund on a booking. If the airline cancelled the flight, the full refund is filed "
                       "at once and the result says when it arrives. Otherwise it is passed to the Refunds team as an "
                       "open request (the result says so); tell the caller the team will review it, and don't "
                       "promise an amount.",
        "input_schema": {
            "type": "object",
            "properties": {
                **_BOOKING_ID,
                "reason": {"type": ["string", "null"], "description": "The caller's reason in a few words, or null."},
            },
            "required": ["pnr", "last_name", "reason"],
            "additionalProperties": False,
        },
    },
]

_lock = threading.Lock()
_overlay: dict[str, dict] | None = None


def _path():
    return CONFIG.calls_dir / "records.json"


def _load() -> dict[str, dict]:
    global _overlay
    if _overlay is None:
        try:
            _overlay = json.loads(_path().read_text())
        except (FileNotFoundError, ValueError):
            _overlay = {}
    return _overlay


def _save() -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_overlay, ensure_ascii=False, indent=1))


def reset() -> None:
    """Forget the in-memory copy (tests point CONFIG at a fresh directory)."""
    global _overlay
    with _lock:
        _overlay = None


def clear() -> None:
    """Remove every change (the console's "reset demo data")."""
    global _overlay
    with _lock:
        _overlay = {}
        _save()
    for pnr in _bookings():
        events.emit("record", view(pnr))


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _bookings() -> dict:
    from rag.tools import _load_bookings

    return _load_bookings()


def changes(pnr: str) -> dict:
    with _lock:
        return json.loads(json.dumps(_load().get(pnr, {})))


def apply_to_booking(pnr: str, booking: dict) -> None:
    """Show saved changes in a get_booking result (in place)."""
    c = changes(pnr)
    if c.get("special_assistance"):
        booking["special_assistance"] = [ASSISTANCE[a["type"]] + (f" for {a['passenger']}" if a.get("passenger") else "")
                                         for a in c["special_assistance"]]
    if c.get("contact"):
        booking["contact"] = c["contact"]
    if c.get("refund"):
        booking["refund"] = {k: c["refund"][k] for k in ("status", "requested_at") if k in c["refund"]}


def view(pnr: str) -> dict:
    """One passenger record for the console: the booking's main facts plus every change and its history."""
    b = _bookings()[pnr]
    seg = b["segments"][0]
    return {"pnr": pnr, "passengers": [p["name"] for p in b["passengers"]],
            "flight": f"{seg['flight_no']} {seg['from']}-{seg['to']}", "departs": seg["scheduled_departure"],
            "status": seg["status"], "payment_mode": b["payment_mode"], "changes": changes(pnr)}


def all_views() -> list[dict]:
    return [view(p) for p in _bookings()]


def _record(pnr: str, field: str, value, summary: str, session=None) -> None:
    with _lock:
        rec = _load().setdefault(pnr, {})
        if field == "special_assistance":
            rec.setdefault(field, []).append(value)
        elif field == "contact":
            rec[field] = {**rec.get(field, {}), **value}
        else:
            rec[field] = value
        rec.setdefault("history", []).append({"at": _now(), "change": summary, "by": "AirGenie",
                                              "call_id": getattr(session, "call_id", None)})
        _save()
    events.emit("record", view(pnr))


def _verify(pnr: str, last_name: str):
    """(booking, None) or (None, error result). Same answer for a wrong PNR and a wrong name, as in get_booking."""
    from rag.tools import normalize_pnr, same_last_name

    key = normalize_pnr(pnr)
    b = _bookings().get(key)
    # Matched by sound, like get_booking: speech recognition writes "Qureshi" as "Kureshi" or "कुरैशी".
    if b is None or not last_name or not any(same_last_name(last_name, p["last_name"]) for p in b["passengers"]):
        return None, {"done": False, "reason": f"No booking matches PNR {key} with last name {last_name}. "
                                               "Ask the caller to check both."}
    return b, None


def _ticket_fields(session) -> dict:
    if session is None:
        return {}
    return {"call_id": session.call_id, "language": session.language, "elderly": getattr(session, "elderly", False)}


def request_special_assistance(pnr: str, last_name: str, assistance: str, passenger_first_name: str | None,
                               session=None) -> dict:
    b, err = _verify(pnr, last_name)
    if err:
        return err
    seg = b["segments"][0]
    if seg["status"] in ("cancelled", "denied_boarding"):
        return {"done": False, "reason": f"The flight on this booking is {seg['status'].replace('_', ' ')}; special "
                                         "assistance is added to the new flight once the caller is rebooked."}
    passenger = None
    if passenger_first_name:
        match = [p["name"] for p in b["passengers"] if p["name"].lower().startswith(passenger_first_name.strip().lower())]
        if not match:
            return {"done": False, "reason": f"No passenger called {passenger_first_name} on this booking. "
                                             f"Passengers: {', '.join(p['name'] for p in b['passengers'])}."}
        passenger = match[0]
    elif len(b["passengers"]) > 1:
        return {"done": False, "need_more_information": ["which passenger needs the assistance"],
                "passengers": [p["name"] for p in b["passengers"]]}
    else:
        passenger = b["passengers"][0]["name"]
    existing = changes(b["pnr"]).get("special_assistance", [])
    if any(a["type"] == assistance and a.get("passenger") == passenger for a in existing):
        return {"done": True, "already_on_booking": True, "assistance": ASSISTANCE[assistance], "passenger": passenger}
    _record(b["pnr"], "special_assistance", {"type": assistance, "passenger": passenger, "at": _now()},
            f"Added: {ASSISTANCE[assistance]} for {passenger}", session)
    tickets.create("special_assistance", "self_service", f"{ASSISTANCE[assistance]} for {passenger}", status="done",
                   pnr=b["pnr"], detail=f"Added to {seg['flight_no']} {seg['from']}-{seg['to']} by AirGenie during "
                                        f"the call. It shows on the booking for the {seg['from_city']} airport team.",
                   **_ticket_fields(session))
    return {"done": True, "assistance": ASSISTANCE[assistance], "passenger": passenger,
            "flight": f"{seg['flight_no']} {seg['from_city']} to {seg['to_city']}",
            "note": "Saved on the booking; the Special assistance team and the departure airport can see it."}


_DIGITS = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
           "seven": "7", "eight": "8", "nine": "9", "double": "double", "triple": "triple"}


def normalize_phone(text: str) -> str | None:
    """'+91 98765 43210' / 'nine eight seven ... ' / 'double five' -> '+919876543210'; None if not a phone number."""
    words = re.findall(r"\+|\d+|[a-z]+", text.lower())
    out, repeat = "", 1
    for w in words:
        w = _DIGITS.get(w, w)
        if w in ("double", "triple"):
            repeat = 2 if w == "double" else 3
            continue
        if w == "+" or w.isdigit():
            out += w * repeat if w.isdigit() and len(w) == 1 else w
        repeat = 1
    digits = re.sub(r"\D", "", out)
    if re.fullmatch(r"[6-9]\d{9}", digits):
        return "+91" + digits
    if re.fullmatch(r"(?:91|0)[6-9]\d{9}", digits):
        return "+91" + digits[-10:]
    if out.startswith("+") and 8 <= len(digits) <= 15:
        return "+" + digits
    return None


def normalize_email(text: str) -> str | None:
    """'riya dot mehta at gmail dot com' -> 'riya.mehta@gmail.com'; None if it still isn't an email."""
    t = text.strip().lower()
    t = re.sub(r"\s+(at the rate|at)\s+", "@", t)
    t = re.sub(r"\s+dot\s+", ".", t)
    t = re.sub(r"\s+(underscore)\s+", "_", t)
    t = re.sub(r"\s+", "", t)
    return t if re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+", t) else None


def update_contact_details(pnr: str, last_name: str, phone: str | None, email: str | None, session=None) -> dict:
    b, err = _verify(pnr, last_name)
    if err:
        return err
    if not phone and not email:
        return {"done": False, "need_more_information": ["the new mobile number or email address"]}
    new = {}
    if phone:
        if not (p := normalize_phone(phone)):
            return {"done": False, "reason": f"'{phone}' doesn't look like a mobile number. Ask the caller to say it again, "
                                             "digit by digit."}
        new["phone"] = p
    if email:
        if not (e := normalize_email(email)):
            return {"done": False, "reason": f"'{email}' doesn't look like an email address. Ask the caller to spell it."}
        new["email"] = e
    what = " and ".join(f"{k} {v}" for k, v in new.items())
    _record(b["pnr"], "contact", new, f"Contact changed: {what}", session)
    tickets.create("booking_changes", "self_service", f"Contact details updated ({', '.join(new)})", status="done",
                   pnr=b["pnr"], detail=f"New {what}. Changed by AirGenie during the call after the caller confirmed it.",
                   **_ticket_fields(session))
    return {"done": True, "updated": new, "note": "Saved on the booking. Flight updates now go to these details."}


def request_refund(pnr: str, last_name: str, reason: str | None, session=None) -> dict:
    from rag.tools import INDIAN_AIRPORTS, get_refund_timeline

    b, err = _verify(pnr, last_name)
    if err:
        return err
    existing = changes(b["pnr"]).get("refund")
    if existing:
        return {"done": existing["status"] == "refund initiated", "already_requested": True, **existing}
    seg = b["segments"][0]
    route = "domestic" if {seg["from"], seg["to"]} <= INDIAN_AIRPORTS else "international"
    fields = _ticket_fields(session)
    if seg["status"] == "cancelled":
        timeline = get_refund_timeline(b["payment_mode"], route)
        row = (timeline.get("results") or [{}])[0]
        when = (f"within {row['days']} {row['day_type']}" if row.get("days") else row.get("notes", "")).strip()
        refund = {"status": "refund initiated", "requested_at": _now(), "amount_inr": b["total_paid_inr"],
                  "to": b["payment_mode"].replace("_", " "), "expected": when}
        _record(b["pnr"], "refund", refund, f"Full refund of INR {b['total_paid_inr']} initiated (flight cancelled "
                                            f"by the airline)", session)
        tickets.create("refunds", "self_service", f"Full refund initiated: INR {b['total_paid_inr']}", status="done",
                       pnr=b["pnr"], detail=f"{seg['flight_no']} was cancelled by the airline, so AirGenie filed the "
                                            f"full refund to the {refund['to']} during the call. Expected {when}. "
                                            "Any DGCA compensation is separate and needs a person.", **fields)
        return {"done": True, **refund, "sources": timeline.get("sources"),
                "note": "Full refund of the amount paid, filed now. Compensation, if owed, is handled separately by "
                        "the Refunds team."}
    refund = {"status": "with the Refunds team", "requested_at": _now(), "reason": reason or ""}
    _record(b["pnr"], "refund", refund, "Refund request passed to the Refunds team", session)
    tickets.create("refunds", "request", "Refund request to review", status="open", pnr=b["pnr"],
                   detail=f"Flight status: {seg['status'].replace('_', ' ')}. Caller's reason: {reason or 'not given'}. "
                          "Not an airline cancellation, so AirGenie did not file it; fees or compensation need a decision.",
                   **fields)
    return {"done": False, "passed_to_team": True, "status": refund["status"],
            "note": "Not an airline cancellation, so the refund can't be filed automatically. The Refunds team has the "
                    "request and the call notes and will review it. Don't promise an amount or a date."}


ACTIONS = {"request_special_assistance": request_special_assistance,
           "update_contact_details": update_contact_details,
           "request_refund": request_refund}
