"""Spoken forms for the Hindi voice (Kokoro's Hindi pipeline, which uses eSpeak NG's Hindi rules).

eSpeak reads Latin-script words inside Hindi text with English or letter-by-letter rules, reads digit runs in
codes as whole numbers ("2341" -> "do hazaar ..."), and gets some Devanagari loanword spellings wrong: फ without
a nukta is read "ph" (फ्लाइट -> "phlight"), and सेकंड is stressed "se-KUND". Spellings here were checked with
`espeak-ng -v hi --ipa`; check a new one the same way before adding it.
"""

# English letter and digit names as spoken by an Indian agent, used to spell PNRs, flight numbers and acronyms.
LETTERS = {
    "A": "ए", "B": "बी", "C": "सी", "D": "डी", "E": "ई", "F": "एफ़", "G": "जी", "H": "एच", "I": "आई",
    "J": "जे", "K": "के", "L": "एल", "M": "एम", "N": "एन", "O": "ओ", "P": "पी", "Q": "क्यू", "R": "आर",
    "S": "एस", "T": "टी", "U": "यू", "V": "वी", "W": "डब्ल्यू", "X": "एक्स", "Y": "वाई", "Z": "ज़ेड",
}
DIGITS = {
    "0": "ज़ीरो", "1": "वन", "2": "टू", "3": "थ्री", "4": "फ़ोर",
    "5": "फ़ाइव", "6": "सिक्स", "7": "सेवन", "8": "एट", "9": "नाइन",
}

# Latin-script English words -> Devanagari, matched case-insensitively. A plural not listed here is made from
# its singular (बैग -> बैग्स). Keep keys lowercase.
WORDS = {
    # time
    "second": "सेकण्ड्", "seconds": "सेकण्ड्", "minute": "मिनट", "minutes": "मिनट", "hour": "घंटा",
    "hours": "घंटे", "day": "डे", "days": "डेज़", "date": "डेट", "time": "टाइम", "working": "वर्किंग",
    # travel
    "flight": "फ़्लाइट", "ticket": "टिकट", "booking": "बुकिंग", "baggage": "बैगेज", "luggage": "लगेज",
    "bag": "बैग", "cabin": "केबिन", "hand": "हैंड", "check": "चेक", "in": "इन", "web": "वेब",
    "boarding": "बोर्डिंग", "pass": "पास", "gate": "गेट", "terminal": "टर्मिनल", "counter": "काउंटर",
    "seat": "सीट", "window": "विंडो", "windows": "विंडोज़", "aisle": "आइल", "airport": "एयरपोर्ट",
    "airline": "एयरलाइन", "departure": "डिपार्चर", "arrival": "अराइवल", "connecting": "कनेक्टिंग",
    "transit": "ट्रांज़िट", "passenger": "पैसेंजर", "delay": "डिले", "delayed": "डिलेड", "status": "स्टेटस",
    "schedule": "शेड्यूल", "reschedule": "रीशेड्यूल", "change": "चेंज", "upgrade": "अपग्रेड",
    "business": "बिज़नेस", "economy": "इकॉनमी", "class": "क्लास", "lounge": "लाउंज", "meal": "मील",
    "snack": "स्नैक", "wheelchair": "व्हीलचेयर", "assistance": "असिस्टेंस", "infant": "इन्फ़ैंट",
    "child": "चाइल्ड", "senior": "सीनियर", "citizen": "सिटीज़न", "medical": "मेडिकल",
    "emergency": "इमरजेंसी", "passport": "पासपोर्ट", "visa": "वीज़ा", "weight": "वेट", "kilogram": "किलोग्राम",
    # money and policy
    "refund": "रिफ़ंड", "cancel": "कैंसिल", "cancelled": "कैंसिल्ड", "cancellation": "कैंसिलेशन",
    "compensation": "कम्पेन्सेशन", "voucher": "वाउचर", "credit": "क्रेडिट", "free": "फ़्री",
    "extra": "एक्स्ट्रा", "charge": "चार्ज", "charges": "चार्जेस", "fee": "फ़ी", "fees": "फ़ीस", "fare": "फ़ेयर",
    "payment": "पेमेंट", "card": "कार्ड", "cash": "कैश", "policy": "पॉलिसी", "rule": "रूल", "limit": "लिमिट",
    "confirm": "कन्फ़र्म", "confirmed": "कन्फ़र्म्ड", "confirmation": "कन्फ़र्मेशन", "process": "प्रोसेस",
    # contact and support
    "customer": "कस्टमर", "support": "सपोर्ट", "team": "टीम", "agent": "एजेंट", "person": "पर्सन",
    "talk": "टॉक", "to": "टू", "a": "ए", "button": "बटन", "screen": "स्क्रीन", "call": "कॉल", "hold": "होल्ड",
    "transfer": "ट्रांसफ़र", "online": "ऑनलाइन", "app": "ऐप", "website": "वेबसाइट", "link": "लिंक",
    "message": "मैसेज", "email": "ईमेल", "mail": "मेल", "phone": "फ़ोन", "mobile": "मोबाइल",
    "number": "नंबर", "name": "नेम", "form": "फ़ॉर्म", "document": "डॉक्यूमेंट", "detail": "डिटेल",
    "information": "इन्फ़ॉर्मेशन", "update": "अपडेट", "office": "ऑफ़िस", "offer": "ऑफ़र",
    # courtesy
    "ok": "ओके", "okay": "ओके", "sorry": "सॉरी", "please": "प्लीज़", "thank": "थैंक", "thanks": "थैंक्स",
    "you": "यू", "welcome": "वेलकम", "sir": "सर", "madam": "मैडम", "ma'am": "मैम",
    # brands and places
    "indigo": "इंडिगो", "airgenie": "एयरजीनी", "delhi": "दिल्ली", "mumbai": "मुंबई", "bangalore": "बैंगलोर",
    "bengaluru": "बेंगलुरु", "chennai": "चेन्नई", "kolkata": "कोलकाता", "hyderabad": "हैदराबाद",
    "pune": "पुणे", "goa": "गोवा", "ahmedabad": "अहमदाबाद", "jaipur": "जयपुर", "lucknow": "लखनऊ",
    "kochi": "कोच्चि", "dubai": "दुबई", "singapore": "सिंगापुर",
}

