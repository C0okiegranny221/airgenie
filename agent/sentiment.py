"""Caller mood and escalation, from what the caller says (keyword rules, no LLM call: instant and predictable).

Each turn scores 0 (calm), 1 (frustrated or distressed: "how many times", "pareshan", "stranded") or 2 (angry:
"useless", "bakwas", "consumer court"). A turn that scores marks the user turn <caller_mood>upset</caller_mood>, and
the prompt tells AirGenie to acknowledge the feeling before answering. The call escalates (sticky) on one angry turn
or a second upset turn: the caller is offered "Talk to a person" and the console flags the call (server.py).
Romanized Hindi is matched as the Hinglish speech recognition writes it; Devanagari for typed Hindi.
"""
import re

ANGRY_RE = re.compile(
    r"\b(useless|pathetic|worst|ridiculous|disgusting|unacceptable|outrageous|nonsense|rubbish|shameful|horrible"
    r"|terrible (service|airline)|fed up|sick of|furious|i\s*(am|'m) (so |very |really )?angry|waste of (my )?time"
    r"|consumer (court|forum)|legal action|sue (you|indigo|the airline)|(file|lodge|register) a complaint"
    r"|never fly|cheat(ed|ers?|ing)?|fraud|scam|idiot|stupid|shut up|bloody|wtf"
    r"|bakwa+s|beka+r|ghatiya|bewa?ku+f|pagal|dhokha|had (ho gayi|hai)|kya maza+k|gussa|tang aa (gaya|gayi)|sharam)\b"
    r"|बकवास|बेकार|घटिया|बेवकूफ़?|पागल|धोखा|गुस्सा|तंग आ|शर्म|हद हो",
    re.I)
UPSET_RE = re.compile(
    r"\b(frustrat\w*|annoy\w*|upset|disappoint\w*|not happy|unhappy|worried|stressed|stranded|helpless"
    r"|(no ?one|nobody) (is )?(helping|answering|responding)|not helping|(you'?re|you are) not (listening|understanding)"
    r"|i (already|just) (told|said)|again and again|how many times|still (no|not|waiting)|for hours"
    r"|pareshaa?n|kitni baar|koi madad nahi|samajh nahi (rahe|rahi|aa)|bahut der)\b"
    r"|परेशान|कितनी बार|समझ नहीं|कोई मदद नहीं|बहुत देर|निराश|चिंता",
    re.I)


def score(text: str) -> int:
    """0 calm, 1 frustrated or distressed, 2 angry."""
    if ANGRY_RE.search(text):
        return 2
    if UPSET_RE.search(text) or "!!" in text:
        return 1
    return 0
