"""Extra call languages picked on the page (agent/languages.py): Spanish, French, Italian, Brazilian Portuguese."""
import json
from types import SimpleNamespace as NS

import numpy as np
import pytest

import handoff
from agent import fillers, languages, prompts
from agent.end_detection import is_goodbye
from rag.tools import find_booking_in_speech

EXTRA = list(languages.EXTRA)


def test_every_language_has_every_fixed_line():
    for lang, spec in languages.EXTRA.items():
        assert spec.greeting and spec.farewell and spec.error
        for topic, by_lang in fillers.LINES.items():
            assert by_lang[lang], (lang, topic)
        for kind, by_lang in handoff.LINES.items():
            assert by_lang[lang], (lang, kind)


def test_the_error_line_still_offers_a_person():
    # handoff.OFFER_RE must match the apology, so the "Talk to a person" button appears after a model failure
    for lang in EXTRA:
        assert handoff.OFFER_RE.search(prompts.error_line(lang)), lang


def test_greeting_farewell_and_prompt_rule():
    assert prompts.greeting() == prompts.GREETING
    assert prompts.greeting("spanish").startswith("Hola")
    assert prompts.farewell("italian").endswith("Arrivederci.")
    assert prompts.farewell("hinglish") == prompts.FAREWELL_HINDI
    assert '"spanish", "french", "italian" or "portuguese"' in prompts.system_prompt()


def test_picked_language_is_fixed_for_the_call(tmp_path, monkeypatch):
    from agent.session import CallSession

    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    s = CallSession()
    s.set_language("french")
    assert s.decide_language("my flight is late, what do I get") == "french"
    assert s.decide_language("meri flight late hai kya milega") == "french"
    assert s.turn_language == "french"
    s.add_user_turn("Mon vol est en retard", [])
    assert "<caller_language>french</caller_language>" in s.api_messages[-1]["content"]


def test_english_and_hindi_are_still_guessed(tmp_path, monkeypatch):
    from agent.session import CallSession

    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    s = CallSession()
    assert s.decide_language("meri flight late hai kya milega") == "hinglish"


def test_voice_is_picked_by_language_not_script(monkeypatch):
    from voice import tts

    seen = []
    monkeypatch.setattr(tts, "_synthesize_extra", lambda text, language, speed, voice=None: seen.append((text, language, speed)) or np.zeros(1))
    tts.synthesize("Hola, ¿qué tal?", speed=0.85, language="spanish")
    assert seen == [("Hola, ¿qué tal?", "spanish", 0.85)]


def test_spoken_form_for_extra_languages():
    from voice.tts import normalize_extra

    assert normalize_extra("Cuesta ₹900 y pesa 15 kg.", "spanish") == "Cuesta 900 rupias y pesa 15 kilos."
    assert normalize_extra("**Votre** PNR, 10,000 roupies", "french") == "Votre P N R, 10000 roupies"
    assert normalize_extra("Rs 1500 e 50%", "portuguese") == "1500 rúpias e 50 por cento"


def test_speech_recognition_forces_the_language(monkeypatch):
    from voice import stt

    seen = []
    monkeypatch.setattr(stt, "_transcribe_forced", lambda audio, code: seen.append(code) or "Bonjour")
    monkeypatch.setattr(stt, "_transcribe_hinglish", lambda audio: pytest.fail("Hinglish model used"))
    audio = (np.random.default_rng(0).standard_normal(16000) * 0.1).astype(np.float32)
    assert stt.transcribe(audio, language="french") == "Bonjour"
    assert seen == ["fr"]


def test_search_is_vector_only_for_extra_languages(monkeypatch):
    from rag import retriever

    kinds = []
    monkeypatch.setattr(retriever, "_table", lambda: NS(search=lambda q, query_type: kinds.append(query_type)))
    monkeypatch.setattr(retriever, "embed_query", lambda q: np.zeros(4))
    monkeypatch.setattr(retriever, "_rows", lambda *a: [])
    retriever.retrieve("¿Cuánto equipaje puedo llevar?", language="spanish")
    assert kinds == ["vector"]
    kinds.clear()
    retriever.retrieve("how much baggage can I carry", language="english", rerank=False)
    assert kinds == ["vector", "fts"]


