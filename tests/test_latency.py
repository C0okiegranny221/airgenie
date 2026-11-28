"""Latency changes: booking prefetch before the LLM, and pruning old passages from the history."""
from types import SimpleNamespace as NS

import pytest

from agent import pipeline
from agent.session import KEEP_PASSAGE_TURNS, PRUNED, CallSession
from rag.tools import find_booking_in_speech


@pytest.mark.parametrize("text,expected", [
    ("My PNR is P5V1CJ, last name Das.", ("P5V1CJ", "Das")),
    ("Mera PNR M4D 8 RT hai, naam sharma", ("M4D8RT", "Sharma")),
    ("pnr is m four d eight r t, surname Sharma", ("M4D8RT", "Sharma")),
    ("PNR Z9F3LW", None),                              # no last name: never look it up
    ("my pnr is K7Q2PX and my name is Riya", None),    # first name only
    ("PNR P5V1CJ, last name Mehta", None),            # name from a different booking
])
def test_find_booking_in_speech(text, expected):
    assert find_booking_in_speech([text]) == expected


def test_last_name_may_come_in_a_later_turn():
    assert find_booking_in_speech(["My PNR is Z9F3LW", "It's Qureshi"]) == ("Z9F3LW", "Qureshi")


def chunk(i):
    return NS(chunk_id=f"c{i}", title="Doc", section=f"S{i}", page=1, text=f"passage {i}", doc_id="d", score=1.0)


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    return CallSession()


def test_old_passages_are_pruned_and_become_sendable_again(session):
    for turn in range(KEEP_PASSAGE_TURNS + 1):
        session.add_user_turn(f"q{turn}", [chunk(turn)])
        session.finalize_turn("a")
        session.add_message({"role": "assistant", "content": "a"})
    first = session.api_messages[0]["content"]
    assert PRUNED in first and "passage 0" not in first and "<caller_said>q0</caller_said>" in first
    assert "passage 1" in session.api_messages[2]["content"]          # recent turns keep their passages
    assert "c0" not in session.sent_chunk_ids
    session.add_user_turn("again", [chunk(0)])                        # retrieved again -> sent again
    assert "passage 0" in session.api_messages[-1]["content"]


class FakeAgent:
    def __init__(self):
        self.last_turn = NS(tool_calls=[], latency_ms={}, text="ok", usage={}, stop_reason="stop", model="m", fallbacks=[])

    def respond(self, session):
        self.seen = session.api_messages[-1]["content"]
        yield "ok"


def test_booking_is_prefetched_into_the_turn(session, monkeypatch):
    monkeypatch.setattr(pipeline, "retrieve", lambda *a, **k: NS(chunks=[], timings_ms={}))
    agent = FakeAgent()
    list(pipeline.run_turn(session, agent, "My PNR is P5V1CJ, last name Das. What do I get?"))
    assert "<booking_lookup>" in agent.seen and '"found":true' in agent.seen
    assert session.caller_details["route_type"] == "domestic"         # booking facts feed retrieval
    record = pipeline.complete_turn(session, agent)
    assert [c["name"] for c in record["tool_calls"]] == ["get_booking"] and record["tool_calls"][0]["prefetched"]
    list(pipeline.run_turn(session, agent, "And the refund?"))       # same PNR is not looked up twice
    assert "<booking_lookup>" not in agent.seen
