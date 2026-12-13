"""The extra call languages (agent/languages.py) for custom demo agents (agent/custom.py).

Hand-written here so the example agents cost no LLM call in any language: each sample's greeting in every extra
language, the sample agents' names in each Indian script, and gender-neutral fixed lines (fillers, goodbye,
apology). A generated agent gets its greeting and names in a language from one small LLM call the first time a
visitor picks that language (custom.ensure_language). All text is Claude-written and unchecked by native speakers.

Rules the text follows (tests check the mechanical ones):
- Every greeting contains {name} exactly once and no first-person form that shows the speaker's gender ("my name
  is {name}", "soy {name}", "ici {name}"); no gendered address to the caller either ("bienvenido", "obrigado").
- Kannada, Gujarati, Malayalam, Marathi and Punjabi lines have no Latin letters or digits: the MMS voices drop them.
  Urdu is Devanagari (read by the Hindi voice), never Urdu script.
"""

# Kokoro voices per European language: (female, male). French has no male Kokoro voice. The Indian languages have
# one MMS voice each; Urdu uses the custom agent's Hindi voice (custom.VOICES).
EUROPEAN_VOICES = {
    "spanish": ("ef_dora", "em_alex"),
    "french": ("ff_siwis", None),
    "italian": ("if_sara", "im_nicola"),
    "portuguese": ("pf_dora", "pm_alex"),
}

# Languages with a single voice, and that voice's gender: the card shows no Female/Male choice for them and the agent
# takes that gender (name, self-forms). French: Kokoro's only French voice is female. Every MMS voice (Kannada,
# Gujarati, Malayalam, Marathi, Punjabi) is male, confirmed by the user on 2026-12-13 (pitch alone had put Marathi
# at 190 Hz and called it female).
SINGLE_VOICE = {"french": "female", **{k: "male" for k in ("kannada", "gujarati", "malayalam", "marathi", "punjabi")}}

# How the agent speaks of itself, by voice: (feminine, masculine) examples for the prompt. Kannada and Malayalam
# verbs don't mark the speaker's gender, so they have none.
SELF_FORMS = {
    "spanish": ("encantada, lista, segura", "encantado, listo, seguro"),
    "french": ("ravie, prête, désolée", "ravi, prêt, désolé"),
    "italian": ("contenta, pronta, sicura", "contento, pronto, sicuro"),
    "portuguese": ("obrigada, pronta, encantada", "obrigado, pronto, encantado"),
    "marathi": ("मी सांगते, मी बघते, मी करू शकते", "मी सांगतो, मी बघतो, मी करू शकतो"),
    "gujarati": ("હું જોઈ રહી છું, હું કહીશ", "હું જોઈ રહ્યો છું, હું કહીશ"),
    "punjabi": ("ਮੈਂ ਦੱਸਦੀ ਹਾਂ, ਮੈਂ ਦੇਖ ਰਹੀ ਹਾਂ", "ਮੈਂ ਦੱਸਦਾ ਹਾਂ, ਮੈਂ ਦੇਖ ਰਿਹਾ ਹਾਂ"),
    "urdu": ("मैं बताती हूँ, देख रही हूँ, कर सकती हूँ", "मैं बताता हूँ, देख रहा हूँ, कर सकता हूँ"),
}

# The sample agents' names in each Indian script, by their Latin name. (Automatic transliteration from Devanagari
# drops the final consonant in Kannada and Malayalam and mangles conjuncts in Gurmukhi.) Spanish, French, Italian
# and Portuguese use the Latin name; Marathi and Urdu use the Devanagari one.
SCRIPT_NAMES = {
    "kannada": {"Riya": "ರಿಯಾ", "Arjun": "ಅರ್ಜುನ್", "Meera": "ಮೀರಾ", "Kabir": "ಕಬೀರ್", "Anjali": "ಅಂಜಲಿ",
                "Rohan": "ರೋಹನ್", "Sana": "ಸನಾ", "Vikram": "ವಿಕ್ರಮ್", "Nisha": "ನಿಶಾ", "Aditya": "ಆದಿತ್ಯ",
                "Pooja": "ಪೂಜಾ", "Karan": "ಕರಣ್", "Kavya": "ಕಾವ್ಯಾ", "Sameer": "ಸಮೀರ್", "Ishita": "ಇಶಿತಾ",
                "Nikhil": "ನಿಖಿಲ್"},
    "gujarati": {"Riya": "રિયા", "Arjun": "અર્જુન", "Meera": "મીરા", "Kabir": "કબીર", "Anjali": "અંજલિ",
                 "Rohan": "રોહન", "Sana": "સના", "Vikram": "વિક્રમ", "Nisha": "નિશા", "Aditya": "આદિત્ય",
                 "Pooja": "પૂજા", "Karan": "કરણ", "Kavya": "કાવ્યા", "Sameer": "સમીર", "Ishita": "ઇશિતા",
                 "Nikhil": "નિખિલ"},
    "malayalam": {"Riya": "റിയ", "Arjun": "അർജുൻ", "Meera": "മീര", "Kabir": "കബീർ", "Anjali": "അഞ്ജലി",
                  "Rohan": "രോഹൻ", "Sana": "സന", "Vikram": "വിക്രം", "Nisha": "നിഷ", "Aditya": "ആദിത്യ",
                  "Pooja": "പൂജ", "Karan": "കരൺ", "Kavya": "കാവ്യ", "Sameer": "സമീർ", "Ishita": "ഇഷിത",
                  "Nikhil": "നിഖിൽ"},
    "punjabi": {"Riya": "ਰੀਆ", "Arjun": "ਅਰਜੁਨ", "Meera": "ਮੀਰਾ", "Kabir": "ਕਬੀਰ", "Anjali": "ਅੰਜਲੀ",
                "Rohan": "ਰੋਹਨ", "Sana": "ਸਨਾ", "Vikram": "ਵਿਕਰਮ", "Nisha": "ਨਿਸ਼ਾ", "Aditya": "ਆਦਿਤਿਆ",
                "Pooja": "ਪੂਜਾ", "Karan": "ਕਰਨ", "Kavya": "ਕਾਵਿਆ", "Sameer": "ਸਮੀਰ", "Ishita": "ਇਸ਼ਿਤਾ",
                "Nikhil": "ਨਿਖਿਲ"},
}