@pytest.mark.parametrize("text,expected", [
    # language_eval transcripts (Whisper-turbo, synthetic audio)
    ("Mi PNR es K7Q2PX, apellido Meta.", ("K7Q2PX", "Mehta")),
    ("Il mio PNR è Z-9-S-3-L-W, cognome Qureshi.", ("Z9F3LW", "Qureshi")),  # one off + last name
    ("Il mio PNR è P5V1C, I lunga, cognome DAS.", ("P5V1CJ", "Das")),
    ("Meu PNREZ, 9, F, 3, L, W, sobrenome Cureci.", ("Z9F3LW", "Qureshi")),
    ("Meu PMRT, 2, H, 6, N, B, sobrenome Ier.", ("T2H6NB", "Iyer")),
    ("Mi PNR es K, siete, Q, dos, P, X, apellido Mehta", ("K7Q2PX", "Mehta")),  # digit words
    ("Mon PNR est M, quatre, D, huit, R, T, nom de famille Sharma", ("M4D8RT", "Sharma")),
    # no booking: the last name doesn't confirm a one-off PNR, or there is no last name
    ("Mi PNR es K7Q2PZ, apellido Das.", None),
    ("Mon PNR était 2H6NB, nom de famille.", None),
    ("Mi PNR es P5B Chica 1CJ, apellido DAS.", None),  # two symbols off
    # English and Hinglish as before
    ("my PNR is M4D 8RT last name Sharma", ("M4D8RT", "Sharma")),
    ("meri flight kal hai aur PNR K7Q2PX hai", None),
])
def test_pnr_in_extra_languages(text, expected):
    assert find_booking_in_speech([text]) == expected


def test_goodbye_and_asking_for_a_person():
    for text in ("Eso es todo, gracias. Adiós.", "Merci, au revoir", "Grazie, arrivederci", "Obrigado, tchau"):
        assert is_goodbye(text), text
    assert not is_goodbye("Adiós, pero ¿cuánto cuesta el equipaje?")
    for text in ("Quiero hablar con una persona", "Je voudrais parler à quelqu'un", "Posso parlare con un operatore?",
                 "Quero falar com um atendente"):
        assert handoff.ASK_RE.search(text), text


def test_call_starts_in_the_picked_language(monkeypatch):
    import server

    spoken = []
    monkeypatch.setattr(server, "_unavailable", lambda: None)
    monkeypatch.setattr(server, "_cache", {"greeting": [], "greeting:slow": []})
    monkeypatch.setattr(server, "_line_text", {})
    monkeypatch.setattr(server, "_prepared", set())
    monkeypatch.setattr(server, "_speak", lambda text, speed=1.0, voices=None, language=None:
                        spoken.append((text, language)) or [(text, b"")])
    monkeypatch.setattr(server.stt, "warm_language", lambda lang: None)
    monkeypatch.setattr(server.Call, "track", lambda self, last_caller="": _noop())
    from fastapi.testclient import TestClient

    with TestClient(server.app).websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "language": "portuguese"})
        seen = {}
        while "turn_done" not in seen:
            m = ws.receive()
            if m.get("text"):
                d = json.loads(m["text"])
                seen[d["type"]] = d
    assert seen["ready"]["language"] == "portuguese"
    assert seen["delta"]["text"] == languages.EXTRA["portuguese"].greeting
    assert (languages.EXTRA["portuguese"].greeting, "portuguese") in spoken
    assert all(lang == "portuguese" for _, lang in spoken)


