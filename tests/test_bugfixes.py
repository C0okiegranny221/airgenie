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


def test_junk_transcripts_count_as_no_speech():
    from voice.stt import clean

    for junk in ["nan", "NaN.", " None ", "...", "?!", ""]:
        assert clean(junk) == ""
    assert clean(" Meri flight late hai ") == "Meri flight late hai"
    assert clean("नमस्ते") == "नमस्ते"
    assert clean("Nancy here") == "Nancy here"


def test_tags_are_never_spoken_even_when_split_across_pieces():
    from agent.pipeline import strip_tags

    pieces = ["<caller_mo", "de>normal</caller_mode>\nफ़्लाइट का स्टे", "टस लेट है।"]
    assert "".join(strip_tags(iter(pieces))) == "\nफ़्लाइट का स्टेटस लेट है।"
    assert "".join(strip_tags(iter(["15 < 20 kg, ", "fine."]))) == "15 < 20 kg, fine."   # not a tag: kept


def test_console_frames_arrive_in_order_from_any_thread():
    import asyncio
    import threading

    from ops.console import Agent

    class SlowSocket:
        def __init__(self):
            self.got = []

        async def send_text(self, text):
            await asyncio.sleep(0.001 * (len(self.got) % 3))   # uneven send times
            self.got.append(text)

    async def main():
        ws = SlowSocket()
        agent = Agent(ws, "test")
        for i in range(20):
            agent.post(str(i))
        t = threading.Thread(target=lambda: [agent.post(str(i)) for i in range(20, 40)])
        t.start(); t.join()
        while len(ws.got) < 40:
            await asyncio.sleep(0.01)
        agent.close()
        return ws.got

    assert asyncio.run(main()) == [str(i) for i in range(40)]


def test_tag_split_inside_its_content_is_still_dropped():
    from agent.pipeline import strip_tags

    assert "".join(strip_tags(iter(["<caller_mode>norm", "al</caller_mode>जी हाँ।"]))) == "जी हाँ।"


def test_contact_details_are_never_spoken():
    from agent.pipeline import CONTACT_RE, redact_contacts

    reply = ("You can reach IndiGo customer support by calling their call centre at 0124-4973838 or 0124-6173838, "
             "or by emailing customer.experience@goindigo.in. Toll-free 1800 180 3838, mobile +91 9910383838.")
    for size in (1, 3, 7, 50, 1000):   # however the stream is chunked
        spoken = "".join(redact_contacts(iter([reply[i:i + size] for i in range(0, len(reply), size)])))
        assert not any(x in spoken for x in ("4973838", "6173838", "@", "goindigo", "3838", "9910")), (size, spoken)
        assert spoken.startswith("You can reach IndiGo customer support")
    keep = "PNR M4D8RT, flight 6E 2341, ₹1,00,000, 15 kg at 10:45 on 2026-10-16, refund of 3200 rupees in 7 days."
    assert CONTACT_RE.sub("[X]", keep) == keep
    assert "".join(redact_contacts(iter([keep[i:i + 4] for i in range(0, len(keep), 4)]))) == keep


def test_passages_reach_the_model_without_contact_details(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS

    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    from agent.session import CallSession

    s = CallSession()
    chunk = NS(chunk_id="c1", title="CoC", section="Contact", page=1, doc_id="coc", score=1.0,
               text="Call 0124-4973838 or write to customer.experience@goindigo.in within 30 days.")
    s.add_user_turn("customer support?", [chunk])
    msg = s.api_messages[-1]["content"]
    assert "4973838" not in msg and "@" not in msg and "within 30 days" in msg
