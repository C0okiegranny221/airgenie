"""Talk to a person: detection, briefings, and the full caller <-> console agent relay through the real server code,
plus the callback offered when nobody answers."""
from types import SimpleNamespace as NS

import pytest

import handoff
from agent import fillers


@pytest.mark.parametrize("text,asks", [
    ("Can I talk to an agent?", True), ("I want a real person", True), ("customer care se baat karni hai", True),
    ("Mujhe kisi se baat karni hai", True), ("I booked through a travel agent", False), ("What's the baggage limit?", False),
    ("Mujhe aapke customer support team se baat karni hai.", True),   # a real call that missed, 2026-11-28
    ("Can you connect me to the helpline?", True), ("Meri flight late hai, mujhe kya milega?", False),
])
def test_caller_asking_for_a_person(text, asks):
    assert bool(handoff.ASK_RE.search(text)) is asks


def test_agent_offer_detected_in_english_and_devanagari():
    assert handoff.OFFER_RE.search("I can connect you to a customer service agent from our support team.")
    assert handoff.OFFER_RE.search("मैं आपको एजेंट से कनेक्ट कर सकती हूँ।")
    # the real reply that missed: it named the button in Devanagari
    assert handoff.OFFER_RE.search("आपकी स्क्रीन पर टॉक टू ए पर्सन बटन आ गया है, आप उस पर टैप करके हमारी सपोर्ट टीम से बात कर सकते हैं।")
    assert not handoff.OFFER_RE.search("You can carry seven kilograms.")


