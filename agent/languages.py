"""Extra call languages, picked on the call page before the call starts. See ../language_eval/REPORT.md for how these
models and voices were chosen.

- Phase 1, European: Spanish, French, Italian, Brazilian Portuguese. Whisper large-v3-turbo with the language forced;
  Kokoro's voice for the language.
- Phase 2, Indian: Kannada, Gujarati, Malayalam, Marathi, Punjabi (IndicConformer on the CPU; Meta's MMS voices, which
  read only their own script, so replies are written fully in it, numbers as words) and Urdu (IndicConformer; replies
  in Devanagari Hindustani read by the Kokoro Hindi voice). MMS voices are CC-BY-NC: fine for the demo, not production.

English and Hindi/Hinglish work as before: the language is guessed from the caller's first real turn. An extra
language is fixed for the whole call from the "start" message instead, and drives every step of the call:
- speech recognition (voice/stt.py; models loaded on first use)
- voice (voice/tts.py), routed by language, never by script (Marathi is Devanagari but must not get the Hindi voice)
- search: vector-only, since the keyword index is English (rag/retriever.py); Indian-language calls can also ask
  for an English search themselves (the search_policies tool), in place of a local translation model
- PNR recovery from native-script speech (rag/pnr_speech.py)
- the prompt's language rule, and the fixed lines below (greeting, farewell, fillers, handover lines)

The demo version leaves out the keyword rules (agent/caller_details.py, caller_mode.py, sentiment.py): "speak slowly",
"repeat that", delay hours and mood are only picked up in English and Hindi. The page's switches still work.

All lines here were written by Claude and are unchecked by native speakers.
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Language:
    code: str  # Whisper / IndicConformer language code
    label: str  # shown in the page's picker
    greeting: str
    farewell: str
    error: str  # must contain a phrase handoff.OFFER_RE knows (support_team), so the "Talk to a person" button shows
    voice: str = ""  # Kokoro voice (tts "kokoro")
    kokoro: str = ""  # Kokoro lang_code (tts "kokoro")
    stt: str = "whisper"  # whisper (Whisper-turbo, language forced) | conformer (IndicConformer, CPU)
    decoder: str = "rnnt"  # IndicConformer decoder: rnnt, or ctc where it measured better (Gujarati)
    tts: str = "kokoro"  # kokoro | mms (facebook/mms-tts-*, 16 kHz) | hindi (the Kokoro Hindi voice, Devanagari)
    mms: str = ""  # MMS model id
    mms_settings: dict = field(default_factory=dict)  # rate, noise, noise_dur: tuned in language_eval (improve_tts.py)
    # Spoken-form fixes for the voice, applied before it speaks (the prompt asks for words, these catch slips).
    replacements: list = field(default_factory=list)
    fillers: dict = field(default_factory=dict)  # topic -> lines (agent/fillers.py topics)
    handoff: dict = field(default_factory=dict)  # kind -> line (handoff.LINES kinds)
    goodbye: str = ""  # regex alternatives for "that's all, bye" (agent/end_detection.py)
    ask: str = ""  # regex alternatives for "let me talk to a person" (handoff.ASK_RE)
    support_team: str = ""  # "support team" as said in replies (handoff.OFFER_RE)
    button: str = ""  # "Talk to a person" written in the language's script (handoff.OFFER_RE and the prompt)
    name: str = ""  # English name, for the console and briefings

    @property
    def latin(self) -> bool:
        return self.stt == "whisper"


def _indic_units(rupees: str, kilos: str, hours: str, minutes: str, percent: str) -> list:
    """Units for the MMS voices, which drop "₹", "kg" and "%" (digits themselves are spelled out in voice/tts.py)."""
    return [
        (r"(?:₹|\bRs\.?|\bINR)\s?([\d.,]+)", rf"\1 {rupees}"),
        (r"(\d)\s?kgs?\b", rf"\1 {kilos}"),
        (r"(\d)\s?(?:hrs?|hours?)\b", rf"\1 {hours}"),
        (r"(\d)\s?mins?\b", rf"\1 {minutes}"),
        (r"(\d)\s?%", rf"\1 {percent}"),
    ]


def _units(rupees: str, kilos: str, hours: str, minutes: str, percent: str, and_: str) -> list:
    return [
        (r"(?:₹|\bRs\.?|\bINR)\s?([\d.,]+)", rf"\1 {rupees}"),
        (r"\b(\d+(?:[.,]\d+)?)\s?kgs?\b", rf"\1 {kilos}"),
        (r"\b(\d+(?:[.,]\d+)?)\s?(?:hrs?|h)\b", rf"\1 {hours}"),
        (r"\b(\d+(?:[.,]\d+)?)\s?mins?\b", rf"\1 {minutes}"),
        (r"(\d)\s?%", rf"\1 {percent}"),
        (r"\b6E\b", "6 E"),
        (r"\bDGCA\b", "D G C A"),
        (r"\bPNR\b", "P N R"),
        (r"&", f" {and_} "),
    ]


EXTRA: dict[str, Language] = {
    "spanish": Language(
        name="Spanish",
        code="es", label="Español", kokoro="e", voice="ef_dora",
        greeting="Hola, soy AirGenie. Para tu reserva, dime el PNR y el apellido. ¿En qué puedo ayudarte?",
        farewell="Gracias por llamar. Que tengas un buen viaje. Adiós.",
        error="Lo siento, ahora mismo tengo un problema. Inténtalo de nuevo, o puedo ponerte con nuestro equipo de soporte.",
        replacements=_units("rupias", "kilos", "horas", "minutos", "por ciento", "y"),
        fillers={
            "booking": ["Voy a buscar tu reserva.", "Un momento, estoy buscando tu reserva."],
            "refunds": ["Voy a ver a qué tienes derecho.", "Un momento, estoy revisando las normas de reembolso."],
            "baggage": ["Voy a revisar las normas de equipaje.", "Un momento, estoy consultando la franquicia de equipaje."],
            "booking_changes": ["Voy a revisar las normas para ese cambio.", "Un momento, estoy revisando las normas de cambios y cancelaciones."],
            "special_assistance": ["Claro. Voy a ver cómo podemos ayudarte.", "Un momento, estoy revisando las opciones de asistencia."],
            "general": ["Un momento, lo compruebo.", "Claro, dame un segundo.", "Déjame revisarlo."],
        },
        handoff={
            "hold": "Te estoy pasando con el equipo de soporte de AirGenie. No cuelgues, por favor.",
            "busy": "Lo siento, ahora mismo nadie del equipo de soporte puede atender la llamada. Ya les he pasado tus datos, y sigo aquí para ayudarte.",
            "back": "Vuelves a estar con AirGenie. ¿En qué más puedo ayudarte?",
            "callback_offer": "Lo siento, todo el equipo está ocupado ahora mismo. En lugar de esperar, puedo reservarte una llamada: escribe tu número en la pantalla. O sigue preguntándome.",
            "callback_booked": "Listo. Tu llamada está reservada, y el equipo ya tiene las notas de esta conversación. ¿Puedo ayudarte en algo más?",
        },
        goodbye=r"adi[oó]s|hasta luego|eso es todo|nada m[aá]s|ya est[aá]",
        ask=r"una persona|un agente|un humano|hablar con alguien", support_team="equipo de soporte",
    ),
    "french": Language(
        name="French",
        code="fr", label="Français", kokoro="f", voice="ff_siwis",
        greeting="Bonjour, je suis AirGenie. Pour votre réservation, donnez-moi le PNR et le nom de famille. Comment puis-je vous aider ?",
        farewell="Merci de votre appel. Bon voyage. Au revoir.",
        error="Désolée, j'ai un petit problème en ce moment. Réessayez, ou je peux vous mettre en relation avec notre équipe d'assistance.",
        replacements=_units("roupies", "kilos", "heures", "minutes", "pour cent", "et"),
        fillers={
            "booking": ["Je recherche votre réservation.", "Un instant, je retrouve votre réservation."],
            "refunds": ["Je vérifie ce à quoi vous avez droit.", "Un instant, je vérifie les règles de remboursement."],
            "baggage": ["Je vérifie les règles de bagages.", "Un instant, je regarde la franchise bagages."],
            "booking_changes": ["Je vérifie les règles pour ce changement.", "Un instant, je vérifie les règles de modification et d'annulation."],
            "special_assistance": ["Bien sûr. Je regarde comment nous pouvons vous aider.", "Un instant, je vérifie les options d'assistance."],
            "general": ["Un instant, je vérifie.", "Bien sûr, une seconde.", "Je regarde ça pour vous."],
        },
        handoff={
            "hold": "Je vous mets en relation avec l'équipe d'assistance AirGenie. Merci de rester en ligne.",
            "busy": "Désolée, personne de l'équipe d'assistance ne peut prendre l'appel pour le moment. Je leur ai transmis vos informations, et je suis toujours là pour vous aider.",
            "back": "Vous êtes de nouveau avec AirGenie. Que puis-je faire d'autre pour vous ?",
            "callback_offer": "Désolée, toute l'équipe est occupée pour le moment. Plutôt que d'attendre, je peux vous faire rappeler : entrez votre numéro à l'écran. Ou continuez à me poser vos questions.",
            "callback_booked": "C'est fait. Votre rappel est réservé, et l'équipe a déjà les notes de cet appel. Puis-je vous aider pour autre chose ?",
        },
        goodbye=r"au revoir|c'est tout|rien d'autre|bonne journ[ée]e",
        ask=r"une personne|un conseiller|parler [aà] quelqu'un", support_team="[ée]quipe d'assistance",
    ),
    "italian": Language(
        name="Italian",
        code="it", label="Italiano", kokoro="i", voice="if_sara",
        greeting="Ciao, sono AirGenie. Per la tua prenotazione, dimmi il PNR e il cognome. Come posso aiutarti?",
        farewell="Grazie per aver chiamato. Buon viaggio. Arrivederci.",
        error="Mi dispiace, in questo momento ho un problema. Riprova, oppure posso metterti in contatto con il nostro team di assistenza.",
        replacements=_units("rupie", "chili", "ore", "minuti", "per cento", "e"),
        fillers={
            "booking": ["Cerco subito la tua prenotazione.", "Un momento, sto cercando la tua prenotazione."],
            "refunds": ["Controllo a cosa hai diritto.", "Un momento, sto controllando le regole sui rimborsi."],
            "baggage": ["Controllo le regole sul bagaglio.", "Un momento, sto verificando la franchigia bagaglio."],
            "booking_changes": ["Controllo le regole per questa modifica.", "Un momento, sto controllando le regole di modifica e cancellazione."],
            "special_assistance": ["Certo. Vediamo come possiamo aiutarti.", "Un momento, sto controllando le opzioni di assistenza."],
            "general": ["Un momento, controllo.", "Certo, dammi un secondo.", "Verifico subito per te."],
        },
        handoff={
            "hold": "Ti sto mettendo in contatto con il team di assistenza di AirGenie. Resta in linea, per favore.",
            "busy": "Mi dispiace, in questo momento nessuno del team di assistenza può rispondere. Ho già passato i tuoi dati, e sono ancora qui per aiutarti.",
            "back": "Sei di nuovo con AirGenie. In cos'altro posso aiutarti?",
            "callback_offer": "Mi dispiace, tutto il team è occupato in questo momento. Invece di aspettare in linea, posso prenotarti una richiamata: inserisci il tuo numero sullo schermo. Oppure continua a chiedermi.",
            "callback_booked": "Fatto. La richiamata è prenotata, e il team ha già gli appunti di questa chiamata. Posso aiutarti in qualcos'altro?",
        },
        goodbye=r"arrivederci|ciao ciao|[eè] tutto|nient'altro|basta cos[iì]",
        ask=r"una persona|un operatore|parlare con qualcuno", support_team="team di assistenza",
    ),
    "portuguese": Language(
        name="Portuguese (Brazil)",
        code="pt", label="Português (BR)", kokoro="p", voice="pf_dora",
        greeting="Olá, eu sou a AirGenie. Para a sua reserva, me diga o PNR e o sobrenome. Como posso ajudar?",
        farewell="Obrigada por ligar. Boa viagem. Tchau.",
        error="Desculpe, estou com um problema agora. Tente de novo, ou posso transferir você para a nossa equipe de suporte.",
        replacements=_units("rúpias", "quilos", "horas", "minutos", "por cento", "e"),
        fillers={
            "booking": ["Vou procurar a sua reserva.", "Um momento, estou encontrando a sua reserva."],
            "refunds": ["Vou ver a que você tem direito.", "Um momento, estou verificando as regras de reembolso."],
            "baggage": ["Vou verificar as regras de bagagem.", "Um momento, estou consultando a franquia de bagagem."],
            "booking_changes": ["Vou verificar as regras para essa alteração.", "Um momento, estou verificando as regras de alteração e cancelamento."],
            "special_assistance": ["Claro. Vou ver como podemos ajudar.", "Um momento, estou verificando as opções de assistência."],
            "general": ["Um momento, vou verificar.", "Claro, só um segundo.", "Vou dar uma olhada para você."],
        },
        handoff={
            "hold": "Estou transferindo você para a equipe de suporte da AirGenie. Por favor, aguarde na linha.",
            "busy": "Desculpe, ninguém da equipe de suporte pode atender agora. Já passei os seus dados para eles, e continuo aqui para ajudar.",
            "back": "Você está de volta com a AirGenie. Em que mais posso ajudar?",
            "callback_offer": "Desculpe, toda a equipe está ocupada agora. Em vez de esperar na linha, posso agendar uma ligação de retorno: digite o seu número na tela. Ou continue me perguntando.",
            "callback_booked": "Pronto. A sua ligação de retorno está agendada, e a equipe já tem as anotações desta chamada. Posso ajudar em mais alguma coisa?",
        },
        goodbye=r"tchau|at[eé] logo|[eé] s[oó] isso|mais nada|obrigad[oa],? tchau",
        ask=r"uma pessoa|um atendente|falar com algu[eé]m", support_team="equipe de suporte",
    ),
    # ---- Phase 2: Indian languages ----
    "kannada": Language(
        name="Kannada",
        code="kn", label="ಕನ್ನಡ (Kannada)", stt="conformer", tts="mms", mms="facebook/mms-tts-kan",
        greeting="ನಮಸ್ಕಾರ, ನಾನು ಏರ್‌ಜೀನಿ. ಬುಕಿಂಗ್‌ಗಾಗಿ ಪಿ ಎನ್ ಆರ್ ಮತ್ತು ಕೊನೆಯ ಹೆಸರು ಹೇಳಿ. ನಾನು ಹೇಗೆ ಸಹಾಯ ಮಾಡಲಿ?",
        farewell="ಕರೆ ಮಾಡಿದ್ದಕ್ಕೆ ಧನ್ಯವಾದಗಳು. ನಿಮ್ಮ ಪ್ರಯಾಣ ಶುಭವಾಗಲಿ. ನಮಸ್ಕಾರ.",
        error="ಕ್ಷಮಿಸಿ, ಈಗ ನನಗೆ ಸ್ವಲ್ಪ ತೊಂದರೆ ಆಗುತ್ತಿದೆ. ದಯವಿಟ್ಟು ಮತ್ತೆ ಕೇಳಿ, ಅಥವಾ ನಾನು ನಿಮ್ಮನ್ನು ನಮ್ಮ ಸಪೋರ್ಟ್ ಟೀಮ್‌ಗೆ ಸಂಪರ್ಕಿಸಬಹುದು.",
        replacements=_indic_units("ರೂಪಾಯಿ", "ಕಿಲೋ", "ಗಂಟೆ", "ನಿಮಿಷ", "ಪ್ರತಿಶತ"),
        fillers={
            "booking": ["ನಿಮ್ಮ ಬುಕಿಂಗ್ ನೋಡುತ್ತಿದ್ದೇನೆ."],
            "refunds": ["ಒಂದು ಕ್ಷಣ, ರೀಫಂಡ್ ನಿಯಮಗಳನ್ನು ನೋಡುತ್ತಿದ್ದೇನೆ."],
            "baggage": ["ಒಂದು ಕ್ಷಣ, ಬ್ಯಾಗೇಜ್ ನಿಯಮಗಳನ್ನು ನೋಡುತ್ತಿದ್ದೇನೆ."],
            "booking_changes": ["ಒಂದು ಕ್ಷಣ, ಬದಲಾವಣೆಯ ನಿಯಮಗಳನ್ನು ನೋಡುತ್ತಿದ್ದೇನೆ."],
            "special_assistance": ["ಖಂಡಿತ, ಹೇಗೆ ಸಹಾಯ ಮಾಡಬಹುದು ಎಂದು ನೋಡುತ್ತೇನೆ."],
            "general": ["ಒಂದು ಕ್ಷಣ, ನೋಡುತ್ತೇನೆ.", "ಸರಿ, ಸ್ವಲ್ಪ ಇರಿ."],
        },
        handoff={
            "hold": "ನಿಮ್ಮನ್ನು ಏರ್‌ಜೀನಿ ಸಪೋರ್ಟ್ ಟೀಮ್‌ಗೆ ಸಂಪರ್ಕಿಸುತ್ತಿದ್ದೇನೆ. ದಯವಿಟ್ಟು ಲೈನ್‌ನಲ್ಲಿರಿ.",
            "busy": "ಕ್ಷಮಿಸಿ, ಈಗ ಸಪೋರ್ಟ್ ಟೀಮ್‌ನಿಂದ ಯಾರೂ ಕರೆ ತೆಗೆದುಕೊಳ್ಳಲು ಸಾಧ್ಯವಿಲ್ಲ. ನಿಮ್ಮ ವಿವರಗಳನ್ನು ಅವರಿಗೆ ಕಳುಹಿಸಿದ್ದೇನೆ, ಮತ್ತು ಸಹಾಯಕ್ಕೆ ನಾನು ಇಲ್ಲೇ ಇದ್ದೇನೆ.",
            "back": "ನೀವು ಮತ್ತೆ ಏರ್‌ಜೀನಿಯ ಜೊತೆ ಇದ್ದೀರಿ. ಇನ್ನೇನು ಸಹಾಯ ಮಾಡಲಿ?",
            "callback_offer": "ಕ್ಷಮಿಸಿ, ಈಗ ಟೀಮ್‌ನಲ್ಲಿ ಎಲ್ಲರೂ ಬ್ಯುಸಿ ಇದ್ದಾರೆ. ಕಾಯುವ ಬದಲು ನಾನು ಕಾಲ್‌ಬ್ಯಾಕ್ ಬುಕ್ ಮಾಡಬಹುದು: ಸ್ಕ್ರೀನ್‌ನಲ್ಲಿ ನಿಮ್ಮ ನಂಬರ್ ಹಾಕಿ. ಅಥವಾ ನನ್ನನ್ನು ಕೇಳುತ್ತಾ ಇರಿ.",
            "callback_booked": "ಆಯಿತು. ನಿಮ್ಮ ಕಾಲ್‌ಬ್ಯಾಕ್ ಬುಕ್ ಆಗಿದೆ, ಮತ್ತು ಈ ಕರೆಯ ವಿವರಗಳು ಟೀಮ್‌ಗೆ ತಲುಪಿವೆ. ಇನ್ನೇನಾದರೂ ಸಹಾಯ ಬೇಕೇ?",
        },
        goodbye="ಧನ್ಯವಾದ|ಅಷ್ಟೇ|ಬೈ", ask="ಏಜೆಂಟ್|ವ್ಯಕ್ತಿ ಜೊತೆ|ಮನುಷ್ಯ", support_team="ಸಪೋರ್ಟ್ ಟೀಮ್", button="ಟಾಕ್ ಟು ಎ ಪರ್ಸನ್",
    ),
    "gujarati": Language(
        name="Gujarati",
        code="gu", label="ગુજરાતી (Gujarati)", stt="conformer", decoder="ctc", tts="mms", mms="facebook/mms-tts-guj",
        mms_settings={"rate": 0.85},
        greeting="નમસ્તે, હું એરજીની છું. બુકિંગ માટે પી એન આર અને અટક જણાવો. હું કેવી રીતે મદદ કરું?",
        farewell="કૉલ કરવા બદલ આભાર. તમારી યાત્રા શુભ રહે. આવજો.",
        error="માફ કરશો, અત્યારે મને થોડી તકલીફ થઈ રહી છે. કૃપા કરીને ફરી પૂછો, અથવા હું તમને અમારી સપોર્ટ ટીમ સાથે જોડી શકું છું.",
        replacements=_indic_units("રૂપિયા", "કિલો", "કલાક", "મિનિટ", "ટકા"),
        fillers={
            "booking": ["હું તમારું બુકિંગ જોઈ રહ્યો છું."],
            "refunds": ["એક પળ, હું રિફંડના નિયમો જોઈ રહ્યો છું."],
            "baggage": ["એક પળ, હું બેગેજના નિયમો જોઈ રહ્યો છું."],
            "booking_changes": ["એક પળ, હું ફેરફારના નિયમો જોઈ રહ્યો છું."],
            "special_assistance": ["ચોક્કસ, હું જોઉં છું કે અમે કેવી રીતે મદદ કરી શકીએ."],
            "general": ["એક પળ, હું તપાસું છું.", "જી, બસ એક સેકન્ડ."],
        },
        handoff={
            "hold": "હું તમને એરજીની સપોર્ટ ટીમ સાથે જોડી રહ્યો છું. કૃપા કરીને લાઇન પર રહો.",
            "busy": "માફ કરશો, અત્યારે સપોર્ટ ટીમમાંથી કોઈ કૉલ લઈ શકે તેમ નથી. તમારી વિગતો ટીમને મોકલી દીધી છે, અને હું હજી પણ તમારી મદદ માટે અહીં છું.",
            "back": "તમે ફરીથી એરજીની સાથે છો. હું બીજી શી મદદ કરી શકું?",
            "callback_offer": "માફ કરશો, અત્યારે ટીમમાં બધા વ્યસ્ત છે. હોલ્ડ પર રાહ જોવાને બદલે હું કૉલબેક બુક કરી શકું છું: સ્ક્રીન પર તમારો નંબર લખો. અથવા મને પૂછતા રહો.",
            "callback_booked": "થઈ ગયું. તમારો કૉલબેક બુક થઈ ગયો છે, અને આ કૉલની વિગતો ટીમ પાસે પહોંચી ગઈ છે. બીજી કોઈ મદદ જોઈએ છે?",
        },
        goodbye="આભાર|આવજો|બસ આટલું", ask="એજન્ટ|વ્યક્તિ સાથે|માણસ સાથે", support_team="સપોર્ટ ટીમ", button="ટૉક ટુ અ પર્સન",
    ),
    "malayalam": Language(
        name="Malayalam",
        code="ml", label="മലയാളം (Malayalam)", stt="conformer", tts="mms", mms="facebook/mms-tts-mal",
        mms_settings={"rate": 0.85, "noise": 0.4, "noise_dur": 0.6},
        greeting="നമസ്കാരം, ഞാൻ എയർജീനി. ബുക്കിംഗിനായി പി എൻ ആറും അവസാന പേരും പറയൂ. ഞാൻ എങ്ങനെ സഹായിക്കണം?",
        farewell="വിളിച്ചതിന് നന്ദി. നല്ലൊരു യാത്ര ആശംസിക്കുന്നു. നമസ്കാരം.",
        error="ക്ഷമിക്കണം, ഇപ്പോൾ എനിക്ക് ചെറിയൊരു പ്രശ്നമുണ്ട്. ദയവായി വീണ്ടും ചോദിക്കൂ, അല്ലെങ്കിൽ ഞാൻ നിങ്ങളെ ഞങ്ങളുടെ സപ്പോർട്ട് ടീമുമായി ബന്ധിപ്പിക്കാം.",
        replacements=_indic_units("രൂപ", "കിലോ", "മണിക്കൂർ", "മിനിറ്റ്", "ശതമാനം"),
        fillers={
            "booking": ["ഞാൻ നിങ്ങളുടെ ബുക്കിംഗ് നോക്കുകയാണ്."],
            "refunds": ["ഒരു നിമിഷം, റീഫണ്ട് നിയമങ്ങൾ നോക്കുകയാണ്."],
            "baggage": ["ഒരു നിമിഷം, ബാഗേജ് നിയമങ്ങൾ നോക്കുകയാണ്."],
            "booking_changes": ["ഒരു നിമിഷം, മാറ്റങ്ങളുടെ നിയമങ്ങൾ നോക്കുകയാണ്."],
            "special_assistance": ["തീർച്ചയായും, എങ്ങനെ സഹായിക്കാമെന്ന് നോക്കട്ടെ."],
            "general": ["ഒരു നിമിഷം, ഞാൻ നോക്കട്ടെ.", "ശരി, ഒരു സെക്കൻഡ്."],
        },
        handoff={
            "hold": "ഞാൻ നിങ്ങളെ എയർജീനി സപ്പോർട്ട് ടീമുമായി ബന്ധിപ്പിക്കുകയാണ്. ദയവായി ലൈനിൽ തുടരൂ.",
            "busy": "ക്ഷമിക്കണം, ഇപ്പോൾ സപ്പോർട്ട് ടീമിൽ നിന്ന് ആർക്കും കോൾ എടുക്കാൻ കഴിയുന്നില്ല. നിങ്ങളുടെ വിവരങ്ങൾ ടീമിന് കൈമാറിയിട്ടുണ്ട്, സഹായിക്കാൻ ഞാൻ ഇവിടെത്തന്നെയുണ്ട്.",
            "back": "നിങ്ങൾ വീണ്ടും എയർജീനിയുമായാണ്. ഇനി എന്ത് സഹായമാണ് വേണ്ടത്?",
            "callback_offer": "ക്ഷമിക്കണം, ഇപ്പോൾ ടീമിലെ എല്ലാവരും തിരക്കിലാണ്. കാത്തിരിക്കുന്നതിന് പകരം ഞാൻ ഒരു കോൾബാക്ക് ബുക്ക് ചെയ്യാം: സ്ക്രീനിൽ നിങ്ങളുടെ നമ്പർ നൽകൂ. അല്ലെങ്കിൽ എന്നോട് ചോദിച്ചുകൊണ്ടിരിക്കൂ.",
            "callback_booked": "ശരി. നിങ്ങളുടെ കോൾബാക്ക് ബുക്ക് ചെയ്തു, ഈ കോളിന്റെ വിവരങ്ങൾ ടീമിന് ലഭിച്ചിട്ടുണ്ട്. മറ്റെന്തെങ്കിലും സഹായം വേണോ?",
        },
        goodbye="നന്ദി|അത്രയേ ഉള്ളൂ|ബൈ", ask="ഏജന്റ്|ആളുമായി|മനുഷ്യനുമായി", support_team="സപ്പോർട്ട് ടീ", button="ടോക്ക് ടു എ പേഴ്സൺ",
    ),
    "marathi": Language(
        name="Marathi",
        code="mr", label="मराठी (Marathi)", stt="conformer", tts="mms", mms="facebook/mms-tts-mar",
        mms_settings={"rate": 0.85, "noise": 0.4, "noise_dur": 0.6},
        greeting="नमस्कार, मी एअरजीनी. बुकिंगसाठी पी एन आर आणि आडनाव सांगा. मी कशी मदत करू?",
        farewell="कॉल केल्याबद्दल धन्यवाद. तुमचा प्रवास सुखाचा होवो. नमस्कार.",
        error="माफ करा, आत्ता मला थोडी अडचण येत आहे. कृपया पुन्हा विचारा, किंवा मी तुम्हाला आमच्या सपोर्ट टीमशी जोडू शकतो.",
        replacements=_indic_units("रुपये", "किलो", "तास", "मिनिटे", "टक्के"),
        fillers={
            "booking": ["मी तुमचं बुकिंग बघतो आहे."],
            "refunds": ["एक क्षण, मी रिफंडचे नियम बघतो."],
            "baggage": ["एक क्षण, मी बॅगेजचे नियम बघतो."],
            "booking_changes": ["एक क्षण, मी बदलाचे नियम बघतो."],
            "special_assistance": ["नक्कीच, आम्ही कशी मदत करू शकतो ते मी बघतो."],
            "general": ["एक क्षण, मी तपासतो.", "हो, एक सेकंद."],
        },
        handoff={
            "hold": "मी तुम्हाला एअरजीनी सपोर्ट टीमशी जोडतो आहे. कृपया लाइनवर थांबा.",
            "busy": "माफ करा, आत्ता सपोर्ट टीममधलं कोणीही कॉल घेऊ शकत नाही. तुमची माहिती टीमपर्यंत पोहोचवली आहे, आणि मी अजूनही तुमच्या मदतीसाठी इथे आहे.",
            "back": "तुम्ही पुन्हा एअरजीनीसोबत आहात. मी आणखी काय मदत करू?",
            "callback_offer": "माफ करा, आत्ता टीममधले सगळे व्यस्त आहेत. होल्डवर थांबण्याऐवजी मी कॉलबॅक बुक करू शकतो: स्क्रीनवर तुमचा नंबर टाका. किंवा मला विचारत राहा.",
            "callback_booked": "झालं. तुमचा कॉलबॅक बुक झाला आहे, आणि या कॉलची माहिती टीमकडे पोहोचली आहे. आणखी काही मदत हवी आहे का?",
        },
        goodbye="धन्यवाद|बस एवढंच|बाय", ask="एजंट|माणसाशी|व्यक्तीशी", support_team="सपोर्ट टीम", button="टॉक टू अ पर्सन",
    ),
    "punjabi": Language(
        name="Punjabi",
        code="pa", label="ਪੰਜਾਬੀ (Punjabi)", stt="conformer", tts="mms", mms="facebook/mms-tts-pan",
        greeting="ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਮੈਂ ਏਅਰਜੀਨੀ ਹਾਂ। ਬੁਕਿੰਗ ਲਈ ਪੀ ਐਨ ਆਰ ਅਤੇ ਆਖਰੀ ਨਾਮ ਦੱਸੋ। ਮੈਂ ਕਿਵੇਂ ਮਦਦ ਕਰਾਂ?",
        farewell="ਕਾਲ ਕਰਨ ਲਈ ਧੰਨਵਾਦ। ਤੁਹਾਡਾ ਸਫ਼ਰ ਸ਼ੁਭ ਹੋਵੇ। ਸਤ ਸ੍ਰੀ ਅਕਾਲ।",
        error="ਮਾਫ਼ ਕਰਨਾ, ਇਸ ਵੇਲੇ ਮੈਨੂੰ ਥੋੜ੍ਹੀ ਮੁਸ਼ਕਲ ਆ ਰਹੀ ਹੈ। ਕਿਰਪਾ ਕਰਕੇ ਦੁਬਾਰਾ ਪੁੱਛੋ, ਜਾਂ ਮੈਂ ਤੁਹਾਨੂੰ ਸਾਡੀ ਸਪੋਰਟ ਟੀਮ ਨਾਲ ਜੋੜ ਸਕਦਾ ਹਾਂ।",
        replacements=_indic_units("ਰੁਪਏ", "ਕਿਲੋ", "ਘੰਟੇ", "ਮਿੰਟ", "ਪ੍ਰਤੀਸ਼ਤ"),
        fillers={
            "booking": ["ਮੈਂ ਤੁਹਾਡੀ ਬੁਕਿੰਗ ਦੇਖ ਰਿਹਾ ਹਾਂ।"],
            "refunds": ["ਇੱਕ ਪਲ, ਮੈਂ ਰਿਫੰਡ ਦੇ ਨਿਯਮ ਦੇਖ ਰਿਹਾ ਹਾਂ।"],
            "baggage": ["ਇੱਕ ਪਲ, ਮੈਂ ਬੈਗੇਜ ਦੇ ਨਿਯਮ ਦੇਖ ਰਿਹਾ ਹਾਂ।"],
            "booking_changes": ["ਇੱਕ ਪਲ, ਮੈਂ ਬਦਲਾਅ ਦੇ ਨਿਯਮ ਦੇਖ ਰਿਹਾ ਹਾਂ।"],
            "special_assistance": ["ਜ਼ਰੂਰ, ਮੈਂ ਦੇਖਦਾ ਹਾਂ ਕਿ ਅਸੀਂ ਕਿਵੇਂ ਮਦਦ ਕਰ ਸਕਦੇ ਹਾਂ।"],
            "general": ["ਇੱਕ ਪਲ, ਮੈਂ ਚੈੱਕ ਕਰਦਾ ਹਾਂ।", "ਜੀ, ਬੱਸ ਇੱਕ ਸਕਿੰਟ।"],
        },
        handoff={
            "hold": "ਮੈਂ ਤੁਹਾਨੂੰ ਏਅਰਜੀਨੀ ਸਪੋਰਟ ਟੀਮ ਨਾਲ ਜੋੜ ਰਿਹਾ ਹਾਂ। ਕਿਰਪਾ ਕਰਕੇ ਲਾਈਨ 'ਤੇ ਰਹੋ।",
            "busy": "ਮਾਫ਼ ਕਰਨਾ, ਇਸ ਵੇਲੇ ਸਪੋਰਟ ਟੀਮ ਵਿੱਚੋਂ ਕੋਈ ਵੀ ਕਾਲ ਨਹੀਂ ਲੈ ਸਕਦਾ। ਤੁਹਾਡੀ ਜਾਣਕਾਰੀ ਟੀਮ ਤੱਕ ਪਹੁੰਚਾ ਦਿੱਤੀ ਗਈ ਹੈ, ਅਤੇ ਮੈਂ ਅਜੇ ਵੀ ਤੁਹਾਡੀ ਮਦਦ ਲਈ ਇੱਥੇ ਹਾਂ।",
            "back": "ਤੁਸੀਂ ਫਿਰ ਤੋਂ ਏਅਰਜੀਨੀ ਨਾਲ ਹੋ। ਮੈਂ ਹੋਰ ਕੀ ਮਦਦ ਕਰਾਂ?",
            "callback_offer": "ਮਾਫ਼ ਕਰਨਾ, ਇਸ ਵੇਲੇ ਟੀਮ ਵਿੱਚ ਸਾਰੇ ਰੁੱਝੇ ਹੋਏ ਹਨ। ਹੋਲਡ 'ਤੇ ਉਡੀਕ ਕਰਨ ਦੀ ਬਜਾਏ ਮੈਂ ਕਾਲਬੈਕ ਬੁੱਕ ਕਰ ਸਕਦਾ ਹਾਂ: ਸਕਰੀਨ 'ਤੇ ਆਪਣਾ ਨੰਬਰ ਲਿਖੋ। ਜਾਂ ਮੈਨੂੰ ਪੁੱਛਦੇ ਰਹੋ।",
            "callback_booked": "ਹੋ ਗਿਆ। ਤੁਹਾਡਾ ਕਾਲਬੈਕ ਬੁੱਕ ਹੋ ਗਿਆ ਹੈ, ਅਤੇ ਇਸ ਕਾਲ ਦੀ ਜਾਣਕਾਰੀ ਟੀਮ ਕੋਲ ਪਹੁੰਚ ਗਈ ਹੈ। ਹੋਰ ਕੋਈ ਮਦਦ ਚਾਹੀਦੀ ਹੈ?",
        },
        goodbye="ਧੰਨਵਾਦ|ਬੱਸ ਇੰਨਾ ਹੀ|ਬਾਏ", ask="ਏਜੰਟ|ਇਨਸਾਨ|ਬੰਦੇ ਨਾਲ", support_team="ਸਪੋਰਟ ਟੀਮ", button="ਟਾਕ ਟੂ ਏ ਪਰਸਨ",
    ),
    "urdu": Language(
        name="Urdu",
        # Replies in Devanagari Hindustani with Urdu words, read by the Kokoro Hindi voice (understood as fluent Urdu
        # in language_eval). The caller's speech comes back from IndicConformer in Urdu script.
        code="ur", label="اردو (Urdu)", stt="conformer", tts="hindi",
        greeting="आदाब, मैं एयरजीनी हूँ। बुकिंग के लिए पी एन आर और आख़िरी नाम बताइए। मैं आपकी क्या ख़िदमत कर सकती हूँ?",
        farewell="कॉल करने का शुक्रिया। आपका सफ़र ख़ुशगवार हो। ख़ुदा हाफ़िज़।",
        error="माफ़ कीजिए, इस वक़्त मुझे थोड़ी दिक़्क़त हो रही है। बराए मेहरबानी दोबारा पूछिए, या मैं आपको हमारी सपोर्ट टीम से जोड़ सकती हूँ।",
        fillers={
            "booking": ["मैं आपकी बुकिंग देख रही हूँ।"],
            "refunds": ["एक लम्हा, मैं रिफ़ंड के क़वायद देख रही हूँ।"],
            "baggage": ["एक लम्हा, मैं सामान के क़वायद देख रही हूँ।"],
            "booking_changes": ["एक लम्हा, मैं तब्दीली के क़वायद देख रही हूँ।"],
            "special_assistance": ["ज़रूर, मैं देखती हूँ कि हम कैसे मदद कर सकते हैं।"],
            "general": ["एक लम्हा, मैं चेक करती हूँ।", "जी, बस एक सेकंड।"],
        },
        handoff={
            "hold": "मैं आपको एयरजीनी सपोर्ट टीम से जोड़ रही हूँ। बराए मेहरबानी लाइन पर रहिए।",
            "busy": "माफ़ कीजिए, इस वक़्त सपोर्ट टीम से कोई कॉल नहीं ले पा रहा। आपकी तफ़सील टीम तक पहुँचा दी गई है, और मैं अब भी आपकी मदद के लिए यहाँ हूँ।",
            "back": "आप फिर से एयरजीनी के साथ हैं। मैं और क्या मदद कर सकती हूँ?",
            "callback_offer": "माफ़ कीजिए, इस वक़्त टीम में सब मसरूफ़ हैं। होल्ड पर इंतज़ार करने के बजाय मैं कॉलबैक बुक कर सकती हूँ: स्क्रीन पर अपना नंबर लिखिए। या मुझसे पूछते रहिए।",
            "callback_booked": "हो गया। आपका कॉलबैक बुक हो गया है, और इस कॉल की तफ़सील टीम के पास पहुँच गई है। क्या मैं और कुछ मदद कर सकती हूँ?",
        },
        goodbye="شکریہ|خدا حافظ|اللہ حافظ|بس اتنا|ख़ुदा हाफ़िज़", ask="ایجنٹ|انسان|کسی سے بات", support_team="सपोर्ट टीम",
        button="टॉक टू ए पर्सन",
    ),
}

# Topic words per department in each extra language, for the console's routing (ops/departments.py) and the filler
# topics (agent/fillers.py). Without them these calls all landed on the default desk. Plain substrings: Indian scripts
# can't use \b, and Latin stems ("reembols") cover the word's forms. Generic "help" words are left out on purpose:
# they would send every polite caller to Special assistance.
TOPICS = {
    "refunds": {
        "spanish": "reembols|devoluci[oó]n|compensaci[oó]n|indemnizaci[oó]n|mi dinero",
        "french": "rembours|indemnis|compensation|mon argent",
        "italian": "rimbors|indennizz|risarciment|compensazion",
        "portuguese": "reembols|estorno|indeniza|compensa[cç][aã]o|meu dinheiro",
        "kannada": "ರೀಫಂಡ್|ರಿಫಂಡ್|ಹಣ ವಾಪಸ್|ಪರಿಹಾರ",
        "gujarati": "રિફંડ|પૈસા પાછા|વળતર",
        "malayalam": "റീഫണ്ട്|റിഫണ്ട്|പണം തിരികെ|നഷ്ടപരിഹാര",
        "marathi": "रिफंड|पैसे परत|भरपाई",
        "punjabi": "ਰਿਫੰਡ|ਪੈਸੇ ਵਾਪਸ|ਮੁਆਵਜ਼ਾ",
        "urdu": "ریفنڈ|پیسے واپس|معاوضہ",
    },
    "baggage": {
        "spanish": "equipaje|maleta|valija|kilos?\\b|bolso|perdid|da[ñn]ad",
        "french": "bagage|valise|kilos?\\b|perdu|endommag",
        "italian": "bagagli|valigia|chili\\b|smarrit|dannegg",
        "portuguese": "bagagem|mala\\b|quilos?\\b|extraviad|danificad",
        "kannada": "ಬ್ಯಾಗೇಜ್|ಲಗೇಜ್|ಬ್ಯಾಗ್|ಕಿಲೋ|ಸಾಮಾನು",
        "gujarati": "બેગેજ|લગેજ|બેગ|કિલો|સામાન",
        "malayalam": "ബാഗേജ്|ലഗേജ്|ബാഗ്|കിലോ",
        "marathi": "बॅगेज|बॅग|लगेज|सामान|किलो",
        "punjabi": "ਬੈਗੇਜ|ਲਗੇਜ|ਬੈਗ|ਸਾਮਾਨ|ਕਿਲੋ",
        "urdu": "سامان|بیگ|کلو|لگیج",
    },
    "booking_changes": {
        "spanish": "cambiar|cambio de|cancelar|cancelaci[oó]n|fecha|asiento",
        "french": "changer|changement|modifi|annul|date du vol|si[eè]ge",
        "italian": "cambiare|modific|annull|cancell|posto a sedere",
        "portuguese": "alterar|altera[cç][aã]o|remarcar|cancelar|cancelamento|assento",
        "kannada": "ಬದಲಾ|ಕ್ಯಾನ್ಸಲ್|ರದ್ದು|ದಿನಾಂಕ|ಸೀಟ್",
        "gujarati": "બદલ|ફેરફાર|કેન્સલ|રદ|તારીખ|સીટ",
        "malayalam": "മാറ്റ|ക്യാൻസൽ|റദ്ദ|തീയതി|സീറ്റ്",
        "marathi": "बदल|कॅन्सल|रद्द|तारीख|सीट",
        "punjabi": "ਬਦਲ|ਕੈਂਸਲ|ਰੱਦ|ਤਾਰੀਖ|ਸੀਟ",
        "urdu": "تبدیل|کینسل|منسوخ|تاریخ|سیٹ",
    },
    "special_assistance": {
        "spanish": "silla de ruedas|asistencia especial|embarazada|beb[eé]|discapacidad|movilidad reducida",
        "french": "fauteuil roulant|assistance sp[eé]ciale|enceinte|b[eé]b[eé]|handicap|mobilit[eé] r[eé]duite",
        "italian": "sedia a rotelle|assistenza speciale|incinta|neonat|disabil|mobilit[aà] ridotta",
        "portuguese": "cadeira de rodas|assist[eê]ncia especial|gr[aá]vida|beb[eê]|defici[eê]ncia|mobilidade reduzida",
        "kannada": "ವೀಲ್|ಗಾಲಿಕುರ್ಚಿ|ಗರ್ಭಿಣಿ|ವಯಸ್ಸಾದ|ಹಿರಿಯ ನಾಗರಿಕ",
        "gujarati": "વ્હીલ|ગર્ભવતી|વૃદ્ધ|સિનિયર સિટીઝન",
        "malayalam": "വീൽ|ഗർഭിണി|പ്രായമായ|മുതിർന്ന പൗര",
        "marathi": "व्हील|गरोदर|वृद्ध|ज्येष्ठ नागरिक",
        "punjabi": "ਵ੍ਹੀਲ|ਵੀਲ ਚੇਅਰ|ਗਰਭਵਤੀ|ਬਜ਼ੁਰਗ",
        "urdu": "وہیل|معذور|حاملہ|بزرگ",
    },
}


def english_name(language: str | None) -> str:
    """The call's language in English, for the console and briefings."""
    if spec := get(language):
        return spec.name
    return "Hindi / Hinglish" if language == "hinglish" else "English"


# What the language picker offers, in order ("auto" = English or Hindi, guessed from the first turn as before).
PICKER = [("auto", "English / हिंदी"), *[(k, v.label) for k, v in EXTRA.items()]]


# Indian-language calls: the search_policies tool (an English search the model asks for) is meant for them.
INDIAN = tuple(k for k, v in EXTRA.items() if v.stt == "conformer")


def get(language: str | None) -> Language | None:
    """The extra language's settings, or None for English / Hinglish (and anything unknown)."""
    return EXTRA.get(language or "")
