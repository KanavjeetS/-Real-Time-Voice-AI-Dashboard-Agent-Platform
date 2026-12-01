"""
Generate deterministic 300-utterance held-out intent dataset.

NO external API calls — uses template-based synthesis with random.seed().
Run once to produce evals/data/intent_heldout_300.jsonl.

Usage: python evals/generate_dataset.py
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path
from typing import Any

SEED = 20261129
OUT = Path(__file__).parent / "data" / "intent_heldout_300.jsonl"

INTENTS = [
    "interested",
    "confused",
    "angry",
    "spam_invalid",
    "high_ticket",
    "callback",
    "not_interested",
    "neutral",
]

# Template utterances per intent per language
# Each list has ≥15 templates; we sample 12-13 per intent per language
TEMPLATES: dict[str, dict[str, list[str]]] = {
    "interested": {
        "en": [
            "Yes I am interested in a home loan",
            "Tell me more about the loan",
            "I want to apply for a personal loan",
            "What are the interest rates for home loans",
            "I would like to take a loan of 10 lakhs",
            "Please send me the details",
            "I am looking for a loan to buy a house",
            "Can you explain the EMI structure",
            "I need a loan urgently for my business",
            "Yes please go ahead and explain",
            "I am very much interested, please proceed",
            "What documents do I need for the loan",
            "How long does the approval take",
            "I want to know more about gold loans",
            "Yes I want to apply right now",
        ],
        "hi": [
            "हाँ मुझे होम लोन में रुचि है",
            "लोन के बारे में अधिक बताइए",
            "मैं पर्सनल लोन लेना चाहता हूँ",
            "होम लोन की ब्याज दर क्या है",
            "मुझे दस लाख का लोन चाहिए",
            "कृपया विवरण भेजिए",
            "घर खरीदने के लिए लोन चाहिए",
            "EMI संरचना समझाइए",
            "मुझे अपने व्यवसाय के लिए तुरंत लोन चाहिए",
            "हाँ बताइए आगे",
            "मैं बहुत रुचि रखता हूँ, आगे बढ़िए",
            "लोन के लिए कौन से दस्तावेज़ चाहिए",
            "अप्रूवल में कितना समय लगता है",
            "गोल्ड लोन के बारे में बताइए",
            "हाँ मैं अभी आवेदन करना चाहता हूँ",
        ],
        "hinglish": [
            "Yes mujhe home loan mein interest hai",
            "Loan ke baare mein aur batao",
            "Main personal loan lena chahta hoon",
            "Home loan ki interest rate kya hai",
            "Mujhe das lakh ka loan chahiye",
            "Please details send karo",
            "Ghar khareedne ke liye loan chahiye",
            "EMI structure explain karo",
            "Business ke liye urgent loan chahiye",
            "Haan aage batao",
            "Main bahut interested hoon, please proceed karo",
            "Loan ke liye kya documents chahiye",
            "Approval mein kitna time lagta hai",
            "Gold loan ke baare mein batao",
            "Haan main abhi apply karna chahta hoon",
        ],
    },
    "confused": {
        "en": [
            "I am not sure what this is about",
            "Could you please repeat that",
            "I did not understand what you said",
            "What kind of loan are you talking about",
            "Who are you calling from",
            "I am confused about the interest rate",
            "What does EMI mean exactly",
            "Can you explain that again please",
            "I am not clear on the terms",
            "What is the processing fee",
            "How does this work exactly",
            "I am a bit lost here, please clarify",
            "What is the difference between fixed and floating rate",
            "I do not understand the eligibility criteria",
            "Sorry I missed that, can you say it again",
        ],
        "hi": [
            "मुझे समझ नहीं आया यह किस बारे में है",
            "क्या आप दोबारा बता सकते हैं",
            "मैंने समझा नहीं आपने क्या कहा",
            "आप किस प्रकार के लोन की बात कर रहे हैं",
            "आप किस कंपनी से बोल रहे हैं",
            "ब्याज दर के बारे में मैं confused हूँ",
            "EMI का मतलब क्या होता है",
            "कृपया फिर से समझाइए",
            "शर्तें मुझे स्पष्ट नहीं हैं",
            "प्रोसेसिंग फीस क्या है",
            "यह ठीक कैसे काम करता है",
            "मैं थोड़ा confused हूँ, स्पष्ट करें",
            "फिक्स्ड और फ्लोटिंग रेट में क्या अंतर है",
            "पात्रता मानदंड समझ नहीं आए",
            "माफ़ करें मुझे छूट गया, दोबारा कहें",
        ],
        "hinglish": [
            "Mujhe samajh nahi aaya yeh kiske baare mein hai",
            "Kya aap dobara bata sakte hain",
            "Maine samjha nahi aapne kya kaha",
            "Aap kis type ke loan ki baat kar rahe hain",
            "Aap kahan se bol rahe hain",
            "Interest rate ke baare mein main confused hoon",
            "EMI ka matlab kya hota hai",
            "Please fir se explain karo",
            "Terms mujhe clear nahi hain",
            "Processing fee kya hai",
            "Yeh exactly kaise kaam karta hai",
            "Main thoda lost hoon, please clarify karo",
            "Fixed aur floating rate mein kya difference hai",
            "Eligibility criteria samajh nahi aaye",
            "Sorry main miss kar gaya, phir se bolo",
        ],
    },
    "angry": {
        "en": [
            "Stop calling me I am very busy",
            "Why do you keep calling me every day",
            "I told you last time not to call",
            "This is harassment, I will complain",
            "I am very angry right now do not bother me",
            "Remove my number from your database",
            "I do not want any loan, stop calling",
            "You people are very irritating",
            "I am going to file a complaint against you",
            "Do not call me ever again",
            "This is the fifth time you have called today",
            "I find this very rude and intrusive",
            "Talk to my manager about this",
            "I will report you to TRAI",
            "Leave me alone I am not interested",
        ],
        "hi": [
            "मुझे फोन करना बंद करो मैं बहुत व्यस्त हूँ",
            "आप रोज़ क्यों फोन करते हैं",
            "मैंने पिछली बार भी मना किया था",
            "यह harassment है, मैं शिकायत करूँगा",
            "मैं अभी बहुत गुस्से में हूँ परेशान मत करो",
            "मेरा नंबर अपने डेटाबेस से हटाइए",
            "मुझे कोई लोन नहीं चाहिए, फोन बंद करो",
            "आप लोग बहुत परेशान करते हैं",
            "मैं आपके खिलाफ शिकायत दर्ज करूँगा",
            "दोबारा कभी फोन मत करना",
            "आज पाँचवीं बार फोन कर रहे हैं",
            "यह बहुत अशिष्ट और दखलंदाजी है",
            "मेरे मैनेजर से बात करो",
            "मैं TRAI में रिपोर्ट करूँगा",
            "मुझे अकेला छोड़ो मुझे दिलचस्पी नहीं",
        ],
        "hinglish": [
            "Mujhe call karna band karo main bahut busy hoon",
            "Aap roz kyun call karte hain",
            "Maine pichhli baar bhi mana kiya tha",
            "Yeh harassment hai, main complaint karoonga",
            "Main abhi bahut gusse mein hoon disturb mat karo",
            "Mera number apne database se remove karo",
            "Mujhe koi loan nahi chahiye, calling band karo",
            "Aap log bahut irritating hain",
            "Main aapke khilaf complaint file karoonga",
            "Dobara kabhi call mat karna",
            "Aaj paanchveen baar call kar rahe hain",
            "Yeh bahut rude aur intrusive hai",
            "Mere manager se baat karo",
            "Main TRAI mein report karoonga",
            "Mujhe akela chod do mujhe interest nahi",
        ],
    },
    "spam_invalid": {
        "en": [
            "Wrong number please",
            "I think you have the wrong person",
            "There is no one by that name here",
            "This is a business number not personal",
            "Who gave you this number",
            "I never registered for any loan",
            "This number belongs to my elderly parent",
            "I am only fifteen years old",
            "Please verify your records this is incorrect",
            "I am calling from a payphone",
            "This is a temporary number I borrowed",
            "I have no idea what you are talking about",
            "My name is not on any loan application",
            "You have reached a school please do not call",
            "This is a hospital helpline not a personal number",
        ],
        "hi": [
            "गलत नंबर है कृपया",
            "मुझे लगता है आपने गलत व्यक्ति को फोन किया",
            "यहाँ इस नाम का कोई नहीं है",
            "यह एक व्यापारिक नंबर है व्यक्तिगत नहीं",
            "यह नंबर आपको किसने दिया",
            "मैंने कोई लोन के लिए पंजीकरण नहीं किया",
            "यह नंबर मेरे बुजुर्ग माता-पिता का है",
            "मैं केवल पंद्रह साल का हूँ",
            "अपने रिकॉर्ड जाँचें यह गलत है",
            "मैं सार्वजनिक फोन से बात कर रहा हूँ",
            "यह एक अस्थायी उधार का नंबर है",
            "मुझे नहीं पता आप क्या बात कर रहे हैं",
            "किसी लोन आवेदन पर मेरा नाम नहीं है",
            "आप एक स्कूल पर पहुँचे हैं कृपया फोन न करें",
            "यह अस्पताल की हेल्पलाइन है व्यक्तिगत नंबर नहीं",
        ],
        "hinglish": [
            "Wrong number hai please",
            "Lagta hai aapne galat person ko call kiya",
            "Yahan is naam ka koi nahi hai",
            "Yeh ek business number hai personal nahi",
            "Yeh number aapko kisne diya",
            "Maine kisi loan ke liye register nahi kiya",
            "Yeh number mere bade parents ka hai",
            "Main sirf pandrah saal ka hoon",
            "Apna record check karo yeh galat hai",
            "Main payphone se baat kar raha hoon",
            "Yeh ek temporary borrowed number hai",
            "Mujhe bilkul pata nahi aap kya baat kar rahe hain",
            "Kisi loan application pe mera naam nahi hai",
            "Aap ek school pe pahunche hain please call mat karo",
            "Yeh hospital helpline hai personal number nahi",
        ],
    },
    "high_ticket": {
        "en": [
            "I want a loan of fifty lakhs for my business",
            "I need a crore rupees loan immediately",
            "We are looking at a large commercial property loan",
            "I am a business owner needing working capital of thirty lakhs",
            "My requirement is a construction loan for two crores",
            "I want to invest in real estate and need a big loan",
            "We need funds for our startup, around forty lakhs",
            "I am interested in a business expansion loan above twenty five lakhs",
            "Looking for a loan above one crore for factory expansion",
            "I need urgent funding for a large order, about fifteen lakhs",
            "My company needs project finance of three crores",
            "I want to buy commercial property worth two crores",
            "Looking for a bulk loan for my restaurant chain",
            "I need high value funding for my export business",
            "Please connect me to your senior relationship manager for a big deal",
        ],
        "hi": [
            "मुझे अपने व्यवसाय के लिए पचास लाख का लोन चाहिए",
            "मुझे तुरंत एक करोड़ रुपये का लोन चाहिए",
            "हम एक बड़े वाणिज्यिक संपत्ति लोन की तलाश में हैं",
            "मैं एक व्यवसाय का मालिक हूँ और तीस लाख की कार्यशील पूंजी चाहिए",
            "मुझे दो करोड़ का निर्माण ऋण चाहिए",
            "मैं रियल एस्टेट में निवेश करना चाहता हूँ और बड़ा लोन चाहिए",
            "हमें अपने स्टार्टअप के लिए लगभग चालीस लाख चाहिए",
            "मुझे पच्चीस लाख से अधिक का बिज़नेस विस्तार लोन चाहिए",
            "कारखाने के विस्तार के लिए एक करोड़ से अधिक का लोन चाहिए",
            "बड़े ऑर्डर के लिए पंद्रह लाख का लोन चाहिए",
            "मेरी कंपनी को तीन करोड़ की प्रोजेक्ट फाइनेंस चाहिए",
            "दो करोड़ की कमर्शियल प्रॉपर्टी खरीदनी है",
            "मेरी रेस्तरां चेन के लिए बल्क लोन चाहिए",
            "निर्यात व्यवसाय के लिए बड़ी फंडिंग चाहिए",
            "बड़े डील के लिए अपने सीनियर मैनेजर से मिलाइए",
        ],
        "hinglish": [
            "Mujhe mere business ke liye pachaas lakh ka loan chahiye",
            "Mujhe turant ek crore rupees ka loan chahiye",
            "Hum ek bade commercial property loan ki talash mein hain",
            "Main ek business owner hoon aur tees lakh ki working capital chahiye",
            "Mujhe do crore ka construction loan chahiye",
            "Main real estate mein invest karna chahta hoon aur bada loan chahiye",
            "Humein apne startup ke liye lagbhag chalees lakh chahiye",
            "Mujhe pachees lakh se adhik ka business expansion loan chahiye",
            "Factory expansion ke liye ek crore se adhik ka loan chahiye",
            "Bade order ke liye pandrah lakh ka urgent loan chahiye",
            "Meri company ko teen crore ki project finance chahiye",
            "Do crore ki commercial property khareedni hai",
            "Mere restaurant chain ke liye bulk loan chahiye",
            "Export business ke liye high value funding chahiye",
            "Bade deal ke liye apne senior relationship manager se milao",
        ],
    },
    "callback": {
        "en": [
            "Can you call me back tomorrow morning",
            "I am in a meeting right now call back later",
            "Please call after six in the evening",
            "Call me next week Monday",
            "I will be free tomorrow after two PM",
            "Can you schedule a callback for me",
            "Call me again after lunch",
            "I am driving right now please call back in one hour",
            "Tomorrow evening would be a good time to talk",
            "Call me on Saturday morning please",
            "I need to discuss with my wife first call after Sunday",
            "Please call back after three days",
            "Call me at nine AM tomorrow",
            "I am busy today try me again tomorrow",
            "Can we reschedule this call for next week",
        ],
        "hi": [
            "क्या आप कल सुबह वापस फोन कर सकते हैं",
            "मैं अभी मीटिंग में हूँ बाद में फोन करें",
            "शाम छह बजे के बाद फोन करें",
            "अगले सोमवार को फोन करें",
            "कल दोपहर दो बजे के बाद मैं फ्री रहूँगा",
            "क्या आप मेरे लिए कॉलबैक शेड्यूल कर सकते हैं",
            "लंच के बाद दोबारा फोन करें",
            "मैं अभी ड्राइव कर रहा हूँ एक घंटे बाद फोन करें",
            "कल शाम बात करना ठीक रहेगा",
            "शनिवार सुबह फोन करें",
            "पहले अपनी पत्नी से बात करनी है रविवार के बाद फोन करें",
            "तीन दिन बाद फोन करें",
            "कल सुबह नौ बजे फोन करें",
            "आज व्यस्त हूँ कल कोशिश करें",
            "क्या हम इस कॉल को अगले हफ्ते के लिए पुनर्निर्धारित कर सकते हैं",
        ],
        "hinglish": [
            "Kya aap kal subah wapas call kar sakte hain",
            "Main abhi meeting mein hoon baad mein call karo",
            "Shaam chhe baje ke baad call karo",
            "Agle Monday ko call karo",
            "Kal dopahar do baje ke baad main free rahoonga",
            "Kya aap mere liye callback schedule kar sakte hain",
            "Lunch ke baad dobara call karo",
            "Main abhi drive kar raha hoon ek ghante baad call karo",
            "Kal evening mein baat karna theek rahega",
            "Saturday subah call karo",
            "Pehle apni wife se baat karni hai Sunday ke baad call karo",
            "Teen din baad call karo",
            "Kal subah nau baje call karo",
            "Aaj busy hoon kal try karo",
            "Kya hum is call ko agle hafte reschedule kar sakte hain",
        ],
    },
    "not_interested": {
        "en": [
            "I am not interested in any loan",
            "Please do not call me again",
            "I already have a loan with another bank",
            "We do not need any loans at this time",
            "My financial situation is fine I do not need help",
            "I am not looking for any financial products",
            "Remove my number from your calling list",
            "No thank you I am not interested",
            "I have no need for a loan right now",
            "I already sorted out my finances",
            "My company does not take loans",
            "We are debt free and want to stay that way",
            "I am retired and do not need a loan",
            "Please add me to your do not call list",
            "I am not interested and please do not contact me again",
        ],
        "hi": [
            "मुझे किसी लोन में कोई रुचि नहीं है",
            "कृपया दोबारा फोन न करें",
            "मेरा पहले से किसी बैंक में लोन है",
            "हमें अभी किसी लोन की जरूरत नहीं",
            "मेरी आर्थिक स्थिति ठीक है मुझे मदद नहीं चाहिए",
            "मैं कोई वित्तीय उत्पाद नहीं ढूँढ रहा",
            "मेरा नंबर अपनी कॉलिंग लिस्ट से हटाइए",
            "नहीं धन्यवाद मुझे दिलचस्पी नहीं",
            "मुझे अभी लोन की कोई जरूरत नहीं",
            "मैंने पहले ही अपनी वित्त व्यवस्था कर ली है",
            "मेरी कंपनी लोन नहीं लेती",
            "हम कर्जमुक्त हैं और ऐसे ही रहना चाहते हैं",
            "मैं सेवानिवृत्त हूँ और लोन नहीं चाहता",
            "कृपया मुझे अपनी डू नॉट कॉल लिस्ट में जोड़ें",
            "मुझे दिलचस्पी नहीं और दोबारा संपर्क न करें",
        ],
        "hinglish": [
            "Mujhe kisi bhi loan mein koi interest nahi hai",
            "Please dobara call mat karo",
            "Mera pehle se kisi bank mein loan hai",
            "Humein abhi kisi loan ki zaroorat nahi",
            "Meri financial situation theek hai mujhe help nahi chahiye",
            "Main koi financial product nahi dhundh raha",
            "Mera number apni calling list se remove karo",
            "Nahi shukriya mujhe interest nahi",
            "Mujhe abhi loan ki koi zaroorat nahi",
            "Maine pehle hi apna finance sort kar liya hai",
            "Meri company loan nahi leti",
            "Hum debt free hain aur aisa hi rehna chahte hain",
            "Main retired hoon aur loan nahi chahta",
            "Please mujhe apni do not call list mein add karo",
            "Mujhe interest nahi aur please dobara contact mat karo",
        ],
    },
    "neutral": {
        "en": [
            "Hello who is this",
            "Yes I can hear you",
            "Okay go ahead",
            "Sure tell me more",
            "I see, please continue",
            "Alright what else",
            "Mmm okay",
            "Can you hear me",
            "Yes I am listening",
            "What was that again",
            "One moment please",
            "Could you hold on a second",
            "Yes this is the right number",
            "I understand please go on",
            "Fine let me hear what you have to say",
        ],
        "hi": [
            "हेलो कौन है",
            "हाँ मैं सुन सकता हूँ",
            "ठीक है आगे बताइए",
            "ज़रूर और बताइए",
            "समझा, जारी रखिए",
            "अच्छा और क्या",
            "हम्म ठीक है",
            "क्या आप सुन सकते हैं",
            "हाँ मैं सुन रहा हूँ",
            "वह क्या था फिर से बताइए",
            "एक पल रुकिए",
            "एक सेकंड रुक सकते हैं",
            "हाँ यह सही नंबर है",
            "समझ गया कृपया जारी रखें",
            "ठीक है सुनते हैं आपके पास क्या है",
        ],
        "hinglish": [
            "Hello kaun hai",
            "Haan main sun sakta hoon",
            "Theek hai aage batao",
            "Sure aur batao",
            "Samjha, continue karo",
            "Achha aur kya",
            "Hmm theek hai",
            "Kya aap sun sakte hain",
            "Haan main sun raha hoon",
            "Woh kya tha phir se batao",
            "Ek pal rukiye",
            "Ek second ruk sakte hain",
            "Haan yeh sahi number hai",
            "Samajh gaya please continue karo",
            "Theek hai sunate hain aapke paas kya hai",
        ],
    },
}

LANG_CODES = ["en", "hi", "hinglish"]
PER_INTENT_PER_LANG = 12  # 8 intents x 3 langs x 12 = 288, top-up 4 to reach 300


def generate(out_path: Path) -> None:
    rng = random.Random(SEED)
    records: list[dict[str, Any]] = []
    uid = 0

    for lang in LANG_CODES:
        for intent in INTENTS:
            pool = TEMPLATES[intent][lang]
            chosen = rng.sample(pool, min(PER_INTENT_PER_LANG, len(pool)))
            for text in chosen:
                uid += 1
                records.append(
                    {
                        "id": f"{lang}_{uid:04d}",
                        "text": text,
                        "language": lang,
                        "label": intent,
                    }
                )

    # Shuffle deterministically
    rng.shuffle(records)

    # Top-up to 300 if needed
    while len(records) < 300:
        lang = rng.choice(LANG_CODES)
        intent = rng.choice(INTENTS)
        pool = TEMPLATES[intent][lang]
        text = rng.choice(pool)
        uid += 1
        records.append(
            {
                "id": f"{lang}_{uid:04d}_extra",
                "text": text,
                "language": lang,
                "label": intent,
            }
        )

    records = records[:300]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    sha256 = hashlib.sha256(out_path.read_bytes()).hexdigest()
    print(f"Generated {len(records)} utterances → {out_path}")
    print(f"SHA-256: {sha256}")

    # Distribution check
    from collections import Counter

    lang_counts = Counter(r["language"] for r in records)
    intent_counts = Counter(r["label"] for r in records)
    print("Language distribution:", dict(lang_counts))
    print("Intent distribution:", dict(intent_counts))


SPLIT_SEED = 20261130
DEV_OUT = Path(__file__).parent / "data" / "intent_dev_template_split.jsonl"
TEST_OUT = Path(__file__).parent / "data" / "intent_test_template_split.jsonl"
MANIFEST = Path(__file__).parent / "data" / "template_split_manifest.json"


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _texts(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {
        json.loads(line)["text"]
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }


def generate_template_disjoint(
    dev_path: Path = DEV_OUT, test_path: Path = TEST_OUT, seed: int = SPLIT_SEED
) -> dict[str, Any]:
    """Split the template pools by how the retired held-out set used them.

    test = templates the held-out set never used, so no test sentence was ever shown in
    any earlier evaluation. dev = the templates the held-out set did use; dev is for
    tuning only. Each pool has 15 templates per (intent, language) cell.
    """
    rng = random.Random(seed)
    held_out_path = Path(__file__).parent / "data" / "intent_heldout_300.jsonl"
    held_out = _texts(held_out_path)
    records: dict[str, list[dict[str, Any]]] = {"dev": [], "test": []}
    for lang in LANG_CODES:
        for intent in INTENTS:
            pool = sorted(set(TEMPLATES[intent][lang]))
            rng.shuffle(pool)
            test_pool = [t for t in pool if t not in held_out]
            dev_pool = [t for t in pool if t in held_out]
            for name, texts in (("test", test_pool), ("dev", dev_pool)):
                for k, text in enumerate(texts, start=1):
                    records[name].append(
                        {
                            "id": f"{name}_{lang}_{intent}_{k:02d}",
                            "text": text,
                            "language": lang,
                            "label": intent,
                        }
                    )
    for name in records:
        rng.shuffle(records[name])

    dev_texts = {r["text"] for r in records["dev"]}
    test_texts = {r["text"] for r in records["test"]}
    assert not dev_texts & test_texts, "template-disjoint split violated"
    assert not test_texts & held_out, "test must never overlap the held-out set"

    manifest = {
        "seed": seed,
        "kind": "synthetic; test = templates unused by the held-out set",
        "heldout_sha256": hashlib.sha256(held_out_path.read_bytes()).hexdigest(),
        "dev": {
            "path": dev_path.name,
            "n": len(records["dev"]),
            "sha256": _write_jsonl(dev_path, records["dev"]),
        },
        "test": {
            "path": test_path.name,
            "n": len(records["test"]),
            "sha256": _write_jsonl(test_path, records["test"]),
        },
        "exact_overlap_dev_test": len(dev_texts & test_texts),
        "exact_overlap_test_heldout": len(test_texts & held_out),
        "note": "dev for tuning; test touched once per reported result; held-out retired",
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return manifest


if __name__ == "__main__":
    if "--template-split" in sys.argv:
        generate_template_disjoint()
    else:
        generate(OUT)
    print("Done.")
    sys.exit(0)