def test_briefing_has_link_and_escapes(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    from agent.session import CallSession

    s = CallSession()
    s.caller_details = {"pnr": "P5V1CJ", "flight": "6E 0379 CCU-GAU"}
    s.turns = [{"user_text": "fee <₹900> & tax?", "assistant_text": "ok"}]
    text = handoff.briefing(s, "https://demo.example/console.html#k=abc&d=refunds")
    assert 'href="https://demo.example/console.html#k=abc&amp;d=refunds"' in text
    assert "&lt;₹900&gt; &amp; tax?" in text and "P5V1CJ" in text
    assert handoff.briefing_data(s)["details"]["pnr"] == "P5V1CJ"


# ---------- the full flow through server.py, with Telegram stubbed out ----------

KEY = "test-console-key"


@pytest.fixture
def app(tmp_path, monkeypatch):
    import server
    from ops import console, records, tickets

    for mod in ("agent.session", "ops.tickets", "ops.records"):
        monkeypatch.setattr(f"{mod}.CONFIG", NS(calls_dir=tmp_path))
    tickets.reset(), records.reset()
    monkeypatch.setenv("PUBLIC_URL", "https://demo.example")
    monkeypatch.setenv("CONSOLE_KEY", KEY)
    handoff.console_key.cache_clear()
    pings = []
    monkeypatch.setattr(server.notify.telegram, "enabled", lambda department=None: True)
    monkeypatch.setattr(server.notify.telegram, "send_html", lambda text, department=None: pings.append((department, text)) or 1)
    original = server.Call.__init__

    def init(self, ws):  # skip the "caller asked for a person" turn (that needs the LLM)
        original(self, ws)
        self.handoff_offered = True

    monkeypatch.setattr(server.Call, "__init__", init)
    hub = console.Hub()
    hub.attach()
    monkeypatch.setattr(server, "_hub", hub)
    monkeypatch.setattr(server, "_unavailable", lambda: None)  # no warm-up here (no lifespan): take calls anyway
    monkeypatch.setattr(server, "_cache", {k: [] for k in _cache_keys()})
    from fastapi.testclient import TestClient

    yield TestClient(server.app), pings, server
    hub.detach()
    handoff.console_key.cache_clear()


def _cache_keys():
    keys = ["greeting", "greeting:slow"]
    for lang in ("english", "hinglish"):
        keys += [f"farewell:{lang}"] + [f"handoff_{k}:{lang}" for k in handoff.LINES]
    keys += [k for k, _ in fillers.keys()]
    return keys + [k + ":slow" for k in keys]


def recv_until(ws, msg_type, **match):
    while True:
        m = ws.receive()
        if m.get("text"):
            import json

            d = json.loads(m["text"])
            if d["type"] == msg_type and all(d.get(k) == v for k, v in match.items()):
                return d


def recv_bytes(ws):
    while True:
        m = ws.receive()
        if m.get("bytes") is not None:
            return m["bytes"]


def console(client, name="Asha", departments=None):
    ws = client.websocket_connect("/ws/console")
    c = ws.__enter__()
    hello = {"type": "hello", "key": KEY, "name": name}
    if departments is not None:
        hello["departments"] = departments
    c.send_json(hello)
    return ws, c


def test_console_needs_the_key(app):
    client, _, _ = app
    with client.websocket_connect("/ws/console") as c:
        c.send_json({"type": "hello", "key": "guess", "name": "x"})
        assert recv_until(c, "invalid")


def test_caller_and_agent_talk_through_the_department_tab(app):
    client, pings, server = app
    ctx, agent = console(client)
    snap = recv_until(agent, "snapshot")
    assert [d["id"] for d in snap["departments"]] == ["refunds", "baggage", "booking_changes", "special_assistance"]
    assert len(snap["records"]) == 5
    with client.websocket_connect("/ws") as caller:
        caller.send_json({"type": "handoff_request"})
        ringing = recv_until(caller, "handoff_ringing")
        assert ringing["wait_s"] == handoff.RING_TIMEOUT_S and ringing["department"] == "booking_changes"
        t = recv_until(agent, "transfer", status="ringing")
        call_id = t["call_id"]
        assert t["briefing"]["call_id"] == call_id
        assert pings and pings[0][0] == "booking_changes" and "console.html#k=" + KEY + "&amp;d=booking_changes" in pings[0][1]
        # an agent moves it to the right department while it rings
        agent.send_json({"type": "move", "call_id": call_id, "department": "refunds"})
        assert recv_until(agent, "transfer", department="refunds")["status"] == "ringing"
        agent.send_json({"type": "answer", "call_id": call_id})
        assert recv_until(agent, "live")["call_id"] == call_id
        live = recv_until(caller, "handoff_live")
        assert live["agent"] == "Asha" and live["department_label"] == "Refunds"
        caller.send_bytes(b"\x01\x02" * 320)          # caller's voice reaches the agent...
        assert recv_bytes(agent) == b"\x01\x02" * 320
        agent.send_bytes(b"\x03\x04" * 320)           # ...and the agent's reaches the caller
        assert recv_bytes(caller) == b"\x03\x04" * 320
        agent.send_json({"type": "end"})
        assert recv_until(agent, "ended")["reason"] == "agent ended"
        result = recv_until(caller, "handoff_result")
        assert result["status"] == "completed"
        assert not server._hub.transfers
        # a second answer is refused: the caller is no longer waiting
        agent.send_json({"type": "answer", "call_id": call_id})
        assert "no longer waiting" in recv_until(agent, "notice")["message"]
    ctx.__exit__(None, None, None)
    from ops import tickets

    done = [t for t in tickets.all_tickets() if t["kind"] == "handover"]
    assert done[0]["status"] == "done" and done[0]["department"] == "refunds"


def test_several_callers_can_wait_in_one_queue(app):
    client, _, server = app
    ctx, agent = console(client)
    with client.websocket_connect("/ws") as first, client.websocket_connect("/ws") as second:
        first.send_json({"type": "handoff_request"})
        recv_until(first, "handoff_ringing")
        second.send_json({"type": "handoff_request"})
        recv_until(second, "handoff_ringing")
        assert len(server._hub.transfers) == 2
        first.send_json({"type": "handoff_end"})
        assert recv_until(first, "handoff_result")["status"] == "caller ended"
        assert len(server._hub.transfers) == 1
    ctx.__exit__(None, None, None)


def test_nobody_on_duty_offers_a_callback_instead_of_hold(app, monkeypatch):
    client, pings, server = app
    monkeypatch.setattr(server.notify.telegram, "enabled", lambda department=None: False)
    ctx, agent = console(client, departments=["baggage"])   # on duty, but not for the general desk
    recv_until(agent, "snapshot")
    with client.websocket_connect("/ws") as caller:
        caller.send_json({"type": "handoff_request"})
        assert recv_until(caller, "handoff_result")["status"] == "nobody on duty"
        offer = recv_until(caller, "callback_offer")
        assert offer["department"] == "booking_changes"
        caller.send_json({"type": "callback_request", "phone": "12345", "when": "now"})
        assert recv_until(caller, "callback_invalid")
        caller.send_json({"type": "callback_request", "phone": "98765 43210", "when": "within an hour"})
        booked = recv_until(caller, "callback_booked")
        assert booked["phone"] == "+919876543210"
        t = recv_until(agent, "ticket", kind="callback")
        assert t["department"] == "booking_changes" and t["status"] == "open" and t["phone"] == "+919876543210"
        agent.send_json({"type": "ticket", "id": t["id"], "status": "done"})
        assert recv_until(agent, "ticket", id=t["id"], status="done")["notes"][-1]["text"] == "Marked done by Asha"
    ctx.__exit__(None, None, None)


def test_no_answer_rings_out_into_a_callback_offer(app, monkeypatch):
    client, _, server = app
    monkeypatch.setattr(handoff, "RING_TIMEOUT_S", 0.2)
    with client.websocket_connect("/ws") as caller:
        caller.send_json({"type": "handoff_request"})
        recv_until(caller, "handoff_ringing")
        assert recv_until(caller, "handoff_result")["status"] == "no answer"
        assert recv_until(caller, "callback_offer")["department_label"] == "Booking changes"


def test_elderly_switch_and_repeat_without_a_reply(app):
    client, _, server = app
    with client.websocket_connect("/ws") as caller:
        caller.send_json({"type": "start", "elderly": True})
        recv_until(caller, "ready")
        caller.send_json({"type": "elderly", "on": False})
        assert recv_until(caller, "elderly")["on"] is False
        caller.send_json({"type": "repeat"})            # nothing said yet: just back to idle
        assert recv_until(caller, "status")["state"] in ("idle", "speaking")


def test_summary_notes_the_handoff():
    import server

    call = NS(handoff={"status": "completed", "duration_s": 75})
    summary = {}
    server._add_handoff(summary, call)
    assert summary["handoff"] == "yes (Support), spoke for 75 s"
    from notify.text import format_summary

    text = format_summary({"started_at": "2026-11-28T10:00:00", "turns": 1, "narrative_summary": "x", **summary})
    assert "Handed to the support team: yes (Support), spoke for 75 s" in text


SUMMARY = {"narrative_summary": "Caller was denied boarding and asked about compensation.",
           "qa": [{"question": "What compensation do I get?", "answer_given": "₹7,600 under DGCA rules",
                   "sources": [], "figures_quoted": ["₹7,600"]}],
           "unresolved": ["Wants to rebook on a later flight"], "follow_up_actions": ["Help rebook the passenger"],
           "caller_sentiment": "frustrated → calmer", "caller_intents": [], "caller_details": [],
           "escalation_recommended": True}


def test_briefing_pending_then_with_summary(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    from agent.session import CallSession

    s = CallSession()
    s.turns = [{"user_text": "I was denied boarding", "assistant_text": "You get ₹7,600"}]
    first = handoff.briefing(s, "https://demo.example/console.html#k=x", summary_pending=True)
    assert "on its way" in first and "Last exchanges" in first and "What was asked" not in first
    full = handoff.briefing(s, "https://demo.example/console.html#k=x", SUMMARY)
    for part in ("What was asked", "What compensation do I get? → ₹7,600 under DGCA rules", "Unresolved",
                 "Next steps", "Help rebook the passenger", "Sentiment</b>: frustrated → calmer", "#k=x"):
        assert part in full, part
    assert "on its way" not in full and "Last exchanges" not in full
    data = handoff.briefing_data(s, SUMMARY)["summary"]
    assert data["asked"][0]["q"] == "What compensation do I get?" and data["next_steps"] == ["Help rebook the passenger"]
    assert data["sentiment"] == "frustrated → calmer"
    assert handoff.briefing_data(s)["summary"] is None


def test_calls_are_turned_away_without_a_key_or_before_warm_up(monkeypatch):
    """The page must open without GEMINI_API_KEY (judges run without one); a call then says what's missing."""
    import server
    from fastapi.testclient import TestClient

    client = TestClient(server.app)
    monkeypatch.setattr(server.CONFIG.__class__, "api_key", lambda self: None)
    assert client.get("/").status_code == 200
    assert "key not set" in client.get("/api/health").json()["problem"]
    with client.websocket_connect("/ws") as ws:
        m = ws.receive_json()
    assert m["type"] == "unavailable" and "GEMINI_API_KEY" in m["message"]

    monkeypatch.setattr(server.CONFIG.__class__, "api_key", lambda self: "test-key")
    monkeypatch.setattr(server, "_cache", {})
    with client.websocket_connect("/ws") as ws:
        assert "still loading" in ws.receive_json()["message"]


def test_hanging_up_before_any_question_ends_the_page_state(app):
    """2026-12-12: with no turns the server sent the empty summary but never "ended", so the page stayed on
    "Writing the call summary". A malformed frame must not drop the call either."""
    client, _, _ = app
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start"})
        recv_until(ws, "status", state="idle")
        ws.send_text("not json")
        ws.send_text("[1, 2]")
        ws.send_json({"type": "end"})
        assert recv_until(ws, "summary")["summary"] is None
        recv_until(ws, "status", state="ended")