def test_unknown_language_falls_back_to_the_usual_greeting(monkeypatch):
    import server

    monkeypatch.setattr(server, "_unavailable", lambda: None)
    monkeypatch.setattr(server, "_cache", {"greeting": [], "greeting:slow": []})
    monkeypatch.setattr(server.Call, "track", lambda self, last_caller="": _noop())
    from fastapi.testclient import TestClient

    with TestClient(server.app).websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "language": "klingon"})
        while True:
            d = json.loads(ws.receive()["text"])
            if d["type"] == "delta":
                break
    assert d["text"] == prompts.GREETING


async def _noop():
    return None


# ---------- Phase 2: Indian languages ----------

INDIAN = list(languages.INDIAN)


@pytest.mark.parametrize("text,lang,expected", [
    # language_eval transcripts (IndicConformer, synthetic audio)
    ("ನನ್ನ ಪಿಎನ್ಆರ್ಜೆಡ್ ಒಂಬತ್ತು ಎಫ್ ಮೂರು ಎಲ್ಡಬ್ಲ್ಯೂ ಮನೆತನದ ಹೆಸರು ಖುರೇಶಿ", "kannada", ("Z9F3LW", "Qureshi")),
    ("എന്റെ പി എൻ ആർക്ക് ഏഴ് ക്യു രണ്ട് പി എക്സ് ആണ് കുടുംബ പേർ മേത്ത", "malayalam", ("K7Q2PX", "Mehta")),
    ("माझा पीएन आर के सात क्यू दोन पी एक्स आहे आडनाव मेहता", "marathi", ("K7Q2PX", "Mehta")),
    ("میرا پی این آر ہے ٹی دو ایچ چھ این بی آخری نام آئر", "urdu", ("T2H6NB", "Iyer")),
    # misheard twice ("ಫ್ರೀ ಕೆಕ್ಸ್" for P, X): no booking rather than a guess
    ("ನನ್ನ ಪಿ ಎನ್ ಆರ್ ಕೆ ಏಳು ಕ್ಯೂ ಎರಡು ಫ್ರೀ ಕೆಕ್ಸ್ ಮನೆತನದ ಹೆಸರು ಮೆಹ್ತಾ", "kannada", None),
    # the native-script reader only runs in that language's call
    ("माझा पीएन आर के सात क्यू दोन पी एक्स आहे आडनाव मेहता", None, None),
])
def test_pnr_in_indian_scripts(text, lang, expected):
    assert find_booking_in_speech([text], lang) == expected


def test_indian_languages_use_indic_conformer(monkeypatch):
    from voice import stt

    seen = []
    monkeypatch.setattr(stt, "_transcribe_conformer", lambda audio, code, decoder: seen.append((code, decoder)) or "ನಮಸ್ಕಾರ")
    monkeypatch.setattr(stt, "_transcribe_hinglish", lambda audio: pytest.fail("Hinglish model used"))
    audio = (np.random.default_rng(0).standard_normal(16000) * 0.1).astype(np.float32)
    for lang in ("kannada", "gujarati", "urdu"):
        stt.transcribe(audio, language=lang)
    assert seen == [("kn", "rnnt"), ("gu", "ctc"), ("ur", "rnnt")]


def test_indian_voices_mms_and_urdu_hindi(monkeypatch):
    from voice import tts

    mms, hindi = [], []
    monkeypatch.setattr(tts, "_synthesize_mms", lambda text, language, speed: mms.append((language, speed)) or np.zeros(1))
    monkeypatch.setattr(tts, "_hindi", lambda: (lambda text, voice, speed: hindi.append(voice) or []))
    tts.synthesize("नमस्कार, मी एअरजीनी.", language="marathi", speed=0.85)  # Devanagari, but Marathi: not the Hindi voice
    tts.synthesize("आदाब, मैं एयरजीनी हूँ।", language="urdu")
    assert mms == [("marathi", 0.85)]
    assert hindi == [tts.CONFIG.tts_voice_hindi]


