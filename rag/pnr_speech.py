"""Spoken PNRs in Indian scripts: turn IndicConformer's native-script transcript of "My PNR is K, 7, Q, 2, P, X, last
name Mehta" back into PNR symbols and a last name the demo bookings can be checked against.

Ported from language_eval/scripts/pnr.py, where it recovered 38 of 45 test PNRs in nine Indian-script languages
(the app's Latin-only code: 0 of 45) without ever finding a wrong booking. The transcript is romanised
(indic-transliteration; Urdu script through a direct table), English letter names ("ಕೆ" = K, "एल" = L) and the
language's digit words ("ಏಳು" = 7) become symbols, and consecutive symbols form runs that rag.tools matches against
the demo PNRs (one symbol off only when the last name also matches).

Tables: data/pnr_speech.json (letter names, digit words, the demo last names in each script), written by Claude and
unchecked by native speakers.
"""
import difflib
import json
import re
import unicodedata
from functools import lru_cache

from config import ROOT

# English letter names as Indian speakers say them, romanised and without diacritics (any language).
LETTERS = {
    "A": "e ae ey ay", "B": "bi bee", "C": "si see", "D": "di dee", "E": "i", "F": "ef eph ephu eff",
    "G": "ji jee", "H": "ech ec ecc ecch eich echu ecchu", "I": "ai aai", "J": "je jey jay", "K": "ke kay kee k kk",
    "L": "el ell", "M": "em emm emu", "N": "en enn enu", "O": "o oo", "P": "pi pee p", "Q": "kyu kiu kyuu kiyu kyoo q",
    "R": "ar aar r", "S": "es ess esu", "T": "ti tee", "U": "yu yoo", "V": "vi vee bhi", "W": "dablyu dabalyu dabliu dablu",
    "X": "eks ex eksu ekss x", "Y": "vai wai way", "Z": "zed jed zedd jhed"}
ROMAN_DIGITS = {"0": "sifar shunya zero", "1": "ek one", "2": "do two", "3": "teen tin three", "4": "chaar char four",
                "5": "paanch panch five", "6": "chhah chhe chah six", "7": "saat sat saath sath seven", "8": "aath ath eight",
                "9": "nau nine"}
EXTRA_DIGITS = {"ml": "- - - - - - ആറു ഏഴു - ഒൻപത്"}  # other common spellings of Malayalam 6, 7, 9
URDU = {  # Urdu-script letter names and digit words
    "A": "اے", "B": "بی", "C": "سی", "D": "ڈی دی", "E": "ای", "F": "ایف", "G": "جی", "H": "ایچ", "I": "آئی", "J": "جے",
    "K": "کے کہ", "L": "ایل", "M": "ایم", "N": "این", "O": "او", "P": "پی", "Q": "کیو", "R": "آر", "S": "ایس", "T": "ٹی",
    "U": "یو", "V": "وی", "W": "ڈبلیو ڈبلو", "X": "ایکس", "Y": "وائی", "Z": "زیڈ",
    "0": "صفر", "1": "ایک", "2": "دو", "3": "تین", "4": "چار", "5": "پانچ", "6": "چھ", "7": "سات ساتھ", "8": "آٹھ", "9": "نو"}


# Other ways IndicConformer writes the demo last names in Urdu script ("آئر" for Iyer in the test audio).
URDU_ALT_NAMES = {"Iyer": ["آئر", "آیر", "ائیر", "ایر"], "Mehta": ["مہتہ", "مہیتا"], "Qureshi": ["قریشی", "قُریشی"]}


@lru_cache(maxsize=1)
def _data() -> dict:
    return json.loads((ROOT / "data" / "pnr_speech.json").read_text())


def _script(lang: str):
    from indic_transliteration import sanscript

    return {"kn": sanscript.KANNADA, "gu": sanscript.GUJARATI, "ml": sanscript.MALAYALAM, "mr": sanscript.DEVANAGARI,
            "pa": sanscript.GURMUKHI, "hi": sanscript.DEVANAGARI}.get(lang)


