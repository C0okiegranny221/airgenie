"""Operations: department routing, the self-service changes AirGenie makes on its own, and elderly mode."""
import json
from types import SimpleNamespace as NS

import pytest

from agent import caller_mode
from ops import departments, events, records, tickets


@pytest.fixture
def store(tmp_path, monkeypatch):
    for mod in ("agent.session", "ops.tickets", "ops.records"):
        monkeypatch.setattr(f"{mod}.CONFIG", NS(calls_dir=tmp_path))
    tickets.reset(), records.reset()
    seen = []
    listener = lambda kind, payload: seen.append((kind, payload))
    events.subscribe(listener)
    yield seen
    events.unsubscribe(listener)
    tickets.reset(), records.reset()


def turn(text, tools=()):
    return {"user_text": text, "tool_calls": [{"name": n} for n in tools]}


# ---------- routing ----------

@pytest.mark.parametrize("text,tools,dept", [
    ("When will I get my money back?", ["get_refund_timeline"], "refunds"),
    ("Can I carry a power bank in my cabin bag?", [], "baggage"),
    ("I want to change my flight date", ["get_change_cancellation_rules"], "booking_changes"),
    ("My mother needs a wheelchair at Delhi airport", [], "special_assistance"),
    ("Mera refund kab aayega?", [], "refunds"),
    ("मेरा सामान खो गया", [], "baggage"),
])
def test_routes_by_topic(text, tools, dept):
    assert departments.route([turn(text, tools)])[0] == dept


def test_latest_topic_wins_and_no_signal_goes_to_the_general_desk():
    turns = [turn("How many kilos of baggage can I take?"), turn("Actually, I want a refund for the cancelled flight")]
    assert departments.route(turns)[0] == "refunds"
    assert departments.route([turn("Hello there")]) == (departments.DEFAULT, "no clear topic yet, so the general desk")
    assert departments.route([], {"flight_status": "denied_boarding"})[0] == "refunds"


# ---------- self-service changes ----------

def test_special_assistance_is_saved_ticketed_and_shown_in_get_booking(store):
    from rag.tools import get_booking, run_tool

    session = NS(call_id="c1", language="english", elderly=True)
    out, is_error = run_tool("request_special_assistance", {"pnr": "K7Q2PX", "last_name": "Mehta",
                             "assistance": "wheelchair_to_seat", "passenger_first_name": None}, session)
    out = json.loads(out)
    assert not is_error and out["done"] and out["passenger"] == "Riya Mehta"
    [t] = tickets.all_tickets()
    assert (t["department"], t["kind"], t["status"], t["call_id"], t["elderly"]) == \
           ("special_assistance", "self_service", "done", "c1", True)
    assert [k for k, _ in store] == ["record", "ticket"]          # the console hears about both, at once
    assert store[0][1]["changes"]["history"][0]["call_id"] == "c1"
    booking = get_booking("K7Q2PX", "Mehta")["booking"]
    assert booking["special_assistance"] == ["Wheelchair all the way to the seat (cannot walk or climb steps) for Riya Mehta"]
    # asking twice doesn't add it twice
    again = records.request_special_assistance("K7Q2PX", "Mehta", "wheelchair_to_seat", None, session)
    assert again["already_on_booking"] and len(tickets.all_tickets()) == 1


def test_special_assistance_needs_the_right_name_and_passenger(store):
    assert not records.request_special_assistance("K7Q2PX", "Sharma", "wheelchair_to_seat", None)["done"]
    two = records.request_special_assistance("M4D8RT", "Sharma", "senior_citizen_escort", None)
    assert two["need_more_information"] == ["which passenger needs the assistance"]
    ok = records.request_special_assistance("M4D8RT", "Sharma", "senior_citizen_escort", "neha")
    assert ok["done"] and ok["passenger"] == "Neha Sharma"
    assert not records.request_special_assistance("Z9F3LW", "Qureshi", "wheelchair_to_seat", None)["done"]  # cancelled
    assert not tickets.all_tickets()[1:]  # only the one that worked


@pytest.mark.parametrize("spoken,number", [
    ("98765 43210", "+919876543210"), ("+91 98765-43210", "+919876543210"), ("09876543210", "+919876543210"),
    ("nine eight seven six five four three two one zero", "+919876543210"), ("double nine 8 7 6 5 4 3 2 1", "+919987654321"),
    ("12345", None), ("+44 20 7946 0958", "+442079460958"),
])
def test_phone_numbers_as_spoken(spoken, number):
    assert records.normalize_phone(spoken) == number