def test_mms_text_has_nothing_the_voice_would_drop():
    from voice.tts import normalize_mms

    out = normalize_mms("ನಿಮ್ಮ ಪಿ ಎನ್ ಆರ್ K7Q2PX. ಶುಲ್ಕ ₹900, 15 kg.", "kannada")
    assert not any(ch.isascii() and ch.isalnum() for ch in out), out
    assert "ರೂಪಾಯಿ" in out and "ಕಿಲೋ" in out and "ಕೆ ಏಳು ಕ್ಯೂ ಎರಡು ಪಿ ಎಕ್ಸ್" in out


def test_indian_button_names_and_handover_phrases():
    for lang in INDIAN:
        spec = languages.EXTRA[lang]
        assert handoff.OFFER_RE.search(spec.button), lang
        assert spec.button in prompts.system_prompt(), lang
    assert handoff.ASK_RE.search("ನನಗೆ ಏಜೆಂಟ್ ಜೊತೆ ಮಾತಾಡಬೇಕು")
    assert is_goodbye("ಧನ್ಯವಾದ, ಅಷ್ಟೇ") and is_goodbye("شکریہ خدا حافظ")


def test_indian_lines_are_in_their_own_script():
    # the MMS voices drop Latin letters and digits, so no fixed line may contain any
    for lang in INDIAN:
        spec = languages.EXTRA[lang]
        lines = [spec.greeting, spec.farewell, spec.error, *spec.handoff.values()]
        lines += [line for by_topic in spec.fillers.values() for line in by_topic]
        for line in lines:
            assert not any(ch.isascii() and ch.isalnum() for ch in line), (lang, line)


def test_search_policies_searches_in_english(monkeypatch):
    from rag import retriever, tools

    seen = []
    chunk = NS(title="Conditions of Carriage", section="Baggage", page=3, text="Call 0124-4973838 for help. 15 kg.")
    monkeypatch.setattr(retriever, "retrieve", lambda q, language=None: seen.append((q, language)) or NS(chunks=[chunk]))
    out, is_error = tools.run_tool("search_policies", {"question": "checked baggage allowance"})
    assert not is_error and seen == [("checked baggage allowance", "english")]
    assert "0124" not in out and "15 kg" in out


def test_urdu_script_is_never_spelled_out_by_the_hindi_voice(monkeypatch):
    from voice import tts

    said = []
    monkeypatch.setattr(tts, "_hindi", lambda: (lambda text, voice, speed: said.append(text) or []))
    tts.synthesize("आपकी फ़्लाइट اٹھارہ اکتوبر को है।", language="urdu")
    tts.synthesize("اٹھارہ اکتوبر", language="urdu")  # nothing left to say: silence, no call to the voice
    assert len(said) == 1 and "ا" not in said[0] and "फ़्लाइट" in said[0]


# ---------- the operations console with other languages ----------

@pytest.mark.parametrize("text,department", [
    ("¿Cuánto equipaje facturado puedo llevar?", "baggage"),
    ("Je voudrais un remboursement", "refunds"),
    ("Preciso de uma cadeira de rodas", "special_assistance"),
    ("ನನ್ನ ರೀಫಂಡ್ ಯಾವಾಗ ಬರುತ್ತದೆ", "refunds"),
    ("मी किती चेक इन सामान नेऊ शकतो", "baggage"),
    ("میں کتنا چیک ان سامان لے جا سکتا ہوں", "baggage"),
    ("ನಮಸ್ಕಾರ, ಹೇಗಿದ್ದೀರಾ", "booking_changes"),  # no topic: the general desk
])
def test_routing_understands_other_languages(text, department):
    from ops import departments

    assert departments.route([{"user_text": text, "tool_calls": []}])[0] == department


def test_speakers_on_duty_count_only_that_department_and_language():
    from ops.console import Hub

    hub = Hub()
    hub.agents = [NS(on_duty={"refunds"}, languages={"kannada"}), NS(on_duty={"baggage"}, languages={"kannada"}),
                  NS(on_duty={"refunds"}, languages=set())]
    assert hub.speakers("refunds", "kannada") == 1
    assert hub.speakers("refunds", "tamil") is None and hub.speakers("refunds", "hinglish") is None  # everyone
    assert hub.speakers("refunds", "spanish") == 0


