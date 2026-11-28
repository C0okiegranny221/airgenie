"""Regression tests for bugs fixed on 2026-11-28."""
import queue
import threading
import types

from agent import caller_details, language
from rag.retriever import build_query
from voice import tts


def test_retrieval_query_includes_fare_product():
    q = build_query("what is my allowance", None, {"route_type": "domestic", "product": "stretch", "pnr": "K7Q2PX"})
    assert "stretch" in q and "domestic" in q and "K7Q2PX" not in q


def test_asking_for_an_agent_is_not_a_payment_mode():
    assert "payment_mode" not in caller_details.extract("Can you connect me to an agent please?")
    assert caller_details.extract("I booked through a travel agent")["payment_mode"] == "travel_agent"
    assert caller_details.extract("I paid via MakeMyTrip")["payment_mode"] == "travel_agent"


def test_male_is_not_a_foreign_place():
    assert "route_type" not in caller_details.extract("I am a male passenger travelling alone")
    assert caller_details.extract("flying to the Maldives")["route_type"] == "international"


def test_english_with_minutes_stays_english():
    assert language.detect("Hi, my flight is delayed by 30 minute, do I get to eat something?") == "english"
    assert language.detect("Meri flight do ghante late hai, kya mujhe khana milega?") == "hinglish"


def test_tts_reads_indian_grouped_numbers():
    assert "100000 rupees" in tts.normalize("₹1,00,000")
    assert "10000 rupees" in tts.normalize("Rs 10,000")


def test_stt_keeps_one_word_answers(monkeypatch):
    from voice import stt

    fake = types.SimpleNamespace(transcribe=lambda *a, **k: {"text": " Refund."})
    monkeypatch.setitem(__import__("sys").modules, "mlx_whisper", fake)
    assert stt._transcribe_english(None) == "Refund."
    fake.transcribe = lambda *a, **k: {"text": " IndiGo, 6E, PNR, DGCA."}
    assert stt._transcribe_english(None) == ""


def test_speaker_survives_tts_failure(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace())
    from voice import audio_io

    def synth(text):
        if text == "bad":
            raise RuntimeError("boom")
        return text

    monkeypatch.setattr(audio_io.tts, "synthesize", synth)
    played = []
    player = types.SimpleNamespace(play=played.append, wait_done=lambda: None)
    speaker = audio_io.Speaker(player)
    for t in ("one", "bad", "two"):
        speaker.say(t)
    done = threading.Event()
    threading.Thread(target=lambda: (speaker.wait_done(), done.set()), daemon=True).start()
    assert done.wait(5), "wait_done() hung after a TTS failure"
    assert played == ["one", "two"]


def test_whatsapp_cap_blocks_sends_without_calling_twilio(tmp_path, monkeypatch):
    from notify import whatsapp

    monkeypatch.setattr(whatsapp, "_COUNTER", tmp_path / "sent.json")
    for k, v in {"TWILIO_ACCOUNT_SID": "AC1", "TWILIO_AUTH_TOKEN": "t", "WHATSAPP_TO": "+910000000000",
                 "WHATSAPP_MAX_SENDS": "2"}.items():
        monkeypatch.setenv(k, v)
    calls = []

    class Resp:
        status_code = 201
        def json(self): return {"sid": "SM1"}

    monkeypatch.setattr(whatsapp.httpx, "post", lambda *a, **k: calls.append(1) or Resp())
    summary = {"started_at": "2026-11-28T10:00:00", "turns": 1, "narrative_summary": "x"}
    assert [whatsapp.send_summary(summary)["sent"] for _ in range(3)] == [True, True, False]
    assert len(calls) == 2 and whatsapp.sent_count() == 2


def test_telegram_html_escapes_content_and_routing(monkeypatch):
    import notify
    from notify.text import format_summary

    s = {"started_at": "2026-11-28T10:00:00", "turns": 1, "narrative_summary": "Fee <₹900> & tax",
         "qa": [{"question": "a<b", "answer_given": "x"}]}
    html_text = format_summary(s, "html")
    assert "&lt;₹900&gt; &amp; tax" in html_text and "<b>AirGenie call summary</b>" in html_text
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "WHATSAPP_TO"):
        monkeypatch.delenv(k, raising=False)
    assert notify.channel() is None
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t"); monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC"); monkeypatch.setenv("TWILIO_AUTH_TOKEN", "x"); monkeypatch.setenv("WHATSAPP_TO", "+91")
    assert notify.channel() == "telegram"