def test_contact_update_validates_and_saves(store):
    assert not records.update_contact_details("K7Q2PX", "Mehta", "123", None)["done"]
    assert not records.update_contact_details("K7Q2PX", "Mehta", None, "not an email")["done"]
    out = records.update_contact_details("K7Q2PX", "Mehta", "98765 43210", "riya dot mehta at gmail dot com")
    assert out["updated"] == {"phone": "+919876543210", "email": "riya.mehta@gmail.com"}
    assert records.changes("K7Q2PX")["contact"]["email"] == "riya.mehta@gmail.com"
    assert tickets.all_tickets()[0]["department"] == "booking_changes"


def test_refund_is_filed_only_for_an_airline_cancellation(store):
    out = records.request_refund("Z9F3LW", "Qureshi", "flight cancelled")
    assert out["done"] and out["status"] == "refund initiated" and out["expected"].startswith("within")
    t = tickets.all_tickets()[0]
    assert (t["department"], t["status"]) == ("refunds", "done")
    assert records.request_refund("Z9F3LW", "Qureshi", None)["already_requested"]
    # denied boarding: compensation needs a decision, so it goes to the team as an open request
    out = records.request_refund("P5V1CJ", "Das", "denied boarding")
    assert not out["done"] and out["passed_to_team"]
    assert tickets.all_tickets()[-1]["status"] == "open"


def test_records_view_and_reset(store):
    records.update_contact_details("K7Q2PX", "Mehta", "9876543210", None)
    assert next(v for v in records.all_views() if v["pnr"] == "K7Q2PX")["changes"]["contact"]["phone"] == "+919876543210"
    records.clear()
    assert records.changes("K7Q2PX") == {}


def test_action_tools_are_strict_schemas():
    from rag.tools import TOOL_SCHEMAS

    for t in TOOL_SCHEMAS:
        if t["name"] in records.ACTIONS:
            assert t["strict"] and set(t["input_schema"]["required"]) == set(t["input_schema"]["properties"])


# ---------- elderly mode and repeat ----------

@pytest.mark.parametrize("text,on", [
    ("Please speak slowly", True), ("Can you slow down a bit", True), ("I am a senior citizen", True),
    ("I'm 78 years old", True), ("thoda dheere boliye", True), ("कृपया धीरे बोलिए", True),
    ("Is the flight slow?", False), ("My flight is delayed by 3 hours", False), ("I'm 28 years old", False),
])
def test_elderly_mode_requests(text, on):
    assert caller_mode.asks_for_elderly_mode(text) is on


@pytest.mark.parametrize("text,again", [
    ("Can you repeat that?", True), ("Say that again please", True), ("phir se boliye", True), ("दोबारा बोलिए", True),
    ("Sorry?", True), ("Pardon", True),
    ("Can you repeat the baggage fee for an international flight to Dubai with two bags", False),
    ("What is the refund timeline?", False),
])
def test_repeat_requests(text, again):
    assert caller_mode.asks_to_repeat(text) is again


def test_elderly_mode_reaches_the_model_but_not_the_system_prompt(store):
    from agent.prompts import system_prompt
    from agent.session import CallSession

    s = CallSession()
    s.note_details("Please speak slowly, I'm a senior citizen")
    assert s.elderly
    s.add_user_turn("what is the baggage limit", [])
    assert "<caller_mode>elderly</caller_mode>" in s.api_messages[-1]["content"]
    assert "<caller_mode>elderly</caller_mode>" in system_prompt()   # the rule, explained once in the cached prompt


def test_misheard_wheelchair_still_routes_to_special_assistance():
    from ops import departments

    # the real call of 2026-12-11: a delayed booking (refunds hint) and "wheelchair" misheard every time
    turns = [{"user_text": "Mera PNR M4D8RT hai, mujhe apni mother ke lie teacher service book karaani hai.",
              "tool_calls": [{"name": "get_booking"}]},
             {"user_text": "Yah wheel se service neha sharma ke lie hai."},
             {"user_text": "Aur mujhe wheel chaar service book karaana hai."}]
    assert departments.route(turns, {"flight_status": "delayed"})[0] == "special_assistance"