def test_handover_summary_translates_only_extra_language_calls(tmp_path, monkeypatch):
    from agent import summary
    from agent.session import CallSession

    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    schemas = []
    monkeypatch.setattr(summary.structured, "parse", lambda system, user, schema, effort: schemas.append(schema) or NS(output=None))
    for lang in ("kannada", None):
        s = CallSession()
        if lang:
            s.set_language(lang)
        s.turns.append({"turn": 1, "user_text": "ನನ್ನ ರೀಫಂಡ್", "assistant_text": "ಒಂದು ಕ್ಷಣ", "tool_calls": []})
        summary.summarise_so_far(s)
    assert schemas == [summary.TranslatedHandoffBrief, summary.HandoffBrief]  # one request either way


def test_briefing_carries_the_english_conversation():
    data = handoff.summary_data({"narrative_summary": "Asked about a refund.", "qa": [], "unresolved": [],
                                 "follow_up_actions": [], "caller_sentiment": "neutral",
                                 "turns_in_english": [{"caller": "When does my refund come?", "airgenie": "One moment."}]})
    assert data["in_english"] == [{"caller": "When does my refund come?", "airgenie": "One moment."}]
    assert handoff.summary_data({"narrative_summary": "x"})["in_english"] == []


def test_console_agent_languages_reach_the_hub(monkeypatch):
    import server
    from ops import console

    monkeypatch.setenv("CONSOLE_KEY", "k-test")
    handoff.console_key.cache_clear()
    hub = console.Hub()
    monkeypatch.setattr(server, "_hub", hub)
    from fastapi.testclient import TestClient

    try:
        with TestClient(server.app).websocket_connect("/ws/console") as c:
            c.send_json({"type": "hello", "key": "k-test", "name": "Asha", "languages": ["kannada", "klingon"]})
            assert json.loads(c.receive_text())["type"] == "snapshot"
            (agent,) = hub.agents
            assert agent.languages == {"kannada"}
            c.send_json({"type": "languages", "languages": ["urdu", "marathi"]})
            while json.loads(c.receive_text())["type"] != "agents":
                pass
            assert agent.languages == {"urdu", "marathi"}
    finally:
        handoff.console_key.cache_clear()


# ---------- reaching a person by voice in any language (connect_to_person) ----------

def test_connect_to_person_tool_sets_the_request(tmp_path, monkeypatch):
    from agent.session import CallSession
    from rag.tools import run_tool

    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    s = CallSession()
    out, err = run_tool("connect_to_person", {"connect_now": False, "reason": "date change"}, s)
    assert not err and s.person_request == "offer" and json.loads(out)["button_shown"]
    run_tool("connect_to_person", {"connect_now": True, "reason": "asked for an agent"}, s)
    assert s.person_request == "connect"
    run_tool("connect_to_person", {"connect_now": False, "reason": "x"}, s)
    assert s.person_request == "connect"  # an offer later in the same turn doesn't cancel the request


def _fake_call(session):
    import server

    sent, rang = [], []

    class FakeCall:
        handoff_offered, transfer, department = False, None, "booking_changes"

        async def send(self, kind, **payload):
            sent.append((kind, payload))

        async def request_handoff(self):
            rang.append(True)
    c = FakeCall()
    c.session = session
    return c, sent, rang, server.Call.maybe_offer_handoff