def romanise(text: str, lang: str) -> list[str]:
    """Native-script text -> lowercase Latin tokens without diacritics (digits stay separate tokens)."""
    from indic_transliteration import sanscript
    from indic_transliteration.sanscript import transliterate

    t = unicodedata.normalize("NFC", text)
    if lang == "ml":  # Malayalam chillu letters -> consonant + virama (the transliterator skips chillus)
        for a, b in {"ൽ": "ല്", "ൻ": "ന്", "ർ": "ര്", "ൾ": "ള്", "ൺ": "ണ്", "ഴ്": "zh ", "ഴു": "zhu ", "ഴ": "zh"}.items():
            t = t.replace(a, b)  # ഴ (7 = ഏഴ്) must not collapse into l (L = എൽ)
    if lang in ("mr", "hi"):
        t = t.replace("ँ", "ं")  # candrabindu: पाँच = पांच
    if script := _script(lang):
        t = transliterate(t, script, sanscript.IAST)
    t = t.replace("ḻ", "zh").replace("ṟ", "rr")  # keep Malayalam 7 (ezh) and 6 (aarr) apart from L and R
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c)).lower()
    return re.findall(r"[a-z]+|\d", t)


def _canon(tok: str) -> str:
    return tok[:-1] if len(tok) > 2 and tok.endswith("a") else tok  # IAST adds an inherent 'a' at word end


@lru_cache(maxsize=None)
def _symbol_table(lang: str) -> dict:
    table = {_canon(v): k for k, vs in LETTERS.items() for v in vs.split()}
    alt = {"pa": lambda n: {n, n.replace("ੱ", "")}}.get(lang, lambda n: {n})  # Gurmukhi: ਐੱਨ is often written ਐਨ
    for letter, name in _data()["letters"].get(lang, {}).items():
        for variant in alt(name):
            for t in romanise(variant, lang)[:1]:
                table[_canon(t)] = letter  # the language's own letter names win over the generic list
    for words in (_data()["digits"].get(lang, []), EXTRA_DIGITS.get(lang, "").split()):
        for d, w in enumerate(words):
            if w != "-":
                for t in romanise(w, lang):
                    table[_canon(t)] = str(d)
    for d, ws in ROMAN_DIGITS.items():
        for w in ws.split():
            table.setdefault(_canon(w), d)
    table.update({d: d for d in "0123456789"})
    return table


def _symbols(tokens: list[str], table: dict) -> list[str | None]:
    """Tokens -> letters/digits (None for other words); a glued token is split in two if both halves are names."""
    out = []
    for t in tokens:
        c = _canon(t)
        if c in table:
            out.append(table[c])
        elif len(t) <= 8 and t.isalpha() and (split := next(
                ((table[_canon(t[:i])], table[_canon(t[i:])]) for i in range(1, len(t))
                 if _canon(t[:i]) in table and _canon(t[i:]) in table), None)):
            out.extend(split)
        elif len(t) <= 6 and re.fullmatch(r"[a-z0-9]+", t) and any(ch.isdigit() for ch in t):  # 'k7q2px' in one token
            out.extend(ch.upper() for ch in t)
        else:
            out.append(None)
    return out


def _runs(symbols: list[str | None]) -> list[str]:
    runs, cur = [], ""
    for s in symbols + [None]:
        if s is None:
            if cur:
                runs.append(cur)
            cur = ""
        else:
            cur += s
    return runs


def runs(text: str, lang: str) -> list[str]:
    """Runs of consecutive PNR symbols in a native-script transcript."""
    if lang == "ur":
        rev = {w: k for k, ws in URDU.items() for w in ws.split()}
        return _runs([rev.get(t) for t in re.findall(r"\S+", re.sub(r"[،۔؟,.?]", " ", text))])
    return _runs(_symbols(romanise(text, lang), _symbol_table(lang)))


def says_last_name(text: str, lang: str, last_name: str) -> bool:
    """The demo last name (or its spelling in this script) appears in the transcript, 60%+ alike."""
    surnames = _data()["surnames"]
    if lang == "ur":
        words = re.findall(r"\S+", re.sub(r"[،۔؟,.?]", " ", text))
        names = [surnames["ur_script"].get(last_name, ""), last_name.lower(), *URDU_ALT_NAMES.get(last_name, [])]
    else:
        words = romanise(text, lang) + [w.lower() for w in re.findall(r"[A-Za-z]+", text)]
        names = [last_name.lower()]
        if native := surnames.get(lang, {}).get(last_name):
            names.append(" ".join(romanise(native, lang)))
    return any(n and difflib.SequenceMatcher(None, w, n).ratio() >= 0.6 for w in words for n in names)