# Devanagari spellings the model tends to write that the Hindi voice mispronounces -> spellings it reads right.
# Matched as whole words only.
SPELLING_FIXES = {
    # stress: सेकंड is read "se-KUND"; the halant form gives "SE-kənd"
    "सेकंड": "सेकण्ड्", "सेकेंड": "सेकण्ड्", "सेकंड्स": "सेकण्ड्", "सेकेंड्स": "सेकण्ड्",
    # फ / ज without a nukta are read "ph" / "j" in English loanwords
    "फ्लाइट": "फ़्लाइट", "फ्लाइट्स": "फ़्लाइट्स", "फोर": "फ़ोर", "फाइव": "फ़ाइव", "फ्री": "फ़्री",
    "रिफंड": "रिफ़ंड", "फोन": "फ़ोन", "फॉर्म": "फ़ॉर्म", "ऑफिस": "ऑफ़िस", "ऑफर": "ऑफ़र",
    "कन्फर्म": "कन्फ़र्म", "कन्फर्म्ड": "कन्फ़र्म्ड", "कन्फर्मेशन": "कन्फ़र्मेशन", "फेयर": "फ़ेयर",
    "ट्रांसफर": "ट्रांसफ़र", "इन्फॉर्मेशन": "इन्फ़ॉर्मेशन", "इन्फैंट": "इन्फ़ैंट", "एफ": "एफ़",
    "जीरो": "ज़ीरो", "प्लीज": "प्लीज़", "वीजा": "वीज़ा", "बिजनेस": "बिज़नेस", "ट्रांजिट": "ट्रांज़िट",
    "जेड": "ज़ेड",
    # run-together acronyms are read as one word
    "पीएनआर": "पी एन आर", "डीजीसीए": "डी जी सी ए", "एसएमएस": "एस एम एस", "ओटीपी": "ओ टी पी",
    "यूपीआई": "यू पी आई", "आईडी": "आई डी",
}