def test_caller_asking_by_voice_in_kannada_rings_the_team(tmp_path, monkeypatch):
    import asyncio
    from agent.session import CallSession

    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    s = CallSession(); s.set_language("kannada")
    s.person_request = "connect"  # the model called connect_to_person(connect_now=true)
    call, sent, rang, offer = _fake_call(s)
    # wording no pattern knows: only the tool call tells the server
    asyncio.run(offer(call, "ಯಾರಾದರೂ ಮನುಷ್ಯರ ಜೊತೆ ಮಾತಾಡಿಸಿ", "ಖಂಡಿತ, ಈಗಲೇ ಸಂಪರ್ಕಿಸುತ್ತೇನೆ."))
    assert [k for k, _ in sent] == ["handoff_offer"] and sent[0][1]["voice"] is True
    assert rang == [True] and s.person_request is None


def test_offer_shows_the_button_without_ringing(tmp_path, monkeypatch):
    import asyncio
    from agent.session import CallSession

    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    s = CallSession(); s.set_language("malayalam")
    s.person_request = "offer"
    call, sent, rang, offer = _fake_call(s)
    asyncio.run(offer(call, "ഫ്ലൈറ്റ് തീയതി മാറ്റണം", "സ്ക്രീനിൽ ഇപ്പോൾ ഒരു ബട്ടൺ ഉണ്ട്."))
    assert [k for k, _ in sent] == ["handoff_offer"] and not rang
    sent.clear()
    asyncio.run(offer(call, "ശരി", "ശരി."))  # no request this turn: nothing new
    assert not sent and not rang


def test_prompt_tells_the_model_to_use_the_tool():
    from agent.prompts import system_prompt

    p = system_prompt()
    assert "connect_to_person with connect_now true" in p and "Never \\\nmention the button" not in p
    assert "Never" in p and "without calling the tool" in p


def test_male_mms_voice_speaks_of_itself_as_a_man():
    """The MMS voices are all male, so AirGenie's Marathi, Gujarati and Punjabi lines and prompt use masculine forms."""
    from agent.prompts import system_prompt

    feminine = {"marathi": ["शकते", "बघते", "तपासते", "जोडते"], "gujarati": ["રહી છું"], "punjabi": ["ਰਹੀ ਹਾਂ", "ਦੀ ਹਾਂ"]}
    for lang, forms in feminine.items():
        L = languages.EXTRA[lang]
        text = json.dumps([L.greeting, L.farewell, L.error, L.fillers, L.handoff], ensure_ascii=False)
        assert not [f for f in forms if f in text], lang
    assert "masculine forms for yourself, to match the male voice" in system_prompt()


def test_long_turn_keeps_its_end_and_every_turn_is_logged(tmp_path, monkeypatch):
    """A noisy-room turn starts on room sound; the caller's words come last, so the server keeps the end."""
    import asyncio
    import server
    from agent.session import CallSession

    monkeypatch.setattr("agent.session.CONFIG", NS(calls_dir=tmp_path))
    rate = server.CONFIG.mic_rate
    audio = np.zeros(40 * rate, dtype="<i2"); audio[-rate:] = 1000   # 40 s: noise, then the words in the last second
    got, logs, sent, turns = [], [], [], []
    monkeypatch.setattr(server, "speech_seconds", lambda a, r: 1.0 if a[-rate:].any() else 0.0)
    monkeypatch.setattr(server.stt, "transcribe", lambda a, language=None: got.append(a) or "hola")
    monkeypatch.setattr(server, "log", logs.append)

    class FakeCall:
        async def send(self, kind, **payload): sent.append(kind)
        async def turn(self, text, t_input, stt_ms=None): turns.append(text)
    c = FakeCall(); c.session = CallSession()
    asyncio.run(server.Call.utterance(c, audio.tobytes()))
    assert len(got[0]) == server.MAX_AUDIO_S * rate and got[0][-rate:].any() and turns == ["hola"]
    assert "audio in: 40.0 s (kept the last 30 s), speech 1.0 s, 4 chars" in logs[-1]
    asyncio.run(server.Call.utterance(c, np.zeros(2 * rate, dtype="<i2").tobytes()))
    assert "dropped: no speech found" in logs[-1] and sent[-2:] == ["nospeech", "status"]
