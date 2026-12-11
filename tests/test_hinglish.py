import pytest

from agent import caller_details
from agent.end_detection import is_goodbye
from agent.language import detect
from rag.tools import normalize_pnr
from voice.sentence_splitter import SentenceSplitter
from voice.tts import is_hindi, normalize


@pytest.mark.parametrize("text, lang", [
    ("Meri flight tin ghante late hai, mujhe kya milega?", "hinglish"),
    ("Refund kitne din mein aaega?", "hinglish"),
    ("मेरी फ्लाइट कैंसिल हो गई", "hinglish"),
    ("How much cabin baggage can I carry?", "english"),
    ("Can you tell me the baggage allowance to Delhi", "english"),
    ("Do I need to go to the main counter?", "english"),  # 'do', 'to', 'main' alone are not Hindi
])
def test_detect_language(text, lang):
    assert detect(text) == lang


@pytest.mark.parametrize("text, expected", [
    ("Meri flight tin ghante late hai", {"delay_hours": 3.0}),
    ("flight dedh ghanta late hai", {"delay_hours": 1.5}),
    ("Domastic flight mein kitna baggage allowed hai?", {"route_type": "domestic"}),
    ("videsh ja raha hoon", {"route_type": "international"}),
])
def test_hinglish_caller_details(text, expected):
    got = caller_details.extract(text)
    for k, v in expected.items():
        assert got.get(k) == v, got


def test_no_false_delay_from_word_endings():
    assert "delay_hours" not in caller_details.extract("kitna ghante ka flight hai")


@pytest.mark.parametrize("text, expected", [
    ("Bas itna hi, dhanyavaad", True), ("Theek hai, shukriya", True), ("धन्यवाद", True),
    ("Dhanyavaad, par refund kitne din mein aaega?", False),
])
def test_hinglish_goodbye(text, expected):
    assert is_goodbye(text) == expected


def test_glued_pnr():
    assert normalize_pnr("PNRM 4D8RT") == "M4D8RT"


def test_danda_splits_hindi_sentences():
    s = SentenceSplitter()
    out = s.feed("आपका बैगेज 15 किलो तक फ्री है। एक्स्ट्रा बैग के लिए 900 रुपये लगेंगे। ") + s.flush()
    assert out == ["आपका बैगेज 15 किलो तक फ्री है।", "एक्स्ट्रा बैग के लिए 900 रुपये लगेंगे।"]


def test_hindi_tts_normalization():
    assert is_hindi("बैगेज") and not is_hindi("baggage")
    assert normalize("एक्स्ट्रा बैग ₹1,000 और 7 kg") == "एक्स्ट्रा बैग 1000 रुपये और 7 किलो"


@pytest.mark.parametrize("text, spoken", [
    # PNRs: every character by name, a pause after each three
    ("आपका PNR M4D8RT है।", "आपका पी एन आर एम फ़ोर डी, एट आर टी है।"),
    ("पीएनआर ABCDEF है।", "पी एन आर ए बी सी, डी ई एफ़ है।"),
    # flight numbers: digits one by one, never "do hazaar ..."
    ("फ्लाइट 6E2341 और 6E-517", "फ़्लाइट सिक्स ई, टू थ्री फ़ोर वन और सिक्स ई, फ़ाइव वन सेवन"),
    # short codes: letters named, numbers left to the voice
    ("सीट 12A, गेट B3।", "सीट 12 ए, गेट बी 3।"),
    # English words in Latin script, plurals and acronyms
    ("30 second में web check-in करें।", "30 सेकण्ड् में वेब चेक-इन करें।"),
    ("आपके 2 bags और tickets, DGCA नियम।", "आपके 2 बैग्स और टिकट्स, डी जी सी ए नियम।"),
    # Devanagari spellings the voice misreads, including next to a danda
    ("सेकंड, सेकेंड्स, फ्लाइट फोर।", "सेकण्ड्, सेकण्ड्, फ़्लाइट फ़ोर।"),
    # units are not spelled as codes; Hindi words that merely contain a fixed spelling are untouched
    ("7kg बैग, फोरम", "7 किलो बैग, फोरम"),
])
def test_hindi_voice_pronunciation(text, spoken):
    assert normalize(text) == spoken


def test_reply_language_is_fixed_for_the_call():
    from agent.session import CallSession

    s = CallSession()
    assert s.decide_language("hello") == "english" and not s.language_locked   # too little to decide
    assert s.decide_language("Meri flight late hai, mujhe kya milega?") == "hinglish" and s.language_locked
    assert s.decide_language("Okay, and what about my refund for the cancelled ticket?") == "hinglish"
    assert s.turn_language == "english"   # retrieval still sees what this turn's words look like

    s = CallSession()
    assert s.decide_language("How much cabin baggage can I take?") == "english" and s.language_locked
    assert s.decide_language("Aur refund kitne din mein aayega?") == "english"


@pytest.mark.parametrize("text, spoken", [
    ("मैं आपकी मदद कर सकता हूँ।", "मैं आपकी मदद कर सकती हूँ।"),
    ("मैं चेक कर रहा हूं।", "मैं चेक कर रही हूं।"),
    ("मैं आपको बताता हूँ, मैं बताऊँगा और मैं करूंगा।", "मैं आपको बताती हूँ, मैं बताऊँगी और मैं करूंगी।"),
    ("मैं देख चुका हूँ, मैं भूल गया हूँ।", "मैं देख चुकी हूँ, मैं भूल गई हूँ।"),
    # not first person: left alone
    ("आपको 15 किलो मिलता है। आप जा सकते हैं। फ़्लाइट लेट हो रहा था।", "आपको 15 किलो मिलता है। आप जा सकते हैं। फ़्लाइट लेट हो रहा था।"),
])
def test_airgenie_speaks_as_a_woman(text, spoken):
    from voice.tts import feminine_first_person

    assert feminine_first_person(text) == spoken


def test_fillers_match_the_topic_and_cycle():
    from agent import fillers

    assert fillers.topic("My PNR is K7Q2PX, last name Mehta") == "booking"
    assert fillers.topic("Mera PNR T2H6NB hai") == "booking"
    assert fillers.topic("refund kitne din mein aayega?") == "refunds"
    assert fillers.topic("How much cabin baggage can I take?") == "baggage"
    assert fillers.topic("I need a wheelchair") == "special_assistance"
    assert fillers.topic("Can I change my flight date?") == "booking_changes"
    assert fillers.topic("Hello, what can you do?") == "general"

    p = fillers.Picker()
    got = [p.next("What is the baggage limit?", "hinglish") for _ in range(3)]
    assert got == ["filler:baggage:hinglish:0", "filler:baggage:hinglish:1", "filler:baggage:hinglish:0"]
    cached = {k for k, _ in fillers.keys()}
    assert set(got) <= cached and p.next("hi", "english") in cached
    # every Hindi filler speaks as a woman
    from voice.tts import feminine_first_person
    assert all(feminine_first_person(line) == line for t in fillers.LINES.values() for line in t["hinglish"])