# Each sample agent's greeting per extra language (the English and Hindi ones live in custom.SAMPLES).
GREETINGS = {
    "sample-vc": {
        "spanish": "Hola, soy {name}, de Banyan Ridge Ventures. Gracias por enviarnos su propuesta. ¿Tiene unos diez "
                   "minutos para unas preguntas de selección?",
        "french": "Bonjour, ici {name}, de Banyan Ridge Ventures. Merci de nous avoir envoyé votre projet. Avez-vous "
                  "une dizaine de minutes pour quelques questions de présélection ?",
        "italian": "Buongiorno, sono {name}, di Banyan Ridge Ventures. Grazie per averci inviato il suo progetto. Ha "
                   "una decina di minuti per qualche domanda di selezione?",
        "portuguese": "Olá, aqui é {name}, da Banyan Ridge Ventures. Agradecemos por nos enviar o seu pitch. Você tem "
                      "uns dez minutos para algumas perguntas de triagem?",
        "kannada": "ನಮಸ್ಕಾರ, ನನ್ನ ಹೆಸರು {name}, ಬನ್ಯನ್ ರಿಡ್ಜ್ ವೆಂಚರ್ಸ್ ಕಡೆಯಿಂದ. ನಿಮ್ಮ ಪಿಚ್ ಕಳುಹಿಸಿದ್ದಕ್ಕೆ ಧನ್ಯವಾದಗಳು. "
                   "ಕೆಲವು ಸ್ಕ್ರೀನಿಂಗ್ ಪ್ರಶ್ನೆಗಳಿಗೆ ಸುಮಾರು ಹತ್ತು ನಿಮಿಷ ಸಮಯ ಇದೆಯೇ?",
        "gujarati": "નમસ્તે, મારું નામ {name} છે, બનયાન રિજ વેન્ચર્સ તરફથી. તમારી પિચ મોકલવા બદલ આભાર. થોડા "
                    "સ્ક્રીનિંગ પ્રશ્નો માટે લગભગ દસ મિનિટ છે?",
        "malayalam": "നമസ്കാരം, എന്റെ പേര് {name}, ബനിയൻ റിഡ്ജ് വെഞ്ചേഴ്സിൽ നിന്നാണ്. നിങ്ങളുടെ പിച്ച് അയച്ചതിന് "
                     "നന്ദി. കുറച്ച് സ്ക്രീനിംഗ് ചോദ്യങ്ങൾക്കായി ഏകദേശം പത്ത് മിനിറ്റ് സമയമുണ്ടോ?",
        "marathi": "नमस्कार, माझं नाव {name}, बनयान रिज व्हेंचर्सकडून. तुमचा पिच पाठवल्याबद्दल धन्यवाद. काही स्क्रीनिंग "
                   "प्रश्नांसाठी साधारण दहा मिनिटं आहेत का?",
        "punjabi": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਮੇਰਾ ਨਾਮ {name} ਹੈ, ਬਨਯਾਨ ਰਿਜ ਵੈਂਚਰਜ਼ ਵੱਲੋਂ। ਆਪਣੀ ਪਿੱਚ ਭੇਜਣ ਲਈ ਧੰਨਵਾਦ। ਕੀ "
                   "ਕੁਝ ਸਕ੍ਰੀਨਿੰਗ ਸਵਾਲਾਂ ਲਈ ਲਗਭਗ ਦਸ ਮਿੰਟ ਹਨ?",
        "urdu": "आदाब, मेरा नाम {name} है, बनयान रिज वेंचर्स से। अपना पिच भेजने का शुक्रिया। क्या चंद स्क्रीनिंग सवालों के "
                "लिए तक़रीबन दस मिनट हैं?",
    },
    "sample-news": {
        "spanish": "Le damos la bienvenida a la línea de mercados de Nivesh Varta, soy {name}. ¿Quiere el resumen del "
                   "mercado de hoy, novedades de una acción o su cartera de ejemplo? Todos los precios son datos de "
                   "ejemplo para esta demostración.",
        "french": "Bienvenue sur la ligne marchés de Nivesh Varta, ici {name}. Voulez-vous le résumé du marché du jour, "
                  "des nouvelles d'une action ou votre portefeuille d'exemple ? Tous les prix sont des données "
                  "d'exemple pour cette démo.",
        "italian": "Benvenuti alla linea mercati di Nivesh Varta, sono {name}. Desidera il riepilogo di oggi, un "
                   "aggiornamento su un titolo o il suo portafoglio di esempio? Tutti i prezzi sono dati di esempio per "
                   "questa demo.",
        "portuguese": "Esta é a linha de mercado da Nivesh Varta, aqui é {name}. Você quer o resumo do mercado de hoje, "
                      "notícias de uma ação ou a sua carteira de exemplo? Todos os preços são dados de exemplo desta "
                      "demonstração.",
        "kannada": "ನಿವೇಶ್ ವಾರ್ತಾ ಮಾರ್ಕೆಟ್ ಲೈನಿಗೆ ಸ್ವಾಗತ, ನನ್ನ ಹೆಸರು {name}. ಇಂದಿನ ಮಾರುಕಟ್ಟೆ ಸಾರಾಂಶ, ಯಾವುದಾದರೂ "
                   "ಷೇರಿನ ಸುದ್ದಿ, ಅಥವಾ ನಿಮ್ಮ ಮಾದರಿ ಪೋರ್ಟ್ಫೋಲಿಯೋ ಬೇಕೇ? ಇಲ್ಲಿನ ಎಲ್ಲಾ ಬೆಲೆಗಳು ಈ ಡೆಮೋಗಾಗಿ ಮಾದರಿ "
                   "ಮಾಹಿತಿ.",
        "gujarati": "નિવેશ વાર્તા માર્કેટ લાઇનમાં આપનું સ્વાગત છે, મારું નામ {name} છે. આજનો માર્કેટ સારાંશ, કોઈ શેરના "
                    "સમાચાર, કે તમારો સેમ્પલ પોર્ટફોલિયો સાંભળવો છે? અહીંના બધા ભાવ આ ડેમો માટેનો સેમ્પલ ડેટા છે.",
        "malayalam": "നിവേശ് വാർത്ത മാർക്കറ്റ് ലൈനിലേക്ക് സ്വാഗതം, എന്റെ പേര് {name}. ഇന്നത്തെ മാർക്കറ്റ് സംഗ്രഹം, "
                     "ഏതെങ്കിലും ഓഹരിയുടെ വാർത്ത, അല്ലെങ്കിൽ നിങ്ങളുടെ സാമ്പിൾ പോർട്ട്ഫോളിയോ വേണോ? ഇവിടെയുള്ള "
                     "എല്ലാ വിലകളും ഈ ഡെമോയ്ക്കുള്ള സാമ്പിൾ ഡാറ്റയാണ്.",
        "marathi": "निवेश वार्ता मार्केट लाइनवर आपलं स्वागत आहे, माझं नाव {name}. आजचा बाजाराचा आढावा, एखाद्या शेअरची "
                   "बातमी, की तुमचा सॅम्पल पोर्टफोलिओ ऐकायचा आहे? इथल्या सगळ्या किमती या डेमोसाठीचा सॅम्पल डेटा आहे.",
        "punjabi": "ਨਿਵੇਸ਼ ਵਾਰਤਾ ਮਾਰਕੀਟ ਲਾਈਨ ਵਿੱਚ ਤੁਹਾਡਾ ਸਵਾਗਤ ਹੈ, ਮੇਰਾ ਨਾਮ {name} ਹੈ। ਅੱਜ ਦਾ ਮਾਰਕੀਟ ਸਾਰ, ਕਿਸੇ "
                   "ਸ਼ੇਅਰ ਦੀ ਖ਼ਬਰ, ਜਾਂ ਤੁਹਾਡਾ ਸੈਂਪਲ ਪੋਰਟਫੋਲੀਓ ਸੁਣਨਾ ਹੈ? ਇੱਥੇ ਸਾਰੀਆਂ ਕੀਮਤਾਂ ਇਸ ਡੈਮੋ ਲਈ ਸੈਂਪਲ ਡਾਟਾ "
                   "ਹਨ।",
        "urdu": "निवेश वार्ता मार्केट लाइन में ख़ुश आमदीद, मेरा नाम {name} है। आज के बाज़ार का ख़ुलासा, किसी शेयर की ख़बर, "
                "या आपका सैंपल पोर्टफ़ोलियो सुनना है? यहाँ की तमाम क़ीमतें इस डेमो का सैंपल डेटा हैं।",
    },
    "sample-cars": {
        "spanish": "Hola, soy {name}, de Chakra Cars. Usted publicó su coche en venta con nosotros. ¿Tiene dos minutos "
                   "para unas preguntas y así reservar una inspección gratuita?",
        "french": "Bonjour, ici {name}, de Chakra Cars. Vous avez mis votre voiture en vente chez nous. Avez-vous deux "
                  "minutes pour quelques questions, afin de réserver une inspection gratuite ?",
        "italian": "Buongiorno, sono {name}, di Chakra Cars. Ha messo in vendita la sua auto con noi. Ha due minuti per "
                   "qualche domanda, così prenotiamo un'ispezione gratuita?",
        "portuguese": "Olá, aqui é {name}, da Chakra Cars. Você anunciou o seu carro para venda com a gente. Tem dois "
                      "minutos para algumas perguntas, para agendarmos uma vistoria gratuita?",
        "kannada": "ನಮಸ್ಕಾರ, ನನ್ನ ಹೆಸರು {name}, ಚಕ್ರ ಕಾರ್ಸ್ ಕಡೆಯಿಂದ. ನೀವು ನಿಮ್ಮ ಕಾರನ್ನು ಮಾರಾಟಕ್ಕೆ ನಮ್ಮಲ್ಲಿ ಲಿಸ್ಟ್ "
                   "ಮಾಡಿದ್ದೀರಿ. ಉಚಿತ ತಪಾಸಣೆ ಬುಕ್ ಮಾಡಲು, ಕೆಲವು ಪ್ರಶ್ನೆಗಳಿಗೆ ಎರಡು ನಿಮಿಷ ಸಮಯ ಇದೆಯೇ?",
        "gujarati": "નમસ્તે, મારું નામ {name} છે, ચક્ર કાર્સ તરફથી. તમે તમારી કાર વેચવા માટે અમારી પાસે લિસ્ટ કરી હતી. "
                    "મફત ઇન્સ્પેક્શન બુક કરવા, થોડા પ્રશ્નો માટે બે મિનિટ છે?",
        "malayalam": "നമസ്കാരം, എന്റെ പേര് {name}, ചക്ര കാർസിൽ നിന്നാണ്. നിങ്ങളുടെ കാർ വിൽക്കാൻ ഞങ്ങളുടെ അടുത്ത് "
                     "ലിസ്റ്റ് ചെയ്തിരുന്നല്ലോ. സൗജന്യ പരിശോധന ബുക്ക് ചെയ്യാൻ, കുറച്ച് ചോദ്യങ്ങൾക്ക് രണ്ട് മിനിറ്റ് "
                     "സമയമുണ്ടോ?",
        "marathi": "नमस्कार, माझं नाव {name}, चक्र कार्सकडून. तुम्ही तुमची गाडी विक्रीसाठी आमच्याकडे लिस्ट केली होती. मोफत "
                   "तपासणी बुक करण्यासाठी, काही प्रश्नांसाठी दोन मिनिटं आहेत का?",
        "punjabi": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਮੇਰਾ ਨਾਮ {name} ਹੈ, ਚੱਕਰ ਕਾਰਜ਼ ਵੱਲੋਂ। ਤੁਸੀਂ ਆਪਣੀ ਕਾਰ ਵੇਚਣ ਲਈ ਸਾਡੇ ਕੋਲ ਲਿਸਟ ਕੀਤੀ "
                   "ਸੀ। ਮੁਫ਼ਤ ਇੰਸਪੈਕਸ਼ਨ ਬੁੱਕ ਕਰਨ ਲਈ, ਕੁਝ ਸਵਾਲਾਂ ਵਾਸਤੇ ਦੋ ਮਿੰਟ ਹਨ?",
        "urdu": "आदाब, मेरा नाम {name} है, चक्र कार्स से। आपने अपनी गाड़ी बेचने के लिए हमारे यहाँ लिस्ट की थी। मुफ़्त "
                "इंस्पेक्शन बुक करने के लिए, क्या चंद सवालों के लिए दो मिनट हैं?",
    },
    "sample-community": {
        "spanish": "Hola, soy {name}, de la comunidad Product Adda. Este sábado tenemos un encuentro de producto en "
                   "Bengaluru. ¿Puedo contarle sobre él y hacerle tres preguntas rápidas de una encuesta?",
        "french": "Bonjour, ici {name}, de la communauté Product Adda. Nous organisons une rencontre produit à Bengaluru "
                  "ce samedi. Puis-je vous en parler et vous poser trois questions rapides ?",
        "italian": "Ciao, sono {name}, della community Product Adda. Sabato abbiamo un incontro di prodotto a "
                   "Bengaluru. Posso parlargliene e farle tre domande veloci di un sondaggio?",
        "portuguese": "Olá, aqui é {name}, da comunidade Product Adda. Neste sábado temos um encontro de produto em "
                      "Bengaluru. Posso contar sobre ele e fazer três perguntas rápidas de uma pesquisa?",
        "kannada": "ನಮಸ್ಕಾರ, ನನ್ನ ಹೆಸರು {name}, ಪ್ರಾಡಕ್ಟ್ ಅಡ್ಡಾ ಸಮುದಾಯದಿಂದ. ಈ ಶನಿವಾರ ಬೆಂಗಳೂರಿನಲ್ಲಿ ನಮ್ಮ ಪ್ರಾಡಕ್ಟ್ "
                   "ಮೀಟಪ್ ಇದೆ. ಅದರ ಬಗ್ಗೆ ಹೇಳಿ, ಮೂರು ಚಿಕ್ಕ ಸರ್ವೆ ಪ್ರಶ್ನೆಗಳನ್ನು ಕೇಳಬಹುದೇ?",
        "gujarati": "નમસ્તે, મારું નામ {name} છે, પ્રોડક્ટ અડ્ડા કમ્યુનિટી તરફથી. આ શનિવારે બેંગલુરુમાં અમારી પ્રોડક્ટ "
                    "મીટઅપ છે. તેના વિશે કહું, અને ત્રણ ઝડપી સર્વે પ્રશ્નો પૂછું?",
        "malayalam": "നമസ്കാരം, എന്റെ പേര് {name}, പ്രോഡക്ട് അഡ്ഡ കമ്മ്യൂണിറ്റിയിൽ നിന്നാണ്. ഈ ശനിയാഴ്ച "
                     "ബെംഗളൂരുവിൽ ഞങ്ങളുടെ ഒരു പ്രോഡക്ട് മീറ്റപ്പ് ഉണ്ട്. അതിനെക്കുറിച്ച് പറയട്ടെ, മൂന്ന് ചെറിയ "
                     "സർവേ ചോദ്യങ്ങളും ചോദിക്കട്ടെ?",
        "marathi": "नमस्कार, माझं नाव {name}, प्रॉडक्ट अड्डा कम्युनिटीकडून. या शनिवारी बंगळुरूमध्ये आमचा प्रॉडक्ट मीटअप "
                   "आहे. त्याबद्दल सांगू, आणि तीन छोटे सर्व्हे प्रश्न विचारू?",
        "punjabi": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਮੇਰਾ ਨਾਮ {name} ਹੈ, ਪ੍ਰੋਡਕਟ ਅੱਡਾ ਕਮਿਊਨਿਟੀ ਵੱਲੋਂ। ਇਸ ਸ਼ਨੀਵਾਰ ਬੈਂਗਲੁਰੂ ਵਿੱਚ ਸਾਡੀ "
                   "ਪ੍ਰੋਡਕਟ ਮੀਟਅੱਪ ਹੈ। ਕੀ ਉਸ ਬਾਰੇ ਦੱਸਾਂ, ਅਤੇ ਤਿੰਨ ਛੋਟੇ ਸਰਵੇ ਸਵਾਲ ਪੁੱਛਾਂ?",
        "urdu": "आदाब, मेरा नाम {name} है, प्रोडक्ट अड्डा कम्युनिटी से। इस सनीचर को बेंगलुरु में हमारी प्रोडक्ट मीटअप है। "
                "उसके बारे में बताऊँ, और तीन मुख़्तसर सर्वे सवाल पूछूँ?",
    },
    "sample-it": {
        "spanish": "Mesa de ayuda de TI de Meridian Logistics, le atiende {name}. ¿En qué puedo ayudarle hoy? En esta "
                   "demostración, los sistemas de tickets y de directorio son simulados.",
        "french": "Support informatique de Meridian Logistics, ici {name}. Comment puis-je vous aider aujourd'hui ? "
                  "Pour cette démo, les systèmes de tickets et d'annuaire sont simulés.",
        "italian": "Helpdesk informatico di Meridian Logistics, sono {name}. Come posso aiutarla oggi? In questa demo, "
                   "i sistemi di ticket e di rubrica sono simulati.",
        "portuguese": "Suporte de TI da Meridian Logistics, aqui é {name}. Como posso ajudar hoje? Nesta demonstração, "
                      "os sistemas de chamados e de diretório são simulados.",
        "kannada": "ಮೆರಿಡಿಯನ್ ಲಾಜಿಸ್ಟಿಕ್ಸ್ ಐಟಿ ಹೆಲ್ಪ್ ಡೆಸ್ಕ್, ನನ್ನ ಹೆಸರು {name}. ಇಂದು ಏನು ಸಮಸ್ಯೆ, ಹೇಳಿ. ಈ "
                   "ಡೆಮೋದಲ್ಲಿ ಟಿಕೆಟಿಂಗ್ ಮತ್ತು ಡೈರೆಕ್ಟರಿ ವ್ಯವಸ್ಥೆಗಳು ಅನುಕರಣೆ ಮಾತ್ರ.",
        "gujarati": "મેરિડિયન લોજિસ્ટિક્સ આઇટી હેલ્પડેસ્ક, મારું નામ {name} છે. કહો, આજે શું સમસ્યા છે? આ ડેમોમાં "
                    "ટિકિટિંગ અને ડિરેક્ટરી સિસ્ટમ સિમ્યુલેટેડ છે.",
        "malayalam": "മെറിഡിയൻ ലോജിസ്റ്റിക്സ് ഐടി ഹെൽപ്പ് ഡെസ്ക്, എന്റെ പേര് {name}. ഇന്ന് എന്താണ് പ്രശ്നം, പറയൂ. "
                     "ഈ ഡെമോയിൽ ടിക്കറ്റിംഗ്, ഡയറക്ടറി സംവിധാനങ്ങൾ സിമുലേറ്റ് ചെയ്തതാണ്.",
        "marathi": "मेरिडियन लॉजिस्टिक्स आयटी हेल्पडेस्क, माझं नाव {name}. सांगा, आज काय अडचण आहे? या डेमोमध्ये तिकीटिंग "
                   "आणि डिरेक्टरी सिस्टीम सिम्युलेटेड आहेत.",
        "punjabi": "ਮੈਰੀਡੀਅਨ ਲੌਜਿਸਟਿਕਸ ਆਈਟੀ ਹੈਲਪਡੈਸਕ, ਮੇਰਾ ਨਾਮ {name} ਹੈ। ਦੱਸੋ, ਅੱਜ ਕੀ ਸਮੱਸਿਆ ਹੈ? ਇਸ ਡੈਮੋ ਵਿੱਚ "
                   "ਟਿਕਟਿੰਗ ਅਤੇ ਡਾਇਰੈਕਟਰੀ ਸਿਸਟਮ ਸਿਮੂਲੇਟਿਡ ਹਨ।",
        "urdu": "मेरिडियन लॉजिस्टिक्स आईटी हेल्पडेस्क, मेरा नाम {name} है। फ़रमाइए, आज क्या मसला है? इस डेमो में टिकटिंग "
                "और डायरेक्टरी सिस्टम असली नहीं हैं।",
    },
    "sample-edtech": {
        "spanish": "Hola, soy {name}, de Akshar Learning. Usted mostró interés en nuestro curso de análisis de datos. ¿Es "
                   "buen momento para una charla rápida?",
        "french": "Bonjour, ici {name}, d'Akshar Learning. Vous avez manifesté de l'intérêt pour notre formation en "
                  "analyse de données. Est-ce un bon moment pour un court échange ?",
        "italian": "Buongiorno, sono {name}, di Akshar Learning. Ha mostrato interesse per il nostro corso di analisi "
                   "dei dati. È un buon momento per due parole?",
        "portuguese": "Olá, aqui é {name}, da Akshar Learning. Você demonstrou interesse no nosso curso de análise de "
                      "dados. É um bom momento para uma conversa rápida?",
        "kannada": "ನಮಸ್ಕಾರ, ನನ್ನ ಹೆಸರು {name}, ಅಕ್ಷರ ಲರ್ನಿಂಗ್ ಕಡೆಯಿಂದ. ನಮ್ಮ ಡೇಟಾ ಅನಾಲಿಟಿಕ್ಸ್ ಕೋರ್ಸ್ ಬಗ್ಗೆ ನೀವು "
                   "ಆಸಕ್ತಿ ತೋರಿಸಿದ್ದೀರಿ. ಈಗ ಎರಡು ನಿಮಿಷ ಮಾತನಾಡಬಹುದೇ?",
        "gujarati": "નમસ્તે, મારું નામ {name} છે, અક્ષર લર્નિંગ તરફથી. તમે અમારા ડેટા એનાલિટિક્સ કોર્સમાં રસ બતાવ્યો "
                    "હતો. અત્યારે બે મિનિટ વાત થઈ શકે?",
        "malayalam": "നമസ്കാരം, എന്റെ പേര് {name}, അക്ഷര ലേണിംഗിൽ നിന്നാണ്. ഞങ്ങളുടെ ഡാറ്റ അനലിറ്റിക്സ് കോഴ്സിൽ "
                     "നിങ്ങൾ താല്പര്യം കാണിച്ചിരുന്നു. ഇപ്പോൾ രണ്ട് മിനിറ്റ് സംസാരിക്കാമോ?",
        "marathi": "नमस्कार, माझं नाव {name}, अक्षर लर्निंगकडून. तुम्ही आमच्या डेटा अनालिटिक्स कोर्समध्ये रस दाखवला होता. "
                   "आत्ता दोन मिनिटं बोलता येईल का?",
        "punjabi": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਮੇਰਾ ਨਾਮ {name} ਹੈ, ਅਕਸ਼ਰ ਲਰਨਿੰਗ ਵੱਲੋਂ। ਤੁਸੀਂ ਸਾਡੇ ਡਾਟਾ ਐਨਾਲਿਟਿਕਸ ਕੋਰਸ ਵਿੱਚ "
                   "ਦਿਲਚਸਪੀ ਦਿਖਾਈ ਸੀ। ਕੀ ਹੁਣ ਦੋ ਮਿੰਟ ਗੱਲ ਹੋ ਸਕਦੀ ਹੈ?",
        "urdu": "आदाब, मेरा नाम {name} है, अक्षर लर्निंग से। आपने हमारे डेटा एनालिटिक्स कोर्स में दिलचस्पी ज़ाहिर की थी। "
                "क्या अभी दो मिनट बात हो सकती है?",
    },
    "sample-health": {
        "spanish": "Gracias por llamar a Arogya Care Clinic, le atiende {name}. Puedo ayudarle con citas, horarios de "
                   "los médicos y tarifas. Si es una emergencia médica, llame ahora mismo al uno uno dos.",
        "french": "Merci d'avoir appelé Arogya Care Clinic, ici {name}. Je peux vous aider pour les rendez-vous, les "
                  "horaires des médecins et les tarifs. En cas d'urgence médicale, appelez tout de suite le un un deux.",
        "italian": "Grazie per aver chiamato Arogya Care Clinic, sono {name}. Posso aiutarla con appuntamenti, orari dei "
                   "medici e tariffe. Se è un'emergenza medica, chiami subito l'uno uno due.",
        "portuguese": "Agradecemos a sua ligação para a Arogya Care Clinic, aqui é {name}. Posso ajudar com consultas, "
                      "horários dos médicos e valores. Se for uma emergência médica, ligue agora mesmo para o um um "
                      "dois.",
        "kannada": "ಆರೋಗ್ಯ ಕೇರ್ ಕ್ಲಿನಿಕ್ಕಿಗೆ ಕರೆ ಮಾಡಿದ್ದಕ್ಕೆ ಧನ್ಯವಾದಗಳು, ನನ್ನ ಹೆಸರು {name}. ಅಪಾಯಿಂಟ್ಮೆಂಟ್, ವೈದ್ಯರ "
                   "ಸಮಯ ಮತ್ತು ಶುಲ್ಕದ ಬಗ್ಗೆ ಸಹಾಯ ಮಾಡಬಲ್ಲೆ. ಇದು ವೈದ್ಯಕೀಯ ತುರ್ತು ಪರಿಸ್ಥಿತಿಯಾಗಿದ್ದರೆ, ಈಗಲೇ ಒಂದು "
                   "ಒಂದು ಎರಡಕ್ಕೆ ಕರೆ ಮಾಡಿ.",
        "gujarati": "આરોગ્ય કેર ક્લિનિકમાં ફોન કરવા બદલ આભાર, મારું નામ {name} છે. એપોઇન્ટમેન્ટ, ડોક્ટરના સમય અને ફી વિશે "
                    "મદદ મળી શકે છે. જો તબીબી ઇમરજન્સી હોય, તો હમણાં જ એક એક બે પર ફોન કરો.",
        "malayalam": "ആരോഗ്യ കെയർ ക്ലിനിക്കിലേക്ക് വിളിച്ചതിന് നന്ദി, എന്റെ പേര് {name}. അപ്പോയിന്റ്മെന്റ്, "
                     "ഡോക്ടർമാരുടെ സമയം, ഫീസ് എന്നിവയിൽ സഹായിക്കാം. ഇതൊരു മെഡിക്കൽ എമർജൻസി ആണെങ്കിൽ, ഉടൻ തന്നെ "
                     "ഒന്ന് ഒന്ന് രണ്ട് എന്ന നമ്പറിൽ വിളിക്കൂ.",
        "marathi": "आरोग्य केअर क्लिनिकला फोन केल्याबद्दल धन्यवाद, माझं नाव {name}. अपॉइंटमेंट, डॉक्टरांच्या वेळा आणि फी "
                   "याबद्दल मदत मिळेल. वैद्यकीय आणीबाणी असेल, तर लगेच एक एक दोन वर फोन करा.",
        "punjabi": "ਆਰੋਗਿਆ ਕੇਅਰ ਕਲੀਨਿਕ ਵਿੱਚ ਫ਼ੋਨ ਕਰਨ ਲਈ ਧੰਨਵਾਦ, ਮੇਰਾ ਨਾਮ {name} ਹੈ। ਅਪੌਇੰਟਮੈਂਟ, ਡਾਕਟਰਾਂ ਦੇ ਸਮੇਂ ਅਤੇ "
                   "ਫ਼ੀਸ ਬਾਰੇ ਮਦਦ ਮਿਲ ਸਕਦੀ ਹੈ। ਜੇ ਮੈਡੀਕਲ ਐਮਰਜੈਂਸੀ ਹੈ, ਤਾਂ ਹੁਣੇ ਇੱਕ ਇੱਕ ਦੋ ਤੇ ਫ਼ੋਨ ਕਰੋ।",
        "urdu": "आरोग्य केयर क्लिनिक में फ़ोन करने का शुक्रिया, मेरा नाम {name} है। अपॉइंटमेंट, डॉक्टरों के औक़ात और फ़ीस "
                "के बारे में मदद हो सकती है। अगर मेडिकल इमरजेंसी है, तो फ़ौरन एक एक दो पर फ़ोन कीजिए।",
    },
    "sample-hiring-sde": {
        "spanish": "Hola, soy {name}, del equipo de selección de Kestrel Labs. Gracias por postularse a nuestro puesto "
                   "de ingeniería de desarrollo de software. ¿Tiene unos diez minutos para una primera entrevista "
                   "rápida?",
        "french": "Bonjour, ici {name}, de l'équipe recrutement de Kestrel Labs. Merci d'avoir postulé à notre poste "
                  "d'ingénierie en développement logiciel. Avez-vous une dizaine de minutes pour un premier entretien "
                  "rapide ?",
        "italian": "Buongiorno, sono {name}, del team di selezione di Kestrel Labs. Grazie per la candidatura al ruolo "
                   "di Software Development Engineer. Ha una decina di minuti per un rapido primo colloquio?",
        "portuguese": "Olá, aqui é {name}, da equipe de recrutamento da Kestrel Labs. Agradecemos a sua candidatura "
                      "para a vaga de Engenharia de Desenvolvimento de Software. Você tem uns dez minutos para uma "
                      "primeira entrevista rápida?",
        "kannada": "ನಮಸ್ಕಾರ, ನನ್ನ ಹೆಸರು {name}, ಕೆಸ್ಟ್ರಲ್ ಲ್ಯಾಬ್ಸ್ ನೇಮಕಾತಿ ತಂಡದಿಂದ. ನಮ್ಮ ಸಾಫ್ಟ್ವೇರ್ ಡೆವಲಪ್ಮೆಂಟ್ "
                   "ಇಂಜಿನಿಯರ್ ಹುದ್ದೆಗೆ ಅರ್ಜಿ ಹಾಕಿದ್ದಕ್ಕೆ ಧನ್ಯವಾದಗಳು. ಮೊದಲ ಸುತ್ತಿನ ಚಿಕ್ಕ ಸಂದರ್ಶನಕ್ಕೆ ಸುಮಾರು ಹತ್ತು "
                   "ನಿಮಿಷ ಸಮಯ ಇದೆಯೇ?",
        "gujarati": "નમસ્તે, મારું નામ {name} છે, કેસ્ટ્રલ લેબ્સની ભરતી ટીમ તરફથી. અમારા સોફ્ટવેર ડેવલપમેન્ટ એન્જિનિયરના "
                    "પદ માટે અરજી કરવા બદલ આભાર. પહેલા રાઉન્ડના ટૂંકા ઇન્ટરવ્યૂ માટે લગભગ દસ મિનિટ છે?",
        "malayalam": "നമസ്കാരം, എന്റെ പേര് {name}, കെസ്ട്രൽ ലാബ്സ് റിക്രൂട്ട്മെന്റ് ടീമിൽ നിന്നാണ്. ഞങ്ങളുടെ "
                     "സോഫ്റ്റ്വെയർ ഡെവലപ്മെന്റ് എഞ്ചിനീയർ തസ്തികയിലേക്ക് അപേക്ഷിച്ചതിന് നന്ദി. ആദ്യ റൗണ്ടിലെ ചെറിയ "
                     "ഒരു ഇന്റർവ്യൂവിനായി ഏകദേശം പത്ത് മിനിറ്റ് സമയമുണ്ടോ?",
        "marathi": "नमस्कार, माझं नाव {name}, केस्ट्रल लॅब्सच्या भरती टीमकडून. आमच्या सॉफ्टवेअर डेव्हलपमेंट इंजिनिअर पदासाठी "
                   "अर्ज केल्याबद्दल धन्यवाद. पहिल्या फेरीच्या छोट्या मुलाखतीसाठी साधारण दहा मिनिटं आहेत का?",
        "punjabi": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਮੇਰਾ ਨਾਮ {name} ਹੈ, ਕੈਸਟ੍ਰਲ ਲੈਬਜ਼ ਦੀ ਭਰਤੀ ਟੀਮ ਵੱਲੋਂ। ਸਾਡੇ ਸੌਫਟਵੇਅਰ ਡਿਵੈਲਪਮੈਂਟ "
                   "ਇੰਜੀਨੀਅਰ ਅਹੁਦੇ ਲਈ ਅਰਜ਼ੀ ਦੇਣ ਲਈ ਧੰਨਵਾਦ। ਪਹਿਲੇ ਰਾਊਂਡ ਦੀ ਛੋਟੀ ਇੰਟਰਵਿਊ ਲਈ ਲਗਭਗ ਦਸ ਮਿੰਟ ਹਨ?",
        "urdu": "आदाब, मेरा नाम {name} है, केस्ट्रल लैब्स की भर्ती टीम से। हमारे सॉफ़्टवेयर डेवलपमेंट इंजीनियर के ओहदे के लिए "
                "दरख़्वास्त देने का शुक्रिया। क्या पहले राउंड के मुख़्तसर इंटरव्यू के लिए तक़रीबन दस मिनट हैं?",
    },
}

