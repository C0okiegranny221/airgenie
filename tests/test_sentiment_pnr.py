"""Sentiment escalation and PNR capture: scoring, the session's sticky escalation, and what the server sends."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from agent import sentiment


@pytest.mark.parametrize("text, expected", [
    ("This is useless, I've been waiting for hours", 2),
    ("Kya bakwas service hai, mera paisa wapas karo", 2),
    ("मैं बहुत परेशान हूँ, यह बकवास है", 2),
    ("I will file a complaint in consumer court", 2),
    ("How many times do I have to tell you my PNR?", 1),
    ("Main kitni baar bataun, koi madad nahi kar raha", 1),
    ("मैं कितनी बार बताऊँ?", 1),
    ("I'm stranded at Delhi airport!!", 1),
    # calm, including words that only look angry
    ("How much cabin baggage can I take?", 0),
    ("Meri flight late hai, mujhe kya milega?", 0),
    ("Can I cancel my booking for free?", 0),
    ("Hello, I have a question about a refund", 0),
])
def test_mood_score(text, expected):
    assert sentiment.score(text) == expected


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    from agent.session import CallSession

    return CallSession()


def test_one_angry_turn_escalates_and_tags_only_that_turn(session):
    session.note_details("This is useless!")
    assert session.escalated and session.mood_score == 2
    session.add_user_turn("This is useless!", [])
    assert "<caller_mood>upset</caller_mood>" in session.api_messages[-1]["content"]
    session.note_details("Okay, what is the baggage limit?")
    session.add_user_turn("Okay, what is the baggage limit?", [])
    assert "<caller_mood>" not in session.api_messages[-1]["content"]   # no empathy line on a calm turn
    assert session.escalated                                             # but the call stays flagged


def test_two_frustrated_turns_escalate(session):
    session.note_details("How many times do I have to say it")
    assert not session.escalated
    session.note_details("What is the refund rule?")
    session.note_details("I already told you my last name")
    assert session.escalated and session.upset_turns == 2


def test_greeting_asks_for_the_pnr():
    from agent.prompts import GREETING

    assert "PNR and last name" in GREETING and "पी एन आर" in GREETING


# ---------- what the server sends ----------

class FakeCall:
    """server.Call's methods on a stub socket."""

    def __init__(self, session):
        import server

        self.sent = []
        self.session, self.department = session, "refunds"
        self.handoff_offered, self.escalation_sent, self.shown_pnrs = False, False, set()
        for name in ("show_bookings", "maybe_escalate"):
            setattr(self, name, getattr(server.Call, name).__get__(self))

    async def send(self, kind, **payload):
        self.sent.append({"type": kind, **payload})


def test_booking_is_shown_once(session):
    from rag.tools import get_booking

    out = get_booking("M4D8RT", "Sharma")
    record = {"tool_calls": [{"name": "get_booking", "output": out}, {"name": "get_booking", "output": out},
                             {"name": "get_booking", "output": {"found": False}}]}
    call = FakeCall(session)
    asyncio.run(call.show_bookings(record))
    asyncio.run(call.show_bookings(record))
    assert len(call.sent) == 1
    card = call.sent[0]
    assert card["type"] == "booking" and card["pnr"] == "M4D8RT" and "Arjun Sharma" in card["passengers"]
    assert card["flights"][0]["flight_no"] == "6E 0617" and card["flights"][0]["status"] == "delayed"


def test_escalation_offers_a_person_once(session, monkeypatch):
    import server

    monkeypatch.setattr(server.handoff, "enabled", lambda: True)
    call = FakeCall(session)
    asyncio.run(call.maybe_escalate())
    assert call.sent == []                                   # calm call: nothing
    session.note_details("This is pathetic")
    asyncio.run(call.maybe_escalate())
    asyncio.run(call.maybe_escalate())
    assert [m["type"] for m in call.sent] == ["handoff_offer"] and call.sent[0]["reason"] == "upset"
