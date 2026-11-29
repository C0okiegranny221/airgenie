"""Talk to a person: detection, the rep desk, and the full caller <-> rep relay through the real server code."""
from types import SimpleNamespace as NS

import pytest

import handoff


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


def test_desk_tokens_are_one_time():
    desk = handoff.Desk()
    assert not desk.busy()
    t = desk.ring(object())
    assert desk.busy() and desk.matches(t) and not desk.matches("guess") and not desk.matches("")
    desk.free()
    assert not desk.busy() and not desk.matches(t)


def test_briefing_has_link_and_escapes(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    from agent.session import CallSession

    s = CallSession()
    s.caller_details = {"pnr": "P5V1CJ", "flight": "6E 0379 CCU-GAU"}
    s.turns = [{"user_text": "fee <₹900> & tax?", "assistant_text": "ok"}]
    text = handoff.briefing(s, "https://demo.example/rep.html#t=abc")
    assert 'href="https://demo.example/rep.html#t=abc"' in text
    assert "&lt;₹900&gt; &amp; tax?" in text and "P5V1CJ" in text
    assert handoff.briefing_data(s)["details"]["pnr"] == "P5V1CJ"


# ---------- the full flow through server.py, with Telegram stubbed out ----------

@pytest.fixture
def app(tmp_path, monkeypatch):
    import server

    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    monkeypatch.setattr(handoff, "enabled", lambda: True)
    monkeypatch.setenv("PUBLIC_URL", "https://demo.example")
    links = []
    monkeypatch.setattr(server.notify.telegram, "send_html", lambda text: links.append(text) or True)
    original = server.Call.__init__

    def init(self, ws):  # skip the "caller asked for a person" turn (that needs the LLM)
        original(self, ws)
        self.handoff_offered = True

    monkeypatch.setattr(server.Call, "__init__", init)
    monkeypatch.setattr(server, "_desk", handoff.Desk())
    monkeypatch.setattr(server, "_unavailable", lambda: None)  # no warm-up here (no lifespan): take calls anyway
    from fastapi.testclient import TestClient

    return TestClient(server.app), links, server


def recv_until(ws, kind):
    while True:
        m = ws.receive()
        if m.get("text"):
            import json

            d = json.loads(m["text"])
            if d["type"] == kind:
                return d


def recv_bytes(ws):
    while True:
        m = ws.receive()
        if m.get("bytes") is not None:
            return m["bytes"]


def token_from(links):
    import re

    return re.search(r"#t=([\w-]+)", links[-1]).group(1)


def test_caller_and_rep_talk_through_the_relay(app):
    client, links, server = app
    with client.websocket_connect("/ws") as caller:
        caller.send_json({"type": "handoff_request"})
        assert recv_until(caller, "handoff_ringing")["wait_s"] == handoff.RING_TIMEOUT_S
        token = token_from(links)
        with client.websocket_connect("/ws/rep") as rep:
            rep.send_json({"type": "join", "token": token})
            assert recv_until(rep, "briefing")["call_id"]
            rep.send_json({"type": "answer"})
            assert recv_until(rep, "live")
            assert recv_until(caller, "handoff_live")
            caller.send_bytes(b"\x01\x02" * 320)          # caller's voice reaches the rep...
            assert recv_bytes(rep) == b"\x01\x02" * 320
            rep.send_bytes(b"\x03\x04" * 320)             # ...and the rep's reaches the caller
            assert recv_bytes(caller) == b"\x03\x04" * 320
            rep.send_json({"type": "end"})
            assert recv_until(rep, "ended")["reason"] == "rep ended"
        result = recv_until(caller, "handoff_result")
        assert result["status"] == "completed"
        assert not server._desk.busy()
        # the link was single-use
        with client.websocket_connect("/ws/rep") as late:
            late.send_json({"type": "join", "token": token})
            assert recv_until(late, "invalid")


def test_second_caller_gets_busy_while_the_rep_is_ringing(app):
    client, links, server = app
    with client.websocket_connect("/ws") as first, client.websocket_connect("/ws") as second:
        first.send_json({"type": "handoff_request"})
        recv_until(first, "handoff_ringing")
        second.send_json({"type": "handoff_request"})
        assert recv_until(second, "handoff_result")["status"] == "busy"
        first.send_json({"type": "handoff_end"})
        assert recv_until(first, "handoff_result")["status"] == "caller ended"


def test_summary_notes_the_handoff():
    import server

    call = NS(handoff={"status": "completed", "duration_s": 75})
    summary = {}
    server._add_handoff(summary, call)
    assert summary["handoff"] == "yes, spoke for 75 s"
    from notify.text import format_summary

    text = format_summary({"started_at": "2026-11-28T10:00:00", "turns": 1, "narrative_summary": "x", **summary})
    assert "Handed to the support team: yes, spoke for 75 s" in text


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
    first = handoff.briefing(s, "https://demo.example/rep.html#t=x", summary_pending=True)
    assert "on its way" in first and "Last exchanges" in first and "What was asked" not in first
    full = handoff.briefing(s, "https://demo.example/rep.html#t=x", SUMMARY)
    for part in ("What was asked", "What compensation do I get? → ₹7,600 under DGCA rules", "Unresolved",
                 "Next steps", "Help rebook the passenger", "Sentiment</b>: frustrated → calmer", "#t=x"):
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
