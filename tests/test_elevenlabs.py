"""ElevenLabs TTS (voice/elevenlabs.py): offline, the HTTP client is faked."""
import numpy as np
import pytest

from voice import elevenlabs as el
from voice import tts


class FakeResponse:
    def __init__(self, status, content=b"", text=""):
        self.status_code, self.content, self.text = status, content, text


class FakeClient:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def post(self, url, params=None, json=None):
        self.calls.append((url, params, json))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def eleven(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    monkeypatch.delenv("TTS", raising=False)
    monkeypatch.setattr(el, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(el, "FORCED", "")
    monkeypatch.setattr(el, "_refused", set())
    monkeypatch.setattr(el, "_state", {"paused_until": 0.0, "off": None, "chars": 0, "requests": 0,
                                       "cache_hits": 0, "fallbacks": 0, "logged_chars": 0})

    def use(*responses):
        client = FakeClient(*responses)
        monkeypatch.setattr(el, "_client", client)
        return client
    return use


PCM = (np.ones(2400) * 1000).astype("<i2").tobytes()   # 0.1 s at 24 kHz
LEAD, TRAIL = int(el.LEAD_S * 24000), int(el.TRAIL_S * 24000)
PADDED = LEAD + 2400 + TRAIL                             # every clip gets the same silence before and after


def test_off_without_a_key(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "")
    assert not el.enabled() and el.synthesize("Hello.") is None and el.describe().startswith("local")


def test_speaks_then_serves_the_same_line_from_disk(eleven):
    client = eleven(FakeResponse(200, PCM))
    a = el.synthesize("Hola, soy AirGenie.", language="spanish")
    assert len(a) == PADDED and not a[:LEAD].any() and abs(a[LEAD] - 1000 / 32768) < 1e-6 and not a[-TRAIL:].any()
    url, params, body = client.calls[0]
    assert url == f"/text-to-speech/{el.VOICES['female']}" and params == {"output_format": "pcm_24000"}
    assert body["model_id"] == "eleven_flash_v2_5" and body["language_code"] == "es" and body["voice_settings"] == {**el.VOICE_SETTINGS[el.FLASH], "speed": el.BASE_SPEED} and body["seed"] == el.SEED
    assert body["apply_text_normalization"] == "on"
    b = el.synthesize("Hola, soy AirGenie.", language="spanish")    # restart-proof: from the file, no request
    assert len(client.calls) == 1 and np.array_equal(a, b) and el.stats()["cache_hits"] == 1
    assert el.stats()["chars"] == len("Hola, soy AirGenie.")


def test_voice_gender_follows_the_local_voice():
    assert el.gender(None, None, None) == "female"                  # AirGenie
    assert el.gender(None, None, "marathi") == "male"               # MMS languages are male (masculine prompt forms)
    assert el.gender("em_alex", None, "spanish") == "male"          # custom agent's male voice
    assert el.gender(None, ("am_michael", "hm_omega"), None) == "male"
    assert el.gender("hf_alpha", None, "urdu") == "female"


def test_text_preparation():
    text, code = el.prepare("Your PNR is M4D8RT, see https://x.io **now**. Fee ₹1,500.", None, True)
    assert "M 4 D, 8 R T" in text and "the IndiGo website" in text and "*" not in text and "1500" in text and code == "hi"
    text, code = el.prepare("मैं देखता हूँ।", None, True)
    assert text == "मैं देखती हूँ।" and code == "hi"                  # the feminine safety net stays
    assert el.prepare("मैं देखता हूँ।", None, False)[0] == "मैं देखता हूँ।"
    text, code = el.prepare("आपकी फ़्लाइट اٹھارہ को है।", "urdu", True)
    assert "ا" not in text and code == "hi"                          # Urdu here is Devanagari Hindustani
    assert el.prepare("ನಮಸ್ಕಾರ", "kannada", False)[1] == "kn"
    assert el.prepare("नमस्कार, मी एअरजीनी बोलतो.", "marathi", False)[1] == "mr"   # Devanagari, but Marathi
    assert el.prepare("ਸਤ ਸ੍ਰੀ ਅਕਾਲ। ਮੈਂ ਮਦਦ ਕਰ ਸਕਦਾ ਹਾਂ।", "punjabi", False)[1] == "pa"   # the danda isn't Hindi
    # AirGenie calls: one code per call, whatever the sentence's script (the greeting mixes both)
    assert el.prepare("Hi, how can I help?", None, True)[1] == "hi"
    assert el.prepare("Hi, how can I help?", "english", True)[1] == "en"
    assert el.prepare("Fine.", "hinglish", True)[1] == "hi"
    assert el.prepare("Hello। Fine.", None, True, airline=False)[1] is None      # custom agents: the script


def test_elderly_speed_is_the_normal_clip_slowed_locally(eleven):
    """No second request (or bill) for elderly mode: the normal clip, from the API or the disk cache, is stretched."""
    long_pcm = (np.sin(np.arange(24000) / 7) * 8000).astype("<i2").tobytes()     # 1 s
    client = eleven(FakeResponse(200, long_pcm))
    slow = el.synthesize("Hello there.", speed=0.8)
    normal = el.synthesize("Hello there.")
    assert len(client.calls) == 1 and client.calls[0][2]["voice_settings"]["speed"] == el.BASE_SPEED
    assert abs(len(normal) - (24000 + LEAD + TRAIL)) < 200 and abs(len(slow) / len(normal) - 1 / 0.8) < 0.05
    assert el.stats()["chars"] == len("Hello there.")


def test_stretch_keeps_the_pitch():
    rate = 24000
    tone = np.sin(2 * np.pi * 220 * np.arange(rate) / rate).astype(np.float32)
    slow = el.stretch(tone, 0.8, rate)
    freq = lambda a: np.argmax(np.abs(np.fft.rfft(a[2000:-2000]))) * rate / len(a[2000:-2000])
    assert abs(len(slow) / len(tone) - 1.25) < 0.05 and abs(freq(slow) - 220) < 3
    assert el.stretch(tone, 1.0, rate) is tone


def test_timeout_falls_back_and_pauses(eleven):
    client = eleven(TimeoutError("slow"))
    assert el.synthesize("Hello.") is None
    assert el.synthesize("Hello again.") is None and len(client.calls) == 1   # paused: no second wait
    assert el.stats()["fallbacks"] == 2


def test_out_of_credits_turns_it_off_for_the_run(eleven):
    client = eleven(FakeResponse(401, text='{"detail":{"status":"quota_exceeded"}}'))
    assert el.synthesize("Hello.") is None and not el.enabled() and "quota" in el.describe()
    assert el.synthesize("Hello.") is None and len(client.calls) == 1


def test_cheap_models_per_language(eleven):
    assert el.models_for("es") == ["eleven_flash_v2_5", "eleven_v3_conversational"]
    assert el.models_for("hi") == el.models_for(None) == el.models_for("es")       # Hindi, Urdu, English: Flash
    for code in ("kn", "gu", "ml", "mr", "pa"):                                     # not in Flash: v3 Conversational
        assert el.models_for(code) == ["eleven_v3_conversational"]
    client = eleven(FakeResponse(200, PCM))
    el.synthesize("ನಮಸ್ಕಾರ, ನಾನು ಏರ್‌ಜೀನಿ.", language="kannada")
    assert client.calls[0][2]["model_id"] == "eleven_v3_conversational" and "apply_text_normalization" not in client.calls[0][2]


def test_a_refused_model_moves_to_the_next(eleven):
    client = eleven(FakeResponse(400, text='{"detail":"model_id eleven_flash_v2_5 is not supported here"}'),
                    FakeResponse(200, PCM))
    assert len(el.synthesize("Hello.")) == PADDED
    assert [c[2]["model_id"] for c in client.calls] == ["eleven_flash_v2_5", "eleven_v3_conversational"]
    assert el.models_for("en") == ["eleven_v3_conversational"]


def test_tts_uses_elevenlabs_first_and_local_when_it_fails(eleven, monkeypatch):
    local = []
    monkeypatch.setattr(tts, "_synthesize_extra", lambda text, language, speed, voice=None: local.append(text) or np.zeros(5))
    eleven(FakeResponse(200, PCM), FakeResponse(503, text="busy"))
    assert len(tts.synthesize("Hola.", language="spanish")) == PADDED and local == []
    assert len(tts.synthesize("Adiós.", language="spanish")) == 5 and local == ["Adiós."]
    assert len(tts.synthesize("Otra.", language="spanish", local=True)) == 5      # warm-up path never calls out


def test_fixed_lines_never_wait_on_a_paused_network(monkeypatch):
    """Not on disk and ElevenLabs paused after a network failure: the local voice speaks it at once, and ElevenLabs
    makes it in the background for next time."""
    import threading
    import server

    calls = []
    monkeypatch.setattr(server, "_lazy", lambda: True)
    monkeypatch.setattr(server.elevenlabs, "available", lambda: False)
    monkeypatch.setattr(server, "_upgrading", set())
    on_disk = {"yes": False}
    monkeypatch.setattr(server.elevenlabs, "is_cached", lambda *a, **k: on_disk["yes"])
    monkeypatch.setattr(server, "_speak_local", lambda *a, **k: calls.append("local") or [("Hi.", b"local")])
    done = threading.Event()

    def eleven(*a, **k):
        calls.append("eleven"); on_disk["yes"] = True; done.set()
        return [("Hi.", b"eleven")]
    monkeypatch.setattr(server, "_speak", eleven)
    stored = []
    assert server._speak_fixed("Hi.", 1.0, None, None, None, stored.append) == [("Hi.", b"local")]
    assert done.wait(2) and calls[0] == "local"
    for _ in range(50):
        if stored:
            break
        __import__("time").sleep(0.02)
    assert stored == [[("Hi.", b"eleven")]]
    calls.clear()                                   # now on disk: straight from ElevenLabs' cache, no local voice
    assert server._speak_fixed("Hi.", 1.0, None, None, None, stored.append) == [("Hi.", b"eleven")] and calls == ["eleven"]


def test_a_line_that_fell_back_is_retried_later(monkeypatch):
    """Network down at first use: the local version is kept only until ElevenLabs works again."""
    import time
    import server

    monkeypatch.setattr(server, "_lazy", lambda: True)
    monkeypatch.setattr(server, "_placeholders", {})
    monkeypatch.setattr(server, "_upgrading", set())
    monkeypatch.setattr(server, "UPGRADE_RETRY_S", 0.0)
    monkeypatch.setattr(server, "_cache", {})
    monkeypatch.setattr(server, "_line_text", {"greeting": ("Hi.", None)})
    up = {"net": False}
    monkeypatch.setattr(server, "_all_on_disk", lambda *a: up["net"])
    monkeypatch.setattr(server, "_speak_local", lambda *a, **k: [("Hi.", b"local")])
    monkeypatch.setattr(server, "_speak", lambda *a, **k: [("Hi.", b"eleven" if up["net"] else b"local")])

    def settle():
        for _ in range(100):
            if not server._upgrading:
                return
            time.sleep(0.01)
    assert server.make_line("greeting") == [("Hi.", b"local")]
    settle()
    assert "greeting" in server._placeholders                       # failed: kept local, marked for retry
    up["net"] = True
    server.make_line("greeting")                                    # retry starts (may finish before it returns)
    settle()
    assert server.make_line("greeting") == [("Hi.", b"eleven")] and not server._placeholders


def test_clip_edges_are_evened_out():
    """Clips that start or end right on the speech get the same pause as every other sentence; long silences shrink."""
    speech = np.ones(4800, np.float32) * 0.5
    tight = el._pad(speech)
    loose = el._pad(np.concatenate([np.zeros(24000, np.float32), speech, np.zeros(24000, np.float32)]))
    assert len(tight) == len(loose) == LEAD + 4800 + TRAIL
    assert not el._pad(np.zeros(100, np.float32)).any()       # silence stays as it is


def test_first_use_waits_briefly_for_the_elevenlabs_voice(monkeypatch):
    """A line not on disk yet (e.g. "please hold" at a handover) is made when first needed, and waits a moment for
    ElevenLabs instead of switching to the local voice. Nothing is made ahead of time."""
    import threading
    import server

    monkeypatch.setattr(server, "_lazy", lambda: True)
    monkeypatch.setattr(server.elevenlabs, "available", lambda: True)
    monkeypatch.setattr(server, "_placeholders", {})
    monkeypatch.setattr(server, "_upgrading", set())
    monkeypatch.setattr(server, "FIXED_WAIT_S", 1.0)
    disk = set()
    monkeypatch.setattr(server, "_all_on_disk", lambda text, *a: text in disk)
    monkeypatch.setattr(server, "_speak_local", lambda text, *a, **k: [(text, b"local")])
    slow = {"s": 0.0}

    def eleven(text, *a, **k):
        __import__("time").sleep(slow["s"]); disk.add(text)
        return [(text, b"eleven")]
    monkeypatch.setattr(server, "_speak", eleven)
    stored = []
    assert server._speak_fixed("Please hold.", 1.0, None, None, None, stored.append) == [("Please hold.", b"eleven")]

    slow["s"] = 1.5                                   # slow network: local now, ElevenLabs swapped in when it lands
    swapped = threading.Event()
    assert server._speak_fixed("Goodbye.", 1.0, None, None, None,
                               lambda c: (stored.append(c), swapped.set())) == [("Goodbye.", b"local")]
    assert swapped.wait(3) and stored[-1] == [("Goodbye.", b"eleven")]



def test_every_sentence_leaves_at_the_same_level():
    """A loud ElevenLabs clip and a quiet local one come out at the same speech level, and never clip."""
    from voice import tts

    t = np.arange(24000) / 24000
    loud = (0.99 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    quiet = (0.05 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    rms = lambda a: 20 * np.log10(np.sqrt(np.mean(a ** 2)))
    a, b = tts.level(loud), tts.level(quiet)
    assert abs(rms(a) - tts.TARGET_DBFS) < 0.5 and abs(rms(b) - tts.TARGET_DBFS) < 0.5
    spiky = quiet.copy(); spiky[100] = 0.9                 # a peak that full gain would push past full scale
    assert np.abs(tts.level(spiky)).max() <= tts.PEAK_MAX + 1e-6
    assert not tts.level(np.zeros(4800, np.float32)).any() and len(tts.level(np.zeros(0, np.float32))) == 0