# Gender-neutral fixed lines per extra language (custom agents speak as either gender, so no self-forms here).
FAREWELL = {
    "spanish": "Gracias por su tiempo. ¡Hasta luego!",
    "french": "Merci pour votre temps. Au revoir !",
    "italian": "Grazie per il suo tempo. Arrivederci!",
    "portuguese": "Agradecemos o seu tempo. Até logo!",
    "kannada": "ನಿಮ್ಮ ಸಮಯಕ್ಕೆ ಧನ್ಯವಾದಗಳು. ನಮಸ್ಕಾರ!",
    "gujarati": "તમારા સમય બદલ આભાર. આવજો!",
    "malayalam": "നിങ്ങളുടെ സമയത്തിന് നന്ദി. നമസ്കാരം!",
    "marathi": "तुमच्या वेळेबद्दल धन्यवाद. नमस्कार!",
    "punjabi": "ਤੁਹਾਡੇ ਸਮੇਂ ਲਈ ਧੰਨਵਾਦ। ਸਤ ਸ੍ਰੀ ਅਕਾਲ!",
    "urdu": "आपके वक़्त का शुक्रिया। ख़ुदा हाफ़िज़!",
}
FILLERS = {
    "spanish": ["Un momento, por favor.", "Claro, deme un segundo.", "Déjeme revisarlo."],
    "french": ["Un instant, s'il vous plaît.", "Bien sûr, une seconde.", "Je regarde cela."],
    "italian": ["Un momento, per favore.", "Certo, mi dia un secondo.", "Controllo subito."],
    "portuguese": ["Um momento, por favor.", "Claro, só um segundo.", "Deixa eu verificar isso."],
    "kannada": ["ಒಂದು ಕ್ಷಣ, ದಯವಿಟ್ಟು.", "ಸರಿ, ಒಂದು ಸೆಕೆಂಡ್.", "ಈಗಲೇ ನೋಡುತ್ತೇನೆ."],
    "gujarati": ["એક ક્ષણ, જરા રાહ જુઓ.", "હા, એક સેકન્ડ.", "હમણાં જોઈએ."],
    "malayalam": ["ഒരു നിമിഷം.", "ശരി, ഒരു സെക്കൻഡ്.", "ഇപ്പോൾ നോക്കാം."],
    "marathi": ["एक क्षण, थांबा.", "हो, एक सेकंद.", "आत्ता बघूया."],
    "punjabi": ["ਇੱਕ ਪਲ ਜੀ।", "ਜੀ, ਇੱਕ ਸਕਿੰਟ।", "ਹੁਣੇ ਦੇਖਦੇ ਹਾਂ।"],
    "urdu": ["जी, बस एक लम्हा।", "एक सेकंड, देखते हैं।", "जी, अभी बताते हैं।"],
}
APOLOGY = {
    "spanish": "Disculpe, tengo un problema en este momento. ¿Puede repetirlo?",
    "french": "Pardon, j'ai un petit souci en ce moment. Pouvez-vous répéter ?",
    "italian": "Mi scusi, ho un problema in questo momento. Può ripetere?",
    "portuguese": "Desculpe, estou com um problema agora. Pode repetir?",
    "kannada": "ಕ್ಷಮಿಸಿ, ಈಗ ಸ್ವಲ್ಪ ತೊಂದರೆ ಆಗುತ್ತಿದೆ. ದಯವಿಟ್ಟು ಮತ್ತೊಮ್ಮೆ ಹೇಳುತ್ತೀರಾ?",
    "gujarati": "માફ કરજો, અત્યારે થોડી તકલીફ છે. ફરીથી કહેશો?",
    "malayalam": "ക്ഷമിക്കണം, ഇപ്പോൾ ചെറിയൊരു പ്രശ്നമുണ്ട്. ഒന്നുകൂടി പറയാമോ?",
    "marathi": "माफ करा, आत्ता थोडी अडचण येत आहे. पुन्हा सांगाल का?",
    "punjabi": "ਮਾਫ਼ ਕਰਨਾ, ਹੁਣ ਥੋੜ੍ਹੀ ਦਿੱਕਤ ਆ ਰਹੀ ਹੈ। ਕੀ ਤੁਸੀਂ ਦੁਬਾਰਾ ਦੱਸੋਗੇ?",
    "urdu": "माफ़ कीजिए, अभी थोड़ी दिक़्क़त हो रही है। क्या आप फिर से बताएँगे?",
}
