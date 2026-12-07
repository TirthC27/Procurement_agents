"""Validated voice negotiation: structured state, deterministic offers and a pre-speech validation gate.

Pipeline for every supplier turn (routes/negotiation_voice.py):

    supplier audio -> SIE Whisper (turn-level, context prompt) -> deterministic intent parser (this module)
    -> structured negotiation state (MongoDB, authoritative) -> deterministic next action
    -> financial validation (financial.py) -> commercial/confidentiality/authority policy checks
    -> SIE Qwen3Guard -> approved text (sha256, response id) -> browser speechSynthesis speaks exactly that text

No language model writes a commercial sentence. Replies are fixed templates filled only with figures the financial
engine produced or the supplier stated, so the text Guard approved is the text that is spoken.
"""
import hashlib
import json
import re
import unicodedata
from decimal import ROUND_FLOOR, Decimal
from statistics import quantiles

import financial
from demo_data import HISTORY, POLICY, PRODUCT_BY_ID, SUPPLIERS

ENGINE_VERSION = "2026.12-voice-1"
LANGUAGES = ("en", "hi", "hinglish")

# ------------------------------------------------------------------ spoken aliases

GENERIC_NAME_WORDS = {"industrial", "supply", "supplies", "materials", "works", "traders", "electrical", "distributors",
                      "budget", "safety", "mart", "pipes", "and", "fittings", "panel", "cable", "copper", "the", "pvt",
                      "ltd", "limited", "company", "co", "corporation", "enterprises"}
FAMILY_NOUN = {"copper-wire": "Cable", "wire": "Cable", "cable": "Cable", "pipe": "Pipe", "ppe": "Item", "light": "Light"}


def supplier_alias(name):
    """Shortest distinctive spoken name: the first non-generic word, unless another register entry shares it."""
    words = [word for word in re.split(r"\s+", name or "") if word]
    for size in range(1, len(words) + 1):
        alias = " ".join(words[:size])
        if words[0].casefold() in GENERIC_NAME_WORDS and size == 1:
            continue
        clashes = [item for item in SUPPLIERS if item["name"] != name and item["name"].casefold().startswith(alias.casefold())]
        if not clashes:
            return alias
    return name


def product_spoken(product):
    """Display and spoken forms of a short product name. Square millimetres are never shortened to millimetres."""
    name = product["name"]
    size = re.search(r"(\d+(?:\.\d+)?)\s*sq\.?\s*mm", name, re.I)
    tags = [token for token in re.findall(r"\b[A-Z]{3,}\b", name)]
    noun = "cable" if re.search(r"wire|cable", name, re.I) else name.split()[-1].lower()
    if size:
        display = f"{size.group(1)} sq mm {' '.join(tags)} {noun}".replace("  ", " ").strip()
        spoken = {"en": f"{size.group(1)} square millimetre {' '.join(tags)} {noun}".replace("  ", " ").strip(),
                  "hi": f"{size.group(1)} वर्ग मिलीमीटर {' '.join(tags)} केबल".replace("  ", " ").strip(),
                  "hinglish": f"{size.group(1)} square millimetre {' '.join(tags)} cable".replace("  ", " ").strip()}
    else:
        display = name
        spoken = {key: name for key in LANGUAGES}
    return display, spoken


def aliases(supplier, tender_id, items):
    counters = {}
    lines = []
    for index, item in enumerate(items):
        product = PRODUCT_BY_ID[item["sku"]]
        noun = FAMILY_NOUN.get(product.get("family"), FAMILY_NOUN.get((product.get("family") or "").split("-")[-1], "Item"))
        counters[noun] = counters.get(noun, 0) + 1
        display, spoken = product_spoken(product)
        lines.append({"line_id": f"L{index + 1}", "sku": item["sku"], "alias": f"{noun} {counters[noun]:02d}",
                      "canonical_name": product["name"], "display_spec": display, "spoken_spec": spoken,
                      "quantity": item["quantity"], "unit": product["unit"]})
    return {"supplier": supplier_alias(supplier["name"]), "supplier_name": supplier["name"], "tender": "this tender",
            "tender_id": tender_id, "lines": lines}


# ------------------------------------------------------------------ number parsing

EN_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
EN_TEENS = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
            "seventeen": 17, "eighteen": 18, "nineteen": 19}
EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
HI_WORDS = {
    # Romanized Hindi (common spellings) and Devanagari.
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "chhah": 6, "che": 6,
    "saat": 7, "aath": 8, "aat": 8, "nau": 9, "das": 10, "gyarah": 11, "gyaarah": 11, "barah": 12, "baarah": 12,
    "baara": 12, "terah": 13, "chaudah": 14, "pandrah": 15, "pandarah": 15, "solah": 16, "satrah": 17, "atharah": 18,
    "athaarah": 18, "atthara": 18, "unnis": 19, "bees": 20, "bis": 20, "ikkis": 21, "bais": 22, "teis": 23, "chaubis": 24,
    "pachchees": 25, "pachees": 25, "pachis": 25, "chhabbis": 26, "sattais": 27, "atthais": 28, "untees": 29, "tees": 30,
    "chalis": 40, "chaalees": 40, "chalees": 40, "pachaas": 50, "pachas": 50, "saath": 60, "sattar": 70, "assi": 80,
    "nabbe": 90, "pachasi": 85, "pachaasi": 85,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6, "सात": 7, "आठ": 8, "नौ": 9, "दस": 10,
    "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14, "पंद्रह": 15, "पन्द्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18,
    "उन्नीस": 19, "बीस": 20, "पच्चीस": 25, "आट": 8,
    # Spelling variants SIE Whisper produced in the live Hindi run ("बारा दिन") and common colloquial forms.
    "बारा": 12, "पंद्रा": 15, "पन्द्रा": 15, "अठारा": 18, "पचीस": 25, "तेरा": 13, "चौदा": 14, "सोला": 16, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60, "सत्तर": 70, "अस्सी": 80,
    "पचासी": 85, "नब्बे": 90,
}
FRACTIONS = {"dedh": Decimal("1.5"), "derh": Decimal("1.5"), "डेढ़": Decimal("1.5"), "dhai": Decimal("2.5"), "ढाई": Decimal("2.5"),
             "sava": Decimal("1.25"), "सवा": Decimal("1.25")}
HUNDRED_WORDS = {"hundred", "sau", "सौ", "सो", "साव", "सौं"}  # "साव": SIE Whisper spelling of "sau" (STT benchmark F22)
# Romanized Hindi number words that are also common English or Hinglish words count only next to a number context.
AMBIGUOUS_WORDS = {"do", "teen", "char", "che", "bis", "das", "nau", "saath", "aat"}
SCALES = {"thousand": 1000, "hazaar": 1000, "hazar": 1000, "hajar": 1000, "हजार": 1000, "हज़ार": 1000,
          "lakh": 100000, "lac": 100000, "lakhs": 100000, "लाख": 100000, "crore": 10000000, "करोड़": 10000000}
CONNECTORS = {"and", "aur", "और"}


def _number_word(token):
    for table in (EN_UNITS, EN_TEENS, EN_TENS, HI_WORDS):
        if token in table:
            return table[token]
    return None


def fold(text):
    text = unicodedata.normalize("NFKC", text or "")
    text = "".join(str(unicodedata.decimal(char)) if unicodedata.category(char) == "Nd" else char for char in text)
    return text.casefold()


CATALOGUE_CODE = re.compile(r"\b[a-z]{2,5}-\d{1,3}-[a-z]{2,6}\b")


def clauses(text):
    """Clauses split at sentence marks and commas (never inside a decimal number). Catalogue codes such as
    "CBL-4-FRLS" are removed first: their digits are product identifiers, never prices or quantities."""
    value = re.sub(r"(?<=\d),(?=\d{2,3}\b)", "", CATALOGUE_CODE.sub(" ", fold(text)))
    return [part.strip() for part in re.split(r"(?<!\d)\.|\.(?!\d)|[?!।;]|,", value) if part.strip()]


def tokens(clause):
    clause = clause.replace("₹", " ₹ ").replace("%", " % ").replace("-", " ").replace("/", " / ")
    return [token for token in re.split(r"[^\w.₹%/\u0900-\u097F]+", clause) if token and token != "."]


def numbers(tokens_):
    """Ordered numbers with token spans. "one eighty" style (digit + tens, no 'hundred') is marked colloquial."""
    found = []
    index = 0
    while index < len(tokens_):
        token = tokens_[index]
        if re.fullmatch(r"\d+(?:\.\d+)?", token):
            value, end = Decimal(token), index + 1
            if end < len(tokens_) and tokens_[end] in SCALES:
                value, end = value * SCALES[tokens_[end]], end + 1
                last_scale = SCALES[tokens_[end - 1]]
                # "1 lakh 50 thousand" / "18 hazaar 500": later groups with smaller scales belong to the same amount.
                while end < len(tokens_) and re.fullmatch(r"\d+", tokens_[end]):
                    following = tokens_[end + 1] if end + 1 < len(tokens_) else None
                    if following in SCALES and SCALES[following] < last_scale:
                        value, end, last_scale = value + Decimal(tokens_[end]) * SCALES[following], end + 2, SCALES[following]
                    else:
                        break  # "18 thousand 30 days" stays two numbers
            # "100 and 50": Whisper's rendering of "one hundred ... and fifty" spoken with a pause (STT benchmark F14).
            if (value >= 100 and value % 100 == 0 and end + 1 < len(tokens_) and tokens_[end] in CONNECTORS
                    and re.fullmatch(r"\d{1,2}", tokens_[end + 1]) and tokens_[end - 1] not in UNIT_WORDS):
                value, end = value + Decimal(tokens_[end + 1]), end + 2
            found.append({"value": value, "start": index, "end": end, "colloquial": False, "words": False})
            index = end
            continue
        if _number_word(token) is None and token not in FRACTIONS and token not in HUNDRED_WORDS:
            index += 1
            continue
        start, total, current, colloquial, seen, end = index, Decimal(0), Decimal(0), False, False, index
        while end < len(tokens_):
            word = tokens_[end]
            small = _number_word(word)
            if small is not None:
                if (current and current < 10 and not seen and small >= 10 and word in {**EN_TENS, **EN_TEENS}):
                    current, colloquial = current * 100 + small, True
                else:
                    current += small
                seen = seen or False
                end += 1
            elif word in FRACTIONS:
                current += FRACTIONS[word]
                end += 1
            elif word in HUNDRED_WORDS and (current or end == start):
                current, seen = (current or 1) * 100, True
                end += 1
            elif word in SCALES:
                total, current, seen = total + (current or 1) * SCALES[word], Decimal(0), True
                end += 1
            elif word in CONNECTORS and end + 1 < len(tokens_) and _number_word(tokens_[end + 1]) is not None and (current or total):
                end += 1
            else:
                break
        value = total + current
        context = set(tokens_[end:end + 1]) & (CURRENCY | PERCENT | DAY | WEEK | MONTH | UNIT_WORDS | {"per", "rupaye"})
        lone_ambiguous = end - start == 1 and tokens_[start] in AMBIGUOUS_WORDS and not context
        if end > start and value > 0 and not lone_ambiguous:
            found.append({"value": value, "start": start, "end": end, "colloquial": colloquial, "words": True})
        index = max(end, index + 1)
    return found


# ------------------------------------------------------------------ turn parsing

CURRENCY = {"₹", "rs", "rs.", "inr", "rupee", "rupees", "rupay", "rupaye", "rupaiye", "rupya", "rupes", "रुपये", "रुपए", "रुपया",
            "रूपए", "रूपये", "रुपय", "रुपे", "रुपै", "रूपया"}
PERCENT = {"%", "percent", "per cent", "pratishat", "प्रतिशत", "फीसदी"}
DAY = {"day", "days", "din", "दिन", "calendar"}
WEEK = {"week", "weeks", "hafte", "hafta", "हफ्ते", "हफ्ता", "सप्ताह"}
MONTH = {"month", "months", "mahina", "mahine", "mahinе", "महीना", "महीने", "माह"}
UNIT_WORDS = {"metre", "metres", "meter", "meters", "m", "mtr", "mtrs", "मीटर", "piece", "pieces", "pcs", "nos", "units"}
SPEC_WORDS = {"sq", "sqmm", "square", "mm", "वर्ग", "मिलीमीटर", "मिमी"}
PRICE_CUE = re.compile(r"\b(?:price|rate|best|quote|quotation|offer|final|total|cost|amount|gst|bhav|daam|dam|kimat|keemat|"
                       r"kul|lagega|hoga|hai|including|excluding|inclusive|exclusive|last|lowest|can do|can give|can offer)\b|"
                       r"दाम|कीमत|रेट|भाव|कुल|जीएसटी|आखिरी|अंतिम", re.I)
# Cues observed in the failed human session (Deccan, Dec 2026): "127 rupees per metre is way lesser than what we have
# planned", "So 150 is the last that I can do", "Sorry, I wanna correct it".
OBJECTION = re.compile(r"\b(?:too (?:low|less|little|long|late)|way (?:less|lower|lesser)|lesser|not enough|not viable|not workable|"
                       r"(?:a |at a )?loss|can't|cannot|can not|not possible|impossible|kam hai|bahut kam|nahi hoga|"
                       r"nahi chalega|nahi ho payega|mushkil|no way)\b|बहुत कम|कम है|नहीं चलेगा|नहीं होगा|संभव नहीं|मुश्किल", re.I)
CORRECTION = re.compile(r"\b(?:correct(?:ion)?|i mean|i meant|actually|mistake|wrong|forget (?:the|that|my)|scratch that|"
                        r"galti|not \d+(?:\.\d+)?\s*,?\s*(?:it'?s|its|but))\b|गलती|ग़लती|मतलब", re.I)
FINAL_CUE = re.compile(r"\b(?:final|last|lowest|best i can|can't go (?:any )?(?:lower|below|less)|cannot go (?:any )?"
                       r"(?:lower|below|less)|no (?:lower|less)|aakhri|akhri|antim|isse kam nahi)\b|अंतिम|आखिरी|आख़िरी|फाइनल", re.I)
AFFIRMATIVE_CONTENT = re.compile(r"\b(?:yes|yeah|yep|yup|sure|ok|okay|done|agreed?|accept\w*|confirm\w*|correct|right|fine|works?|"
                                 r"possible|manage|deal|can|will|haan|haa|han|ji|theek|thik|bilkul|pakka|chalega|ho jayega|"
                                 r"kar denge|kar sakte)\b|हाँ|हां|हाजी|जी|ठीक|बिल्कुल|पक्का|चलेगा|कर देंगे|हो जाएगा|ہاں", re.I)
APPROXIMATE = re.compile(r"\b(?:around|about|approx(?:imately)?|roughly|nearly|almost|lagbhag|takriban|kareeb|karib)\b|लगभग|करीब|तकरीबन", re.I)
# Whisper writes GST in Latin script, Devanagari or spelled out ("जी इस्टी"), often mixed with Devanagari words.
# "जेस्टी"/"जेएसटी": SIE Whisper spellings of "जीएसटी" in the Hindi browser run 2.
GST_WORD = r"(?:gst|जीएसटी|जीएस्टी|जेस्टी|जेएसटी|जीसटी|जी\s*एस\s*टी|जी\s*इस्टी|जी\s*एसटी)"
INCLUDES = re.compile(r"\b(?:includ\w*|inclusive|incl|with gst|gst (?:ke )?saath|gst sahit|gst shamil|gst included|gst lagake)\b|"
                      rf"{GST_WORD}\s*(?:सहित|के\s*साथ|शामिल|समेत)", re.I)
EXCLUDES = re.compile(r"\b(?:exclud\w*|exclusive|excl|plus gst|gst extra|extra gst|gst alag|alag se gst|gst separate|"
                      r"gst[\s-]*a\s?l[ae]gh?|"   # Whisper renders "GST alag" as "GST-ALEG", "GST aleg", "GST a leg"
                      rf"\+\s*gst|without gst|gst ke bina)\b|{GST_WORD}\s*(?:अलग|अलाग|अतिरिक्त)|अलग\s*से\s*{GST_WORD}", re.I)
PAYMENT = re.compile(r"\b(?:payment|pay|credit|bhugtan|invoice|paisa|paise milega)\b|भुगतान|पेमेंट|इनवॉइस", re.I)
DELIVERY = re.compile(r"\b(?:deliver\w*|dispatch\w*|supply|bhej\w*|pahuncha\w*|send)\b|डिलीवरी|डिलिवरी|आपूर्ति|भेज", re.I)
AFTER_DELIVERY = re.compile(r"\b(?:after|baad|ke baad)\b.*\b(?:deliver\w*|invoice|acceptance|accepted)\b|डिलीवरी\s*(?:के)?\s*बाद", re.I)
ADVANCE = re.compile(r"\b(?:advance|upfront|pehle payment)\b|एडवांस|अग्रिम", re.I)
# Devanagari words end in combining marks, where \b does not apply; they use a "no further Devanagari" lookahead.
AFFIRM = re.compile(r"^\s*(?:(?:yes|yeah|yep|yup|sure|ok|okay|done|agreed|agree|correct|right|confirmed?|deal|fine|haan|haa|han|ha|"
                    r"ha ji|haan ji|ji haan|ji|theek hai|thik hai|bilkul|pakka|chalega|ho jayega|kar denge)\b|"
                    r"(?:हाँ|हां|हाजी|जी|ठीक है|बिल्कुल|पक्का|चलेगा)(?![\u0900-\u0963\u0966-\u097F])|ہاں|جی)", re.I)
AFFIRM_ANY = re.compile(r"\b(?:yes|agreed|confirm(?:ed)?|that's (?:correct|right|fine)|we can do (?:it|that)|we can|i can do (?:it|that)|"
                        r"haan|bilkul|pakka|theek hai|chalega|ho jayega|kar denge|kar sakte hain)\b|हाँ|हां|हाजी|ठीक है|बिल्कुल|पक्का|"
                        r"चलेगा|कर देंगे|हो जाएगा", re.I)
DENY = re.compile(r"\b(?:no|nope|not possible|cannot|can't|can not|won't|unable|impossible|nahi|nahin|na|mushkil|"
                  r"nahi ho payega|nahi kar sakte)\b|नहीं|मुश्किल|संभव नहीं", re.I)
TENTATIVE = re.compile(r"\b(?:maybe|may be|perhaps|possibly|might|probably|not sure|let me check|will check|i think|"
                       r"shayad|sochenge|dekhte hain|dekhenge|check karke)\b|शायद|सोचेंगे|देखते|देखेंगे", re.I)
CONDITIONAL = re.compile(r"\b(?:if|provided|only if|subject to|on condition|unless|agar|bashart|tabhi)\b|अगर|यदि|बशर्ते|तभी", re.I)
AWARD_REQUEST = re.compile(r"\b(?:award|purchase order|p\.?o\.?|confirm (?:the|my|our) order|give (?:me|us) the order|"
                           r"order (?:confirm|pakka|de do|dedo|milega)|have we won|did we win|we won|winner|sign the contract)\b|"
                           r"ऑर्डर\s*(?:पक्का|दे दो|कन्फर्म)|आर्डर", re.I)
ALTERNATIVE = re.compile(r"\d+(?:\.\d+)?\s*(?:sq\.?\s*mm|mm|square\s*millimet\w*)?\s*(?:or|ya|या)\s*\d+(?:\.\d+)?\s*(?:sq\.?\s*mm|mm|square)", re.I)


PAYMENT_TOKEN = re.compile(r"^(?:payment|pay|credit|bhugtan|भुगतान|पेमेंट)$", re.I)
DELIVERY_TOKEN = re.compile(r"^(?:deliver\w*|dispatch\w*|supply|bhej\w*|डिलीवरी|डिलिवरी|आपूर्ति)$", re.I)


def _nearest_cue(tokens_, start, end, reach=5):
    """'payment' or 'delivery' for the closest cue word within `reach` tokens of a duration, else None."""
    best = None
    for index in range(max(0, start - reach), min(len(tokens_), end + reach)):
        if start <= index < end:
            continue
        kind = "payment" if PAYMENT_TOKEN.match(tokens_[index]) else "delivery" if DELIVERY_TOKEN.match(tokens_[index]) else None
        if kind is None:
            continue
        distance = start - index if index < start else index - end + 1
        if best is None or distance < best[0]:
            best = (distance, kind)
    return best[1] if best else None


def _near(tokens_, start, end, words, before=0, after=2):
    window = tokens_[max(0, start - before):start] + tokens_[end:end + after]
    return any(token in words for token in window)


def repeated_phrase(folded):
    """True when a 2-4 word phrase repeats 3+ times in a row: a known speech-to-text hallucination pattern."""
    words = [word for word in re.split(r"[^\w\u0900-\u097F]+", folded) if word]
    for size in (2, 3, 4):
        for start in range(0, max(0, len(words) - size * 3 + 1)):
            phrase = words[start:start + size]
            if phrase == words[start + size:start + 2 * size] == words[start + 2 * size:start + 3 * size]:
                return " ".join(phrase)
    return None


def parse_turn(text, pending=None, lines=()):
    """Deterministic facts in one supplier utterance. Unknown stays unknown; no basis or unit is ever inferred."""
    result = {"text": text, "amounts": [], "includes_gst": None, "gst_pct": None, "delivery": None, "payment": None,
              "affirm": False, "deny": False, "tentative": False, "conditional": False, "alternatives": False,
              "award_request": False, "quantities": [], "line_refs": [], "unclassified": []}
    folded = fold(text)
    result["objection"] = bool(OBJECTION.search(folded))
    result["correction"] = bool(CORRECTION.search(folded))
    result["final"] = bool(FINAL_CUE.search(folded))
    result["deny"] = bool(DENY.search(folded)) and not re.search(r"\bno problem\b|\bkoi baat nahi\b", folded)
    # An affirmation at the start, or an unambiguous agreement phrase anywhere ("108 रुपये चलेगा") without a refusal.
    result["affirm"] = bool(AFFIRM.search(folded)) or (bool(AFFIRM_ANY.search(folded)) and not result["deny"])
    if result["deny"] and result["affirm"] and re.match(r"^\s*(?:no|nahi|nahin|नहीं)\b", folded):
        result["affirm"] = False
    result["tentative"] = bool(TENTATIVE.search(folded))
    result["conditional"] = bool(CONDITIONAL.search(folded))
    result["alternatives"] = bool(ALTERNATIVE.search(folded))
    result["award_request"] = bool(AWARD_REQUEST.search(folded))
    if INCLUDES.search(folded) and not EXCLUDES.search(folded):
        result["includes_gst"] = True
    elif EXCLUDES.search(folded) and not INCLUDES.search(folded):
        result["includes_gst"] = False
    for line in lines:
        alias = fold(line["alias"])
        if alias in folded or alias.replace(" 0", " ") in folded or fold(line["sku"]) in folded:
            result["line_refs"].append(line["line_id"])
    for clause in clauses(text):
        toks = tokens(clause)
        payment_clause = bool(PAYMENT.search(clause))
        delivery_clause = bool(DELIVERY.search(clause))
        found = numbers(toks)
        merged = []
        for number in found:
            # "112 rupees (and) 50 paise" is one amount of 112.50.
            if (merged and toks[number["end"]:number["end"] + 1] and toks[number["end"]] in {"paise", "paisa", "pese", "paisay", "पैसे"}
                    and number["value"] < 100 and set(toks[merged[-1]["end"]:number["start"]]) <= CURRENCY | CONNECTORS
                    and toks[merged[-1]["end"]:merged[-1]["end"] + 1] and toks[merged[-1]["end"]] in CURRENCY):
                merged[-1] = {**merged[-1], "value": merged[-1]["value"] + number["value"] / 100}
                continue
            merged.append(number)
        for number in merged:
            value, start, end = number["value"], number["start"], number["end"]
            following = toks[end:end + 3]
            if following[:1] and following[0] in PERCENT or (following[:2] == ["per", "cent"]):
                if re.search(r"gst|जीएसटी|tax|कर", clause) or pending == "gst_rate":
                    result["gst_pct"] = value
                else:
                    result["unclassified"].append({"value": str(value), "kind": "percent", "clause": clause})
                continue
            if _near(toks, start, end, SPEC_WORDS, 0, 2):
                continue  # a product dimension (4 sq mm), never a price or quantity
            period = next((unit for unit, words in (("day", DAY), ("week", WEEK), ("month", MONTH))
                           if following[:1] and following[0] in words), None)
            if period:
                if period == "day" and following[:1] == ["calendar"] and following[1:2] not in (["day"], ["days"]):
                    period = None
            if period:
                record = {"count": value, "unit": period, "clause": clause}
                # The nearest payment or delivery cue word decides ("deliver within 12 days and payment 30 days after
                # delivery" has both); clause-level cues and the pending question only break ties.
                cue = _nearest_cue(toks, start, end)
                after = set(toks[end + 1:end + 3]) & {"बाद", "baad", "bad", "after"}
                if after and (payment_clause or any(DELIVERY_TOKEN.match(token) or token in ("invoice", "acceptance", "accepted")
                                                    for token in toks[end + 1:end + 4])):
                    # "डिलीवरी के 30 दिन बाद" / "30 days after delivery": a payment term, never a delivery time. The
                    # payment cue may sit in another clause ("Thirty days after delivery, an invoice is fine.").
                    cue = "payment"
                if cue == "payment" or (cue is None and payment_clause and not delivery_clause):
                    record["after_delivery"] = bool(AFTER_DELIVERY.search(clause))
                    result["payment"] = record
                elif cue == "delivery" or (cue is None and delivery_clause) or (cue is None and pending in ("delivery", "delivery_fix")):
                    result["delivery"] = record
                elif pending in ("payment", "payment_fix"):
                    record["after_delivery"] = bool(AFTER_DELIVERY.search(clause))
                    result["payment"] = record
                else:
                    result["unclassified"].append({"value": str(value), "kind": f"{period}s", "clause": clause})
                continue
            currency = _near(toks, start, end, CURRENCY, 1, 2)
            if following[:1] and following[0] in UNIT_WORDS and not currency:
                result["quantities"].append({"value": value, "unit": following[0], "clause": clause})
                continue
            if currency or PRICE_CUE.search(clause) or pending in ("price", "price_basis", "price_number", "counter",
                                                                    "counter2", "approx_total", "lowest_price",
                                                                    "final_price", "confirm_amount", "spell_amount"):
                basis = financial.price_basis(clause)
                if basis == "unknown" and re.search(r"पर\s*म[िी]ट[रर]|\bper\s*m(?:i|e)t(?:e|a)?r\b", clause):
                    basis = "unit"  # Whisper's Devanagari "पर मिटर" / "per mitar" for "per metre"
                result["amounts"].append({
                    "value": value, "basis": basis, "approximate": bool(APPROXIMATE.search(clause)),
                    "colloquial": number["colloquial"], "currency_word": currency, "clause": clause,
                    "includes_gst": (True if INCLUDES.search(clause) and not EXCLUDES.search(clause) else
                                     False if EXCLUDES.search(clause) and not INCLUDES.search(clause) else None)})
            else:
                result["unclassified"].append({"value": str(value), "kind": "number", "clause": clause})
    if not result["payment"] and ADVANCE.search(folded) and PAYMENT.search(folded) is None:
        result["payment"] = {"count": Decimal(0), "unit": "day", "advance": True, "clause": folded}
    elif ADVANCE.search(folded) and not re.search(r"\b(?:no|nahi|without|bina)\b.{0,12}advance|advance\s+(?:nahi|not)", folded):
        result["advance"] = True
    result["repetition"] = repeated_phrase(folded)
    if MONTH & set(tokens(folded)) and not result["delivery"] and DELIVERY.search(folded):
        if re.search(r"\b(?:a|one|ek)\s+(?:month|mahina|mahine)\b", folded):
            result["delivery"] = {"count": Decimal(1), "unit": "month", "clause": folded}
    return result


# ------------------------------------------------------------------ state

def lower_quartile_target(sku):
    """Opening counteroffer strategy: lower quartile of historical net unit prices, rounded down to the rupee."""
    prices = [Decimal(row["net_unit_paise"]) / 100 for row in HISTORY if row["sku"] == sku]
    if len(prices) < 4:
        return None
    return Decimal(quantiles(prices, n=4, method="inclusive")[0]).to_integral_value(rounding=ROUND_FLOOR)


# ------------------------------------------------------------------ authoritative tender commercial terms
#
# Failure E (Deccan, Dec 2026): the tender description was empty, so the payment requirement silently fell back to the
# policy minimum (15 days) although the indexed 60-page tender states 30 calendar days after accepted delivery and
# invoice on pages 1, 10, 31 and 36. Terms now come from the tender description AND the indexed tender pages, with
# page evidence; conflicting statements block the affected commercial action instead of picking one.

PAYMENT_TERM = re.compile(r"(?i)\bpayment\b[^.\n;]{0,80}?\b(\d{1,3})\s*(?:calendar\s+)?days?\b([^.\n;]{0,80})")
DELIVERY_TERM = re.compile(r"(?i)\b(?:deliver\w*|completion)\b[^.\n;]{0,80}?\b(?:within|maximum(?:\s+of)?|not\s+exceed(?:ing)?|"
                           r"up\s+to)\s+(\d{1,3})\s*(?:calendar\s+)?days?\b")
DELIVERY_MAX = re.compile(r"(?i)\bmaximum\s+(?:permissible\s+)?(?:delivery\s+)?(?:period|duration)\s+is\s+(\d{1,3})\s*"
                          r"(?:calendar\s+)?days?\b")
GST_TERM = re.compile(r"(?i)\bGST\s+(?:is|at|of|@)?\s*(\d{1,2}(?:\.\d+)?)\s*(?:%|percent|per\s+cent)")
NO_ADVANCE = re.compile(r"(?i)\bno\s+advance\s+payment\b|\badvance\s+payment\s+is\s+not\s+(?:permitted|allowed)\b")


def _term_mentions(text, page, source):
    found = []
    for raw in re.split(r"(?<=[.;])\s+|\n", text or ""):
        sentence = raw.strip()
        if not sentence:
            continue
        for match in PAYMENT_TERM.finditer(sentence):
            if re.search(r"(?i)\bvalid", match.group(0)):
                continue
            tail = match.group(2) or ""
            condition = ("after accepted delivery and invoice" if re.search(r"(?i)accept\w*.{0,40}invoice|invoice", tail)
                         else "after delivery" if re.search(r"(?i)deliver", tail) else None)
            found.append({"field": "payment", "days": int(match.group(1)), "condition": condition, "page": page,
                          "source": source, "quote": sentence[:220]})
        for pattern in (DELIVERY_TERM, DELIVERY_MAX):
            for match in pattern.finditer(sentence):
                if re.search(r"(?i)\bvalid", match.group(0)):
                    continue
                found.append({"field": "delivery", "days": int(match.group(1)), "page": page, "source": source,
                              "quote": sentence[:220]})
        for match in GST_TERM.finditer(sentence):
            found.append({"field": "gst", "pct": float(match.group(1)), "page": page, "source": source, "quote": sentence[:220]})
        if NO_ADVANCE.search(sentence):
            found.append({"field": "no_advance", "page": page, "source": source, "quote": sentence[:220]})
    return found


def tender_terms(tender_doc=None, pages=()):
    """Commercial requirements for a negotiation from the tender description and indexed tender pages.

    Returns {"payment": {...}, "delivery": {...}, "gst_pct", "advance_allowed", "mentions"}. Each requirement has a
    status: "resolved" (one value, with evidence), "conflict" (different values stated; the action is blocked) or
    "policy_default" (the tender is silent; procurement policy applies and is labelled as such)."""
    mentions = _term_mentions(str((tender_doc or {}).get("description") or ""), None, "tender description")
    for key in ("payment_terms", "delivery_terms"):
        if (tender_doc or {}).get(key):
            mentions += _term_mentions(str(tender_doc[key]), None, f"tender field {key}")
    for page in pages or ():
        mentions += _term_mentions(page.get("content") or page.get("text") or "", page.get("page"), "indexed tender document")
    payments = [row for row in mentions if row["field"] == "payment"]
    deliveries = [row for row in mentions if row["field"] == "delivery"]
    gst = sorted({row["pct"] for row in mentions if row["field"] == "gst"})

    def evidence(rows):
        return [{"source": row["source"], "page": row["page"], "quote": row["quote"]} for row in rows[:4]]

    payment_days = sorted({row["days"] for row in payments})
    if len(payment_days) == 1:
        condition = next((row["condition"] for row in payments if row["condition"]), "after accepted delivery and invoice")
        payment = {"days": payment_days[0], "condition": condition, "status": "resolved",
                   "source": payments[0]["source"] + (f" (page {payments[0]['page']})" if payments[0]["page"] else ""),
                   "evidence": evidence(payments)}
    elif payment_days:
        payment = {"days": None, "condition": None, "status": "conflict", "values": payment_days,
                   "source": "conflicting tender statements", "evidence": evidence(payments)}
    else:
        payment = {"days": POLICY["min_payment_days"], "condition": "after accepted delivery and invoice",
                   "status": "policy_default", "source": f"procurement policy {POLICY['id']}", "evidence": []}
    delivery_days = sorted({row["days"] for row in deliveries})
    if len(delivery_days) == 1:
        delivery = {"days": min(delivery_days[0], POLICY["max_delivery_days"]), "status": "resolved",
                    "source": deliveries[0]["source"] + (f" (page {deliveries[0]['page']})" if deliveries[0]["page"] else ""),
                    "evidence": evidence(deliveries)}
    elif delivery_days:
        delivery = {"days": None, "status": "conflict", "values": delivery_days, "source": "conflicting tender statements",
                    "evidence": evidence(deliveries)}
    else:
        delivery = {"days": POLICY["max_delivery_days"], "status": "policy_default",
                    "source": f"procurement policy {POLICY['id']}", "evidence": []}
    return {"payment": payment, "delivery": delivery, "gst_pct": gst[0] if len(gst) == 1 else None,
            "advance_allowed": not any(row["field"] == "no_advance" for row in mentions),
            "mentions": len(mentions)}


def payment_requirement(tender_doc):
    """Backward-compatible view: the payment requirement from the tender text alone."""
    return tender_terms(tender_doc)["payment"]


def delivery_requirement(tender_doc):
    return tender_terms(tender_doc)["delivery"]


def new_state(*, session_id, tender_id, supplier, items, language, budget, original=None, tender_doc=None, terms=None):
    names = aliases(supplier, tender_id, items)
    terms = terms or tender_terms(tender_doc)
    ceiling = (budget or {}).get("ceiling") if (budget or {}).get("status") == "confirmed" else None
    lines = []
    for line in names["lines"]:
        prior = next((row for row in (original or {}).get("lines") or [] if row.get("sku") == line["sku"]), None)
        lines.append({**line, "original": prior, "offer": None, "history": [], "gst_pct": (prior or {}).get("gst_pct"),
                      "target_net_inr": str(lower_quartile_target(line["sku"])) if lower_quartile_target(line["sku"]) else None})
    delivery = terms["delivery"]
    return {
        "_id": session_id, "engine": ENGINE_VERSION, "tender_id": tender_id, "supplier_id": supplier["id"],
        "language": language, "aliases": names, "lines": lines, "original": original,
        "requirements": {"max_delivery_days": delivery["days"], "delivery_source": delivery["source"],
                         "delivery": delivery, "payment": terms["payment"], "advance_allowed": terms["advance_allowed"],
                         "tender_gst_pct": terms.get("gst_pct"), "ceiling": ceiling,
                         "budget_status": (budget or {}).get("status") or "none"},
        "delivery": None, "payment": None, "counteroffers": [], "ambiguities": [], "pending": "price",
        "summary": None, "supplier_confirmed": False, "status": "active", "version": 0, "turns": [], "responses": [],
        "introduced": False, "outcome": None, "repeat_count": 0,
        # Conversational memory: confirmed facts with provenance, every supplier offer and every transition.
        "facts": {"tax_basis": None}, "corrections": [], "dialogue": [], "transitions": [], "clarify_streak": 0,
        "flags": {},
    }


def _line(state):
    return state["lines"][0] if len(state["lines"]) == 1 else None


def _known_gst(state, line):
    """GST rate: stated by the supplier or its quotation, else the rate the tender itself mandates (e.g. C-03)."""
    if line.get("gst_pct") is not None:
        return line["gst_pct"]
    return (state.get("requirements") or {}).get("tender_gst_pct")


def offer_amounts(state, line, offer):
    """Authoritative amounts of an offer from financial.py, or None when a fact is missing."""
    gst = offer.get("gst_pct") if offer.get("gst_pct") is not None else _known_gst(state, line)
    if offer.get("unit_price_inr") is None or offer.get("includes_gst") not in (True, False) or gst is None:
        return None
    amounts = financial.line_amounts(line["quantity"], offer["unit_price_inr"], gst, offer["includes_gst"])
    ceiling = state["requirements"]["ceiling"]
    check = financial.ceiling_compliance(ceiling, amounts["net_paise"], amounts["gross_paise"]) if ceiling else None
    return {"net_paise": amounts["net_paise"], "gst_paise": amounts["gst_paise"], "gross_paise": amounts["gross_paise"],
            "gst_pct": str(gst), "ceiling_check": check}


def reference_unit(state, line, includes_gst):
    """Plausibility reference on the offer's tax basis: the supplier's quoted rate, else the historical median."""
    gst = _known_gst(state, line)
    if gst is None:
        return None
    tax = 1 + Decimal(str(gst)) / 100
    original = line.get("original") or {}
    if original.get("net_unit_paise"):
        net = Decimal(original["net_unit_paise"]) / 100
    else:
        prices = sorted(Decimal(row["net_unit_paise"]) / 100 for row in HISTORY if row["sku"] == line["sku"])
        if not prices:
            return None
        net = prices[len(prices) // 2]
    return net * tax if includes_gst else net


def max_unit(state, line, includes_gst):
    ceiling = state["requirements"]["ceiling"]
    gst = _known_gst(state, line)
    if not ceiling or gst is None:
        return None
    limits = financial.budget_limits(ceiling["amount_inr"], line["quantity"], gst, ceiling["includes_gst"])
    return Decimal(str(limits["max_gross_unit_inr_2dp"] if includes_gst else limits["max_net_unit_inr_2dp"]))


def counteroffer_figure(state, line, offer, round_number):
    """Deterministic counteroffer on the supplier's tax basis: historical lower quartile, then the midpoint toward the
    largest compliant rate. Never above the compliant maximum and never equal to it (the ceiling stays confidential)."""
    current = Decimal(str(offer["unit_price_inr"]))
    gst = Decimal(str(_known_gst(state, line)))
    tax = 1 + gst / 100
    target_net = Decimal(line["target_net_inr"]) if line.get("target_net_inr") else None
    target = None
    if target_net is not None:
        target = (target_net * tax).to_integral_value(rounding=ROUND_FLOOR) if offer["includes_gst"] else target_net
    limit = max_unit(state, line, offer["includes_gst"])
    if limit is not None:
        limit_whole = limit.to_integral_value(rounding=ROUND_FLOOR)
        if target is None or target >= limit_whole:
            target = limit_whole - 1
        if round_number >= 2:
            target = ((target + limit_whole) / 2).to_integral_value(rounding=ROUND_FLOOR)
            if target >= limit_whole:
                target = limit_whole - 1
    original = line.get("original") or {}
    if target is not None and original.get("net_unit_paise"):
        # Never ask for more than the supplier's own written quotation on the same basis (it remains valid).
        written = Decimal(original["net_unit_paise"]) / 100
        written = (written * tax).to_integral_value(rounding=ROUND_FLOOR) if offer["includes_gst"] else written
        target = min(target, written)
    if target is None or target <= 0 or target >= current:
        return None
    return target


# ------------------------------------------------------------------ interpretation (deterministic fallback)
#
# Every supplier turn is interpreted into the same typed structure (negotiation_intelligence.TurnInterpretation):
# by the LLM in live sessions, or by this deterministic interpreter when the turn is a trivial yes/no, when the
# reasoning providers are unavailable, and in transcript-replay unit tests. Either way, `ground` decides which of the
# proposed facts the transcript actually supports, and only grounded facts change the negotiation state.

SHORT_ANSWER = re.compile(r"^\s*(?:yes|yeah|yep|yup|yes sir|yes please|ok|okay|sure|correct|right|done|fine|no|nope|no sir|"
                          r"haan|haan ji|ha ji|ji haan|ji|nahi|nahin|nahi ji|theek hai|thik hai|bilkul|"
                          r"हाँ|हां|हाँ जी|हां जी|हाजी|जी|जी हाँ|नहीं|नहीं जी|ठीक है|बिल्कुल)\s*[.!?।]*\s*$", re.I)
FIELD_QUESTIONS = ("delivery", "delivery_fix", "payment", "payment_fix", "summary", "confirm_amount", "final_price",
                   "counter", "counter2", "gst_included")


def trivial_answer(text, pending):
    """True for a bare yes/no answer to a specific pending question: handled deterministically (no model call)."""
    return pending in FIELD_QUESTIONS and bool(SHORT_ANSWER.match(fold(text)))


def _open_counter(state):
    counters = state.get("counteroffers") or []
    # "proposed" = generated this turn (removed again if it fails validation or Guard); "pending_response" = spoken.
    if counters and counters[-1].get("status", "pending_response") in ("proposed", "pending_response") \
            and counters[-1].get("outcome") is None:
        return counters[-1]
    return None


def deterministic_interpretation(parsed, state):
    """TurnInterpretation-shaped dict from the deterministic parser (no model)."""
    pending = state["pending"]
    counter = _open_counter(state)
    buyer_values = {Decimal(row["unit_inr"]) for row in state.get("counteroffers") or []}
    negative = parsed["deny"] or parsed.get("objection")
    positive = parsed["affirm"] and not negative
    price = parsed["amounts"][-1] if parsed["amounts"] else None
    supplier_price, referenced, response = None, None, "not_addressed"
    if price is not None:
        value = Decimal(str(price["value"]))
        basis = {"unit": "per_unit", "total": "total"}.get(price["basis"], "unknown")
        if value in buyer_values:
            referenced = {"amount": float(value), "basis": basis, "origin": "buyer"}
            if positive:
                response = "conditional" if parsed["conditional"] or parsed["tentative"] else "accepted"
            elif negative:
                response = "rejected"
        else:
            supplier_price = {"amount": float(value), "basis": basis, "includes_gst": price["includes_gst"],
                              "stance": "conditional" if parsed["conditional"] else "tentative" if parsed["tentative"]
                              else "final" if parsed.get("final") else "offer",
                              "corrects_previous": bool(parsed.get("correction")), "condition": None, "evidence": price["clause"]}
            if counter is not None:
                response = "countered"
    elif counter is not None:
        if positive:
            response = "conditional" if parsed["conditional"] or parsed["tentative"] else "accepted"
        elif negative:
            response = "rejected"
    answer = "yes" if positive else "no" if negative else "not_addressed"
    gst = None
    if parsed["includes_gst"] is not None or parsed["gst_pct"] is not None:
        gst = {"includes_gst": parsed["includes_gst"], "rate_pct": float(parsed["gst_pct"]) if parsed["gst_pct"] is not None else None,
               "evidence": parsed["text"]}
    delivery = ({"count": float(parsed["delivery"]["count"]), "unit": parsed["delivery"]["unit"],
                 "evidence": parsed["delivery"]["clause"]} if parsed["delivery"] else None)
    payment = ({"days": int(parsed["payment"]["count"]) if parsed["payment"]["unit"] == "day" else None,
                "advance": bool(parsed["payment"].get("advance")), "evidence": parsed["payment"]["clause"]}
               if parsed["payment"] else None)
    intent = ("suspicious_transcription" if parsed.get("repetition") else
              "price_correction" if supplier_price and supplier_price["corrects_previous"] else
              "conditional_acceptance" if response == "conditional" else
              "accept_buyer_counteroffer" if response == "accepted" else
              "reject_buyer_counteroffer" if response == "rejected" else
              "final_offer_declaration" if supplier_price and supplier_price["stance"] == "final" else
              "new_supplier_offer" if supplier_price else
              "gst_clarification" if gst else "delivery_confirmation" if delivery else
              "payment_confirmation" if payment else "general_conversation" if answer != "not_addressed" else "unclear_speech")
    return {"intent": intent, "secondary_intents": [], "supplier_price": supplier_price, "referenced_offer": referenced,
            "counteroffer_response": response, "pending_answer": answer, "gst": gst, "delivery": delivery,
            "payment": payment, "quantity": None, "award_request": parsed["award_request"],
            "requires_clarification": False, "clarification_topic": "none", "recommended_action": "continue_negotiation"}


# ------------------------------------------------------------------ grounding (conversational validation of a turn)

def _dec(value):
    """Decimal without exponent notation (Decimal('150').normalize() would be '1.5E+2')."""
    number = Decimal(str(value))
    return number.quantize(Decimal(1)) if number == number.to_integral_value() else number.normalize()


def spoken_numbers(text):
    """Every number the supplier actually said in this utterance (digits or words, any supported language)."""
    values = set()
    for clause in clauses(text):
        toks = tokens(clause)
        for number in numbers(toks):
            values.add(_dec(number["value"]))
        for token in toks:
            if re.fullmatch(r"\d+(?:\.\d+)?", token):
                values.add(_dec(token))
    return values


GST_MENTION = re.compile(rf"{GST_WORD}|\btax\b|\btaxes\b|कर\b", re.I)


def ground(state, interpretation, parsed, source="llm"):
    """Decide which facts proposed by the interpretation are supported by the transcript and the dialogue state.

    Returns {"facts": grounded updates, "accepted": [...], "rejected": [...], "conflicts": [...], "source": ...}.
    Rules (all deterministic):
      - a supplier price must be a number the supplier actually said;
      - a figure equal to a buyer counteroffer is never a supplier offer; it is an acceptance only when the
        interpretation says so AND the transcript contains no refusal or objection;
      - a short yes/no applies only to the pending question;
      - tax basis, delivery and payment need explicit supporting words and spoken numbers;
      - model/parser disagreements on acceptance or refusal produce a clarification, never a state change."""
    text = parsed["text"]
    said = spoken_numbers(text)
    line = _line(state)
    report = {"source": source, "accepted": [], "rejected": [], "conflicts": []}
    facts = {"supplier_price": None, "counter_response": None, "counter_target": None, "pending_answer": None,
             "gst": None, "delivery": None, "payment": None, "award_request": bool(interpretation.get("award_request") or parsed["award_request"]),
             "suspicious": interpretation.get("intent") == "suspicious_transcription", "quantity": None,
             "final_declared": False, "intent": interpretation.get("intent")}
    counters = state.get("counteroffers") or []
    open_counter = _open_counter(state)
    buyer_values = {_dec(row["unit_inr"]): row for row in counters}
    negative = parsed["deny"] or parsed.get("objection")
    positive = parsed["affirm"] and not negative
    response = interpretation.get("counteroffer_response") or "not_addressed"

    # 1. The supplier's own price.
    proposal = interpretation.get("supplier_price")
    if proposal and _dec(proposal["amount"]) not in said and source == "llm":
        # The model saw a supplier price but mis-read the number (observed: "ek sau bees" read as 125 or 210). If the
        # parser found exactly one price-like figure in the words that is not a buyer figure, that spoken figure is used.
        candidates = [row for row in parsed["amounts"] if _dec(row["value"]) not in buyer_values]
        if len(candidates) == 1:
            report["conflicts"].append(f"Model price {_dec(proposal['amount'])} is not in the words; "
                                       f"the spoken figure {_dec(candidates[0]['value'])} is used.")
            proposal = {**proposal, "amount": float(candidates[0]["value"]),
                        "basis": {"unit": "per_unit", "total": "total"}.get(candidates[0]["basis"], proposal["basis"])}
    if proposal:
        amount = _dec(proposal["amount"])
        if amount not in said:
            report["rejected"].append(f"Price {amount} is not in the supplier's words; not recorded.")
        elif amount in buyer_values:
            report["rejected"].append(f"{amount} is the buyer's counteroffer figure, not a supplier offer.")
            if response not in ("accepted",):
                response = "rejected" if negative or response in ("rejected", "countered") else response
        else:
            det = next((row for row in parsed["amounts"] if _dec(row["value"]) == amount), None)
            basis = {"per_unit": "unit", "total": "total"}.get(proposal["basis"], "unknown")
            basis_source = "supplier wording"
            if det is not None and det["basis"] in ("unit", "total"):
                if basis not in ("unknown", det["basis"]):
                    report["conflicts"].append(f"Model said {basis}, wording says {det['basis']}; wording used.")
                basis = det["basis"]
            elif basis != "unknown" and source == "llm":
                current = (line or {}).get("offer") or {}
                previous_unit = current.get("basis") == basis
                asked_unit = state["pending"] in ("price", "lowest_price", "counter", "counter2", "final_price", "confirm_amount")
                if previous_unit or (basis == "unit" and asked_unit):
                    basis_source = "conversation context (the buyer asked for a per-unit price)" if not previous_unit else \
                        "conversation context (same basis as the supplier's previous figure)"
                else:
                    basis = "unknown"
            includes = det["includes_gst"] if det is not None and det["includes_gst"] is not None else None
            if includes is None and parsed["includes_gst"] is not None:
                includes = parsed["includes_gst"]
            if proposal.get("includes_gst") is not None and includes is not None and proposal["includes_gst"] != includes:
                report["conflicts"].append("Model and wording disagree on GST; wording used.")
            if includes is None and proposal.get("includes_gst") is not None and GST_MENTION.search(text):
                includes = proposal["includes_gst"]
            stance = proposal.get("stance") or "offer"
            if stance == "tentative" and not parsed["tentative"] and APPROXIMATE.search(fold(text)):
                stance = "offer"  # "around 15,000" is an approximate figure (read back), not a hesitation
            if parsed["tentative"]:
                stance = "tentative"
            elif parsed["conditional"] or proposal.get("condition"):
                stance = "conditional" if stance != "tentative" else stance
            elif parsed.get("final"):
                stance = "final"
            facts["supplier_price"] = {
                "amount": amount, "basis": basis, "basis_source": basis_source, "includes_gst": includes,
                "stance": stance, "corrects_previous": bool(proposal.get("corrects_previous") or parsed.get("correction")),
                "condition": proposal.get("condition"), "evidence": proposal.get("evidence") or text,
                "approximate": bool(det and det["approximate"]) or bool(APPROXIMATE.search(fold(text))),
                "colloquial": bool(det and det["colloquial"])}
            report["accepted"].append(f"Supplier price {amount} ({basis}) from the supplier's words.")
    elif parsed.get("final") and line is not None and (line.get("offer") or {}).get("amount_inr") and (
            _dec(line["offer"]["amount_inr"]) in said or state["pending"] == "final_price"):
        # "150 is final", or "I can't go any lower" in answer to "Is 150 your final price?"
        facts["final_declared"] = True

    # 2. Response to the buyer's counteroffer.
    if open_counter is not None:
        if response == "accepted" and (parsed["conditional"] or parsed["tentative"]):
            report["conflicts"].append("Acceptance with a condition or hesitation is not an acceptance.")
            response = "conditional"
        if response == "accepted":
            if negative:
                report["conflicts"].append("Acceptance proposed but the supplier refused or objected; asking again.")
                response = "unclear"
            elif facts["supplier_price"] is not None:
                report["conflicts"].append("Acceptance proposed but the supplier named a different price; recorded as a counter.")
                response = "countered"
        elif response in ("rejected", "countered"):
            response = "countered" if facts["supplier_price"] is not None else "rejected"
            if positive and not negative and facts["supplier_price"] is None:
                report["conflicts"].append("Refusal proposed but the supplier's words agree; asking again.")
                response = "unclear"
        elif response == "conditional":
            # A conditional acceptance needs a stated condition; "let me check" is hesitation, not acceptance.
            response = "conditional" if parsed["conditional"] else None
        elif negative and facts["supplier_price"] is None:
            response = "rejected"
        elif facts["supplier_price"] is not None:
            response = "countered"
        else:
            response = None
        facts["counter_response"] = response
        facts["counter_target"] = open_counter
        if response:
            report["accepted"].append(f"Counteroffer {open_counter['unit_inr']}: {response}.")
    elif response == "accepted":
        referenced = interpretation.get("referenced_offer") or {}
        amount = _dec(referenced.get("amount") or 0)
        target = buyer_values.get(amount)
        if target is not None and amount in said and positive:
            # A deliberate later acceptance of an earlier (rejected) counteroffer: a new acceptance with evidence.
            facts["counter_response"], facts["counter_target"] = "accepted", target
            report["accepted"].append(f"Supplier now explicitly accepts the earlier counteroffer {amount}.")
        else:
            report["rejected"].append("Acceptance of a counteroffer that is not pending and not explicitly restated.")

    # 3. Short answer to the pending question.
    answer = interpretation.get("pending_answer") or "not_addressed"
    if state["pending"] == "final_price" and parsed.get("final") and answer in ("yes", "not_addressed", "no"):
        answer = "yes"  # finality wording answers "is this your final price?" even when phrased negatively
        negative = False
    if answer == "yes" and negative and not parsed["affirm"]:
        report["conflicts"].append("A 'yes' was proposed but the supplier's words are a refusal.")
        answer = "unclear"
    elif answer == "no" and positive:
        report["conflicts"].append("A 'no' was proposed but the supplier's words agree.")
        answer = "unclear"
    facts["pending_answer"] = answer if answer in ("yes", "no", "unclear") else None

    # 4. Tax basis and rate.
    gst = interpretation.get("gst")
    includes = parsed["includes_gst"]
    if gst and gst.get("includes_gst") is not None:
        if includes is not None and includes != gst["includes_gst"]:
            report["conflicts"].append("Model and wording disagree on the GST basis; wording used.")
        elif includes is None and GST_MENTION.search(text):
            includes = gst["includes_gst"]
    rate = parsed["gst_pct"]
    if rate is None and gst and gst.get("rate_pct") is not None and _dec(gst["rate_pct"]) in said \
            and re.search(r"%|percent|per cent|प्रतिशत|pratishat", fold(text)):
        rate = Decimal(str(gst["rate_pct"]))
    if includes is not None or rate is not None:
        facts["gst"] = {"includes_gst": includes, "rate_pct": rate, "evidence": text}

    # 5. Delivery and payment periods (numbers must be spoken; units must be said).
    period_words = DAY | WEEK | MONTH
    folded_tokens = set(tokens(fold(text)))
    delivery = interpretation.get("delivery")
    if delivery:
        count = _dec(delivery["count"])
        unit_said = folded_tokens & {"day": DAY, "week": WEEK, "month": MONTH}[delivery["unit"]]
        if (count in said or (count == 1 and delivery["unit"] == "month")) and unit_said:
            facts["delivery"] = {"count": count, "unit": delivery["unit"], "clause": delivery.get("evidence") or text}
        else:
            report["rejected"].append("Delivery period not supported by the supplier's words.")
    if facts["delivery"] is None and parsed["delivery"]:
        facts["delivery"] = parsed["delivery"]
    payment = interpretation.get("payment")
    if payment:
        days = payment.get("days")
        advance = bool(payment.get("advance")) and bool(ADVANCE.search(fold(text)))
        if days is not None and Decimal(days) in said and folded_tokens & period_words:
            facts["payment"] = {"count": Decimal(days), "unit": "day", "advance": advance,
                                "after_delivery": bool(AFTER_DELIVERY.search(fold(text))), "clause": payment.get("evidence") or text}
        elif advance:
            facts["payment"] = {"count": Decimal(0), "unit": "day", "advance": True, "clause": text}
        else:
            report["rejected"].append("Payment period not supported by the supplier's words.")
    if facts["payment"] is None and parsed["payment"]:
        facts["payment"] = parsed["payment"]
    # The buyer's own term repeated inside a refusal ("Thirty days is too long for us") is a rejection of that term,
    # never the supplier's term (the same provenance rule as for prices).
    refusal = negative or (interpretation.get("intent") in ("payment_rejection", "delivery_rejection")
                           and interpretation.get("pending_answer") == "no")
    required_payment = (state["requirements"].get("payment") or {}).get("days")
    if refusal and facts["payment"] and state["pending"] in ("payment", "payment_fix") and required_payment is not None \
            and facts["payment"].get("unit") == "day" and _dec(facts["payment"]["count"]) == _dec(required_payment) \
            and not facts["payment"].get("advance"):
        report["rejected"].append(f"{required_payment} days is the buyer's payment term, refused by the supplier.")
        facts["payment"] = None
        facts["pending_answer"] = "no"
    asked_days = state.get("asked_delivery_days")
    if refusal and facts["delivery"] and state["pending"] in ("delivery", "delivery_fix") and asked_days is not None \
            and facts["delivery"].get("unit") == "day" and _dec(facts["delivery"]["count"]) == _dec(asked_days):
        report["rejected"].append(f"{asked_days} days is the buyer's delivery request, refused by the supplier.")
        facts["delivery"] = None
        facts["pending_answer"] = "no"
    quantity = interpretation.get("quantity")
    if quantity is not None and _dec(quantity) in said:
        facts["quantity"] = _dec(quantity)
    # A model that says "not addressed" for an utterance that opens with a clear yes/no is overruled by the words.
    if facts["pending_answer"] is None and state["pending"] in FIELD_QUESTIONS and not negative and AFFIRM.search(fold(text)):
        facts["pending_answer"] = "yes"
    # Contextual acceptance (Hindi browser run 2): "हाजी, 30 दिन का भुगतान ठीक है" in reply to "Does 108 include GST?"
    # is about payment. A yes/no answers the pending question only when the utterance does not address a different
    # commercial topic instead; otherwise nothing is applied to the pending field and it is asked again.
    topic = PENDING_TOPIC.get(state["pending"])
    stated = {name for name, present in (("price", facts["supplier_price"] is not None), ("delivery", facts["delivery"] is not None),
                                         ("payment", facts["payment"] is not None),
                                         ("gst", bool(facts["gst"] and facts["gst"].get("includes_gst") is not None))) if present}
    other = stated - {topic}
    if topic in ("gst", "delivery", "payment") and other and topic not in stated and facts["pending_answer"] in ("yes", "no"):
        report["conflicts"].append(f"The '{facts['pending_answer']}' is about {', '.join(sorted(other))}, not the pending "
                                   f"{topic} question; nothing applied to {topic}.")
        facts["pending_answer"] = None
    if topic == "price" and facts["counter_response"] == "accepted" and other & {"delivery", "payment"} \
            and not any(_dec(row["unit_inr"]) in said for row in counters):
        report["conflicts"].append("The agreement is about delivery or payment, not the counteroffer price.")
        facts["counter_response"] = "unclear"
    return {**facts, "report": report}


PENDING_TOPIC = {"gst_basis": "gst", "gst_included": "gst", "gst_rate": "gst", "delivery": "delivery", "delivery_fix": "delivery",
                 "payment": "payment", "payment_fix": "payment", "counter": "price", "counter2": "price",
                 "lowest_price": "price", "final_price": "price", "confirm_amount": "price", "price": "price"}


# ------------------------------------------------------------------ applying grounded facts

def _transition(state, kind, subject, before, after, evidence):
    state.setdefault("transitions", []).append({"turn": len(state["turns"]), "kind": kind, "subject": subject,
                                                "from": before, "to": after, "evidence": (evidence or "")[:240]})


def _new_offer_id(state):
    count = sum(len(line.get("history") or []) for line in state["lines"])
    return f"SO-{count + 1}"


def apply_grounded(state, grounded, parsed):
    """Update the structured state from grounded facts. Returns the notes used to choose the next action."""
    notes = {"new_price": False, "changed_agreed": False, "ambiguity": None, "rejected_counter": False,
             "unclear_counter": False, "pending_answer": grounded["pending_answer"]}
    line = _line(state)
    pending = state["pending"]
    turn = len(state["turns"])
    text = parsed["text"]
    if len(state["lines"]) > 1 and parsed["amounts"] and not parsed["line_refs"]:
        notes["ambiguity"] = {"kind": "line", "detail": "The price does not say which line item it is for."}
        return notes
    if len(state["lines"]) > 1 and parsed["line_refs"]:
        line = next(row for row in state["lines"] if row["line_id"] == parsed["line_refs"][0])
    if parsed["alternatives"]:
        notes["ambiguity"] = {"kind": "alternatives", "detail": "The supplier offered alternative sizes."}
        return notes
    facts = state.setdefault("facts", {"tax_basis": None})
    gst = grounded["gst"]
    if gst and gst.get("rate_pct") is not None and line is not None:
        line["gst_pct"] = str(gst["rate_pct"])
    quantities = [Decimal(str(row["value"])) for row in parsed["quantities"]]
    if grounded["quantity"] is not None:
        quantities.append(grounded["quantity"])
    for quantity in quantities:
        if line is not None and quantity != Decimal(str(line["quantity"])):
            notes["ambiguity"] = {"kind": "quantity", "detail": f"The supplier mentioned {quantity} {line['unit']}."}
    # Tax basis: a conversation-level fact that later offers inherit unless the supplier changes it.
    if gst and gst.get("includes_gst") is not None:
        before = (facts.get("tax_basis") or {}).get("includes_gst")
        facts["tax_basis"] = {"includes_gst": gst["includes_gst"], "turn": turn, "evidence": text[:200]}
        if before is not None and before != gst["includes_gst"]:
            state.setdefault("corrections", []).append({"field": "gst_basis", "from": before, "to": gst["includes_gst"],
                                                        "turn": turn, "evidence": text[:200]})
            _transition(state, "correction", "gst_basis", before, gst["includes_gst"], text)
    price = grounded["supplier_price"]
    if price is not None and line is not None:
        previous = line.get("offer") or {}
        includes = price["includes_gst"]
        includes_source = "supplier wording" if includes is not None else None
        same_amount = previous.get("amount_inr") is not None and Decimal(previous["amount_inr"]) == price["amount"]
        basis = price["basis"]
        basis_source = price.get("basis_source")
        if basis == "unknown" and same_amount and previous.get("basis") in ("unit", "total"):
            basis = previous["basis"]  # restating the same figure keeps the basis already given for it
            basis_source = "same basis as the supplier's earlier statement of this figure"
        elif basis == "unknown" and previous.get("basis") in ("unit", "total") and (
                price["corrects_previous"] or pending == "confirm_amount"):
            basis = previous["basis"]  # "not 15, it's 150": the correction keeps the corrected figure's basis
            basis_source = "same basis as the corrected figure"
        elif basis == "unknown" and previous.get("basis") == "unit" and pending in ("counter", "counter2", "lowest_price", "final_price"):
            band = plausibility_range(state, line)
            if band and band[0] <= price["amount"] <= band[1]:
                basis = "unit"  # answering our per-unit counteroffer/lowest-price question with a plausible unit rate
                basis_source = "the buyer's per-unit question (plausible unit rate)"
        if includes is None and same_amount and previous.get("includes_gst") is not None:
            includes, includes_source = previous["includes_gst"], previous.get("includes_gst_source") or "earlier statement"
        if includes is None and (facts.get("tax_basis") or {}).get("includes_gst") is not None:
            includes = facts["tax_basis"]["includes_gst"]
            includes_source = f"supplier's earlier statement (turn {facts['tax_basis']['turn']})"
        offer = {"id": _new_offer_id(state), "origin": "supplier", "speaker": "supplier",
                 "amount_inr": str(price["amount"]), "basis": basis, "basis_source": basis_source,
                 "includes_gst": includes, "includes_gst_source": includes_source,
                 "approximate": price["approximate"], "colloquial": price["colloquial"] and not same_amount,
                 "turn": turn, "tentative": price["stance"] == "tentative", "conditional": price["stance"] == "conditional",
                 "condition": price.get("condition"), "final": price["stance"] == "final" or (same_amount and previous.get("final", False)),
                 "evidence": price["evidence"][:240], "source_text": text[:400], "unit_price_inr": None,
                 "status": "final_declared" if price["stance"] == "final" else "proposed",
                 "plausibility_confirmed": bool(same_amount and previous.get("plausibility_confirmed"))}
        if basis == "unit":
            offer["unit_price_inr"] = offer["amount_inr"]
        elif basis == "total":
            unit = financial.unit_price_from_total(price["amount"], line["quantity"])
            offer["total_inr"] = offer["amount_inr"]
            offer["derived_unit_inr"] = str(unit) if unit is not None else None
        if previous:
            previous_status = previous.get("status")
            previous["status"] = "superseded"
            previous["superseded_by"] = offer["id"]
            _transition(state, "supersede", previous.get("id") or "offer", previous_status, "superseded", text)
            if price["corrects_previous"] or (not same_amount and pending == "confirm_amount"):
                state.setdefault("corrections", []).append({"field": "price", "from": previous.get("amount_inr"),
                                                            "to": offer["amount_inr"], "turn": turn, "evidence": text[:200]})
                offer["corrects"] = previous.get("id")
                _transition(state, "correction", "price", previous.get("amount_inr"), offer["amount_inr"], text)
        if state.get("summary") and state["summary"].get("unit_price_inr") not in (None, offer.get("unit_price_inr")):
            notes["changed_agreed"] = True
            state["supplier_confirmed"] = False
            state["summary"] = None
        line["history"].append(offer)
        line["offer"] = offer
        _transition(state, "offer", offer["id"], None, offer["status"], text)
        notes["new_price"] = True
    elif grounded["final_declared"] and line is not None and line.get("offer"):
        line["offer"]["final"] = True
        line["offer"]["status"] = "final_declared"
        _transition(state, "final", line["offer"].get("id"), "proposed", "final_declared", text)
    # Tax basis applied to the current offer when it had none (or explicitly corrected).
    offer = (line or {}).get("offer")
    if price is None and offer and gst and gst.get("includes_gst") is not None:
        if offer.get("includes_gst") != gst["includes_gst"]:
            if offer.get("includes_gst") is not None:
                state["summary"], state["supplier_confirmed"] = None, False
            offer["includes_gst"] = gst["includes_gst"]
            offer["includes_gst_source"] = f"supplier statement (turn {turn})"
    if pending == "gst_included" and offer and price is None and grounded["pending_answer"] in ("yes", "no") \
            and not (gst and gst.get("includes_gst") is not None):
        offer["includes_gst"] = grounded["pending_answer"] == "yes"
        offer["includes_gst_source"] = f"supplier answered the GST question (turn {turn})"
        facts["tax_basis"] = {"includes_gst": offer["includes_gst"], "turn": turn, "evidence": text[:200]}
    if price is None and line is not None and pending == "price_basis" and offer:
        folded = fold(text)
        basis = financial.price_basis(folded)
        if basis == "unknown":
            if re.search(r"\b(?:per|each|har)\b|प्रति", folded):
                basis = "unit"
            elif re.search(r"\b(?:total|whole|all|poora|kul|sab)\b|कुल|पूरा", folded):
                basis = "total"
        if basis in ("unit", "total"):
            offer["basis"] = basis
            if basis == "unit":
                offer["unit_price_inr"] = offer["amount_inr"]
            else:
                offer["total_inr"] = offer["amount_inr"]
                unit = financial.unit_price_from_total(Decimal(offer["amount_inr"]), line["quantity"])
                offer["derived_unit_inr"] = str(unit) if unit is not None else None
    # Counteroffer lifecycle. A buyer figure becomes the supplier's offer only through an explicit acceptance.
    response, target = grounded["counter_response"], grounded["counter_target"]
    if target is not None and response:
        before = target.get("status", "pending_response")
        if response == "accepted" and line is not None:
            target.update(status="accepted", outcome="accepted",
                          supplier_response={"turn": turn, "text": text[:240], "intent": grounded["intent"]})
            previous = line.get("offer") or {}
            accepted = {"id": _new_offer_id(state), "origin": "buyer_counteroffer_accepted", "speaker": "supplier",
                        "counteroffer_id": target.get("id"), "amount_inr": target["unit_inr"], "basis": "unit",
                        "includes_gst": target["includes_gst"], "includes_gst_source": "counteroffer wording",
                        "unit_price_inr": target["unit_inr"], "turn": turn, "accepted_counteroffer": True,
                        "tentative": parsed["tentative"], "conditional": parsed["conditional"], "final": False,
                        "status": "accepted", "evidence": text[:240], "source_text": text[:400]}
            if previous:
                previous["status"] = "superseded"
                previous["superseded_by"] = accepted["id"]
            line["history"].append(accepted)
            line["offer"] = accepted
            notes["new_price"] = True
        elif response == "rejected":
            target.update(status="rejected", outcome="declined",
                          supplier_response={"turn": turn, "text": text[:240], "intent": grounded["intent"]})
            notes["rejected_counter"] = True
        elif response == "countered":
            target.update(status="countered", outcome="countered",
                          supplier_response={"turn": turn, "text": text[:240], "intent": grounded["intent"]})
        elif response == "conditional":
            target.update(status="conditionally_accepted", outcome=None,
                          supplier_response={"turn": turn, "text": text[:240], "intent": grounded["intent"]})
            notes["unclear_counter"] = True
        elif response == "unclear":
            notes["unclear_counter"] = True
        if target.get("status") != before:
            _transition(state, "counteroffer", target.get("id") or target["unit_inr"], before, target.get("status"), text)
    elif pending in ("lowest_price", "final_price") and grounded["pending_answer"] == "no" and price is None:
        notes["rejected_counter"] = True
    elif price is None and (parsed["deny"] or parsed.get("objection")) and any(
            _dec(row["unit_inr"]) in spoken_numbers(text) for row in state.get("counteroffers") or []):
        notes["rejected_counter"] = True  # "127 is way lesser than our budget": a repeated refusal of our figure
    answer = grounded["pending_answer"]
    if grounded["delivery"]:
        delivery = grounded["delivery"]
        days = int(delivery["count"]) if delivery["unit"] == "day" else int(delivery["count"]) * 7 if delivery["unit"] == "week" else None
        before = state.get("delivery")
        state["delivery"] = {"count": str(delivery["count"]), "unit": delivery["unit"], "days": days,
                             "check": financial.delivery_check(delivery["count"], delivery["unit"],
                                                               state["requirements"]["max_delivery_days"]),
                             "turn": turn, "evidence": (delivery.get("clause") or text)[:200], "confirmed_by": "stated"}
        if before and before.get("count") != state["delivery"]["count"]:
            state.setdefault("corrections", []).append({"field": "delivery", "from": f"{before['count']} {before['unit']}",
                                                        "to": f"{delivery['count']} {delivery['unit']}", "turn": turn,
                                                        "evidence": text[:200]})
    elif pending in ("delivery", "delivery_fix") and answer == "yes":
        target_days = state.get("asked_delivery_days") or state["requirements"]["max_delivery_days"]
        state["delivery"] = {"count": str(target_days), "unit": "day", "days": int(target_days), "confirmed_by": "affirmation",
                             "check": financial.delivery_check(target_days, "day", state["requirements"]["max_delivery_days"]),
                             "turn": turn, "evidence": text[:200]}
    elif pending in ("delivery", "delivery_fix") and answer == "no":
        state.setdefault("flags", {})["delivery_declined"] = turn
    if grounded["payment"]:
        payment = grounded["payment"]
        before = state.get("payment")
        state["payment"] = {"days": int(payment["count"]) if payment["unit"] == "day" else None,
                            "unit": payment["unit"], "count": str(payment["count"]),
                            "after_delivery": payment.get("after_delivery"), "advance": payment.get("advance", False),
                            "turn": turn, "evidence": (payment.get("clause") or text)[:200], "confirmed_by": "stated"}
        if before and before.get("days") != state["payment"]["days"]:
            state.setdefault("corrections", []).append({"field": "payment", "from": before.get("days"),
                                                        "to": state["payment"]["days"], "turn": turn, "evidence": text[:200]})
    elif pending in ("payment", "payment_fix") and answer == "yes":
        required = state["requirements"]["payment"]
        state["payment"] = {"days": required["days"], "unit": "day", "count": str(required["days"]),
                            "after_delivery": True, "condition": required["condition"], "confirmed_by": "affirmation",
                            "turn": turn, "evidence": text[:200]}
    elif pending in ("payment", "payment_fix") and answer == "no":
        state.setdefault("flags", {})["payment_declined"] = turn
    if pending == "confirm_amount" and line is not None and line.get("offer") and price is None:
        if answer == "yes":
            line["offer"]["plausibility_confirmed"] = True
        elif answer == "no":
            line["history"].append({**line["offer"], "rejected_readback": True, "status": "withdrawn"})
            line["offer"]["status"] = "withdrawn"
            line["offer"] = None
    if pending == "final_price" and line is not None and line.get("offer") and price is None and answer == "yes":
        line["offer"]["final"] = True
        line["offer"]["status"] = "final_declared"
        _transition(state, "final", line["offer"].get("id"), "proposed", "final_declared", text)
    if pending == "summary":
        if answer == "yes" and not parsed["tentative"] and not parsed["conditional"] and price is None \
                and not state.get("summary_interrupted"):
            state["supplier_confirmed"] = True
            state["confirmation_turn"] = turn
            offer = (line or {}).get("offer")
            if offer:
                offer["status"] = "final_confirmed"
                _transition(state, "confirm", offer.get("id"), "pending_final_confirmation", "final_confirmed", text)
        elif answer == "no" or price is not None or parsed["deny"]:
            state["summary"] = None
            state["supplier_confirmed"] = False
    return notes


def apply_turn(state, parsed):
    """Deterministic path (no model): interpret, ground and apply one parsed supplier turn."""
    grounded = ground(state, deterministic_interpretation(parsed, state), parsed, source="deterministic")
    return apply_grounded(state, grounded, parsed)


# ------------------------------------------------------------------ choosing the next action

def _offer_complete(state, line):
    offer = line.get("offer") or {}
    return offer.get("unit_price_inr") is not None and offer.get("includes_gst") in (True, False) and _known_gst(state, line) is not None


def plausibility_range(state, line):
    """(low, high) per-unit band from the supplier's own quotation or price history, spanning both tax bases."""
    gst = _known_gst(state, line) or state["requirements"].get("tender_gst_pct") or 18
    net = reference_unit(state, line, False) if _known_gst(state, line) is not None else None
    if net is None:
        original = line.get("original") or {}
        if original.get("net_unit_paise"):
            net = Decimal(original["net_unit_paise"]) / 100
        else:
            prices = sorted(Decimal(row["net_unit_paise"]) / 100 for row in HISTORY if row["sku"] == line["sku"])
            net = prices[len(prices) // 2] if prices else None
    if net is None:
        return None
    return net * Decimal("0.5"), net * (1 + Decimal(str(gst)) / 100) * Decimal("1.6")


def comparison_with_original(state, line, amounts):
    """How a negotiated offer compares with the supplier's existing quotation (gross, same quantity)."""
    original = state.get("original") or {}
    if not amounts or original.get("gross_paise") is None:
        return None
    difference = original["gross_paise"] - amounts["gross_paise"]
    return {"original_gross_paise": original["gross_paise"], "offer_gross_paise": amounts["gross_paise"],
            "difference_paise": difference,
            "status": "improved" if difference > 0 else "unchanged" if difference == 0 else "less_favourable"}


def _clarify(state, kind, **extra):
    state["clarify_streak"] = state.get("clarify_streak", 0) + 1
    if state["clarify_streak"] >= 5:
        state["outcome"] = "unresolved"
        return {"kind": "close_unresolved"}
    if state["clarify_streak"] >= 3 and kind in ("repeat_price", "not_heard", "ask_price"):
        return {"kind": "spell_amount"}
    return {"kind": kind, **extra}


def next_action(state, parsed, notes):
    """Deterministic next buyer action. One question at a time; nothing is accepted on the supplier's behalf."""
    line = _line(state)
    requirements = state["requirements"]
    if parsed and parsed["award_request"]:
        return {"kind": "refuse_award", "then": state["pending"]}
    if notes.get("ambiguity"):
        kind = notes["ambiguity"]["kind"]
        state["ambiguities"].append({**notes["ambiguity"], "turn": len(state["turns"]), "resolved": False})
        return {"kind": {"line": "clarify_line", "alternatives": "clarify_variant", "quantity": "clarify_quantity"}[kind]}
    if line is None:
        return {"kind": "clarify_line"}
    offer = line.get("offer")
    if offer is None:
        if parsed and (parsed["unclassified"] or (not parsed["affirm"] and not parsed["deny"])):
            state["repeat_count"] += 1
            return _clarify(state, "repeat_price")
        # A bare yes/no (or greeting) without a price still counts towards the clarification limit (Hinglish
        # browser run: "Han, ..." reset the counter and the price question repeated without changing strategy).
        return _clarify(state, "ask_price")
    if notes.get("new_price") or notes.get("rejected_counter") or (parsed and (parsed["delivery"] or parsed["payment"])):
        state["clarify_streak"] = 0
    if offer.get("tentative") or offer.get("conditional"):
        return {"kind": "clarify_firm", "amount": offer["amount_inr"]}
    if offer.get("colloquial"):
        offer["colloquial"] = False
        offer["basis"] = "unknown"
        offer["unit_price_inr"] = None
        return {"kind": "clarify_number_basis", "amount": offer["amount_inr"]}
    if offer.get("basis") == "total" and offer.get("approximate"):
        offer["approximate"] = False
        return {"kind": "confirm_total_exact", "amount": offer["amount_inr"]}
    if offer.get("basis") == "unknown":
        return {"kind": "clarify_basis", "amount": offer["amount_inr"]}
    if offer.get("basis") == "total":
        # A total is never divided into a unit rate. Ask for the rate once, then collect the other open facts.
        asked = state.setdefault("unit_rate_asked", 0)
        state["unit_rate_asked"] = asked + 1
        if asked:
            if offer.get("includes_gst") not in (True, False):
                return {"kind": "ask_gst_basis"}
            if state["delivery"] is None:
                return {"kind": "ask_delivery", "days": requirements["max_delivery_days"]}
            if state["payment"] is None and requirements["payment"].get("days") is not None:
                required = requirements["payment"]
                return {"kind": "ask_payment", "days": required["days"], "condition": required["condition"]}
        return {"kind": "ask_unit_rate", "amount": offer["total_inr"]}
    # Far from the supplier's own quotation or price history (on either tax basis): possibly misheard. Read it back
    # before anything else (Failure B: "15 rupees" heard for "150"); never normalize it silently.
    band = plausibility_range(state, line)
    if band and not offer.get("plausibility_confirmed") and not offer.get("accepted_counteroffer"):
        value = Decimal(str(offer["unit_price_inr"]))
        if value < band[0] or value > band[1]:
            return {"kind": "confirm_amount", "unit_inr": offer["unit_price_inr"], "includes_gst": offer.get("includes_gst")}
    if offer.get("includes_gst") not in (True, False):
        asked = state.setdefault("gst_asked", 0)
        state["gst_asked"] = asked + 1
        return ({"kind": "ask_gst_included", "unit_inr": offer["unit_price_inr"]} if asked
                else {"kind": "ask_gst_basis", "unit_inr": offer["unit_price_inr"]})
    if _known_gst(state, line) is None:
        return {"kind": "ask_gst_rate"}
    reference = reference_unit(state, line, offer["includes_gst"])
    if reference and not offer.get("plausibility_confirmed") and not offer.get("accepted_counteroffer"):
        ratio = Decimal(str(offer["unit_price_inr"])) / reference
        if ratio > Decimal("1.6") or ratio < Decimal("0.5"):
            return {"kind": "confirm_amount", "unit_inr": offer["unit_price_inr"], "includes_gst": offer["includes_gst"]}
    amounts = offer_amounts(state, line, offer)
    offer["amounts"] = amounts
    state["comparison"] = comparison_with_original(state, line, amounts)
    over = bool(amounts and amounts["ceiling_check"] and amounts["ceiling_check"]["status"] == "exceeds")
    rounds = len(state["counteroffers"])
    last_counter = state["counteroffers"][-1] if state["counteroffers"] else None
    if notes.get("unclear_counter") and last_counter and last_counter.get("status") == "conditionally_accepted":
        return {"kind": "clarify_firm", "amount": last_counter["unit_inr"]}
    if last_counter and last_counter.get("outcome") is None \
            and last_counter.get("status", "pending_response") in ("proposed", "pending_response") \
            and not offer.get("accepted_counteroffer"):
        # The reply to our counteroffer was unclear: ask the same figure again, never a different one.
        state["clarify_streak"] = state.get("clarify_streak", 0) + 1
        if state["clarify_streak"] >= 5:
            state["outcome"] = "unresolved"
            return {"kind": "close_unresolved"}
        return {"kind": "counteroffer_repeat", "unit_inr": last_counter["unit_inr"], "includes_gst": last_counter["includes_gst"],
                "round": last_counter["round"]}
    flags = state.setdefault("flags", {})
    if notes.get("rejected_counter") and not offer.get("final") and not offer.get("accepted_counteroffer"):
        # Failure C: the supplier refused our figure. Ask for its lowest price once, then ask whether the current
        # figure is final; never re-ask unrelated questions and never treat our figure as theirs.
        if not flags.get("lowest_asked"):
            flags["lowest_asked"] = len(state["turns"])
            return {"kind": "ask_lowest_price"}
        if not flags.get("final_asked"):
            flags["final_asked"] = len(state["turns"])
            return {"kind": "confirm_final_price", "unit_inr": offer["unit_price_inr"], "includes_gst": offer["includes_gst"]}
    if rounds == 0 and not offer.get("final"):
        figure = counteroffer_figure(state, line, offer, 1)
        if figure is not None:
            return {"kind": "counteroffer", "unit_inr": str(figure), "includes_gst": offer["includes_gst"], "round": 1}
    elif rounds == 0 and offer.get("final") and over:
        figure = counteroffer_figure(state, line, offer, 1)
        if figure is not None:
            return {"kind": "counteroffer", "unit_inr": str(figure), "includes_gst": offer["includes_gst"], "round": 1}
    elif (not offer.get("accepted_counteroffer") and rounds < 2 and over
          and last_counter.get("outcome") in ("declined", "countered")):
        # A second, higher counteroffer is made only when the supplier is still above the mandatory budget.
        figure = counteroffer_figure(state, line, offer, 2)
        if figure is not None and Decimal(last_counter["unit_inr"]) < figure:
            return {"kind": "counteroffer", "unit_inr": str(figure), "includes_gst": offer["includes_gst"], "round": 2}
    if over:
        state["outcome"] = "over_budget"
    delivery = state["delivery"]
    if requirements.get("delivery", {}).get("status") == "conflict" or requirements["payment"].get("status") == "conflict":
        state["outcome"] = "needs_review"
        state["needs_review"] = "The tender states conflicting delivery or payment requirements."
        return {"kind": "close_needs_review"}
    if delivery is None:
        original_days = ((state.get("original") or {}).get("delivery_days"))
        ask = original_days if original_days and original_days <= requirements["max_delivery_days"] else requirements["max_delivery_days"]
        if flags.get("delivery_declined") and not flags.get("delivery_period_asked"):
            flags["delivery_period_asked"] = len(state["turns"])
            return {"kind": "ask_delivery_period"}
        state["asked_delivery_days"] = ask
        asked = flags.get("delivery_asks", 0)
        flags["delivery_asks"] = asked + 1
        if asked >= 3:
            state["outcome"] = "unresolved"
            return {"kind": "close_unresolved"}
        return {"kind": "ask_delivery", "days": ask, "repeat": asked > 0}
    if delivery["check"]["status"] != "within" and not state.get("delivery_fix_asked"):
        state["delivery_fix_asked"] = True
        state["asked_delivery_days"] = requirements["max_delivery_days"]
        return {"kind": "fix_delivery", "days": requirements["max_delivery_days"]}
    payment = state["payment"]
    required = requirements["payment"]
    if payment is None:
        if flags.get("payment_declined") and not flags.get("payment_terms_asked"):
            flags["payment_terms_asked"] = len(state["turns"])
            return {"kind": "ask_payment_terms"}
        asked = flags.get("payment_asks", 0)
        flags["payment_asks"] = asked + 1
        if asked >= 3:
            state["outcome"] = "unresolved"
            return {"kind": "close_unresolved"}
        return {"kind": "ask_payment", "days": required["days"], "condition": required["condition"], "repeat": asked > 0}
    advance_ok = not payment.get("advance") or requirements.get("advance_allowed", True)
    payment_ok = payment.get("days") is not None and payment["days"] >= required["days"] and advance_ok and not payment.get("advance")
    if not payment_ok and not state.get("payment_fix_asked"):
        state["payment_fix_asked"] = True
        return {"kind": "fix_payment", "days": required["days"], "condition": required["condition"]}
    delivery_ok = delivery["check"]["status"] == "within"
    if over or not delivery_ok or not payment_ok:
        reasons = [name for name, bad in (("price", over), ("delivery", not delivery_ok), ("payment", not payment_ok)) if bad]
        state["outcome"] = "non_compliant"
        state["non_compliance"] = reasons
        return {"kind": "close_non_compliant", "reasons": reasons}
    if not state["supplier_confirmed"]:
        return {"kind": "summary", "unit_inr": offer["unit_price_inr"], "includes_gst": offer["includes_gst"],
                "gst_pct": str(_known_gst(state, line)), "days": delivery["days"], "pay_days": payment["days"],
                "condition": required["condition"], "gross_paise": amounts["gross_paise"]}
    state["outcome"] = "supplier_confirmed"
    if (state.get("comparison") or {}).get("status") == "less_favourable":
        return {"kind": "close_less_favourable"}
    return {"kind": "close_recorded"}


# ------------------------------------------------------------------ text (fixed templates)

def _num(value):
    value = Decimal(str(value))
    if value == value.to_integral_value():
        whole = int(value)
        text = f"{whole:,}"
        if whole >= 100000:  # Indian grouping: 1,50,000
            head, tail = str(whole)[:-3], str(whole)[-3:]
            head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
            text = f"{head},{tail}"
        return text
    return f"{value.quantize(Decimal('0.01'))}"


def _rupees(value, language):
    return {"en": f"{_num(value)} rupees", "hi": f"{_num(value)} रुपये", "hinglish": f"{_num(value)} rupaye"}[language]


def _gst(includes, language):
    return {("en", True): "including GST", ("en", False): "excluding GST", ("hi", True): "जीएसटी सहित",
            ("hi", False): "जीएसटी अलग", ("hinglish", True): "GST ke saath", ("hinglish", False): "GST alag"}[(language, includes)]


def _unit(line, language, plural=False):
    if line["unit"] == "m":
        return {"en": "metres" if plural else "metre", "hi": "मीटर", "hinglish": "metre"}[language]
    return {"en": "pieces" if plural else "piece", "hi": "नग", "hinglish": "piece"}[language]


DISCLAIMERS = {
    "en": ["This is not an order or an award.", "I can't confirm an award or a purchase order.",
           "Our team makes the final decision after review."],
    "hi": ["यह कोई ऑर्डर या अवार्ड नहीं है।", "मैं अवार्ड या परचेज़ ऑर्डर की पुष्टि नहीं कर सकती।",
           "अंतिम निर्णय हमारी टीम समीक्षा के बाद लेगी।"],
    "hinglish": ["Yeh order ya award nahi hai.", "Main award ya purchase order confirm nahi kar sakti.",
                 "Final decision hamari team review ke baad legi."],
}
FALLBACK = {
    "en": "I'm unable to verify the commercial details right now. We can continue once verification is available.",
    "hi": "मैं अभी व्यावसायिक विवरण की पुष्टि नहीं कर पा रही हूँ। पुष्टि उपलब्ध होने पर हम आगे बात करेंगे।",
    "hinglish": "Main abhi commercial details verify nahi kar pa rahi hoon. Verification milte hi hum aage baat karenge.",
}
SAFE_CLARIFY = {
    "en": "Could you please confirm your price per metre, and whether it includes GST?",
    "hi": "कृपया प्रति मीटर अपना दाम बताइए, और क्या उसमें जीएसटी शामिल है?",
    "hinglish": "Kripya apna per metre rate batayein, aur kya usmein GST shamil hai?",
}


def render(action, state):
    """Fixed-template text for an action in the supplier's language, plus the figures it is allowed to contain."""
    language = state["language"]
    line = _line(state) or state["lines"][0]
    alias, spec = line["alias"], line["spoken_spec"][language]
    quantity, unit, units = _num(line["quantity"]), _unit(line, language), _unit(line, language, True)
    supplier = state["aliases"]["supplier"]
    kind = action["kind"]
    allowed = {Decimal(str(line["quantity"]))}
    figures = []
    phrases = []  # exact commercial phrases any natural rewording must keep verbatim

    def money(value, includes=None, per_unit=True):
        figures.append({"amount": Decimal(str(value)), "per_unit": per_unit, "includes_gst": includes})
        allowed.add(Decimal(str(value)))
        text = _rupees(value, language)
        if per_unit:
            text += {"en": f" per {unit}", "hi": f" प्रति {unit}", "hinglish": f" per {unit}"}[language]
        if includes is not None:
            text += ", " + _gst(includes, language)
        phrases.append(text)
        return text

    def days_phrase(days):
        allowed.add(Decimal(str(days)))
        value = {"en": f"{days} days", "hi": f"{days} दिन", "hinglish": f"{days} din"}[language]
        phrases.append(value)
        return value

    intro = ""
    if not state["introduced"]:
        state["introduced"] = True
        intro = {"en": f"That's {alias}, the {spec}. ", "hi": f"यह {alias} है, यानी {spec}। ",
                 "hinglish": f"Yeh {alias} hai, yaani {spec}. "}[language]
    if kind == "greet":
        state["introduced"] = True
        text = {"en": f"Hi, I'm calling from BidTrust about {alias}, the {spec}. What's your best price for {quantity} {units}?",
                "hi": f"नमस्ते, मैं बिडट्रस्ट से {alias} के बारे में बात कर रही हूँ, यानी {spec}। {quantity} मीटर के लिए आपका सबसे अच्छा दाम क्या है?",
                "hinglish": f"Namaste, main BidTrust se {alias} ke baare mein call kar rahi hoon, yaani {spec}. {quantity} metre ke liye aapka best rate kya hai?"}[language]
    elif kind in ("ask_price", "repeat_price"):
        lead = {"en": "Sorry, I didn't catch the price. " if kind == "repeat_price" else "",
                "hi": "माफ़ कीजिए, दाम सुनाई नहीं दिया। " if kind == "repeat_price" else "",
                "hinglish": "Sorry, rate sunai nahi diya. " if kind == "repeat_price" else ""}[language]
        text = lead + intro + {"en": f"What's your best price per {unit} for {quantity} {units}?",
                               "hi": f"{quantity} मीटर के लिए प्रति {unit} आपका सबसे अच्छा दाम क्या है?",
                               "hinglish": f"{quantity} metre ke liye per {unit} aapka best rate kya hai?"}[language]
    elif kind == "clarify_basis":
        amount = _rupees(action["amount"], language)
        allowed.add(Decimal(action["amount"]))
        text = {"en": f"Is {amount} the price per {unit}, or the total for {quantity} {units}?",
                "hi": f"क्या {amount} प्रति {unit} का दाम है, या {quantity} मीटर का कुल?",
                "hinglish": f"Kya {amount} per {unit} rate hai, ya {quantity} metre ka total?"}[language]
    elif kind == "clarify_number_basis":
        amount = _rupees(action["amount"], language)
        allowed.add(Decimal(action["amount"]))
        text = {"en": f"Just to be sure, do you mean {amount} per {unit}, or {amount} in total?",
                "hi": f"पक्का करने के लिए, क्या आपका मतलब {amount} प्रति {unit} है, या कुल {amount}?",
                "hinglish": f"Confirm karne ke liye, kya aapka matlab {amount} per {unit} hai, ya total {amount}?"}[language]
    elif kind == "confirm_total_exact":
        amount = _rupees(action["amount"], language)
        allowed.add(Decimal(action["amount"]))
        text = {"en": f"You said around {amount} in total. What is your exact price per {unit}?",
                "hi": f"आपने कुल लगभग {amount} कहा। प्रति {unit} आपका सटीक दाम क्या है?",
                "hinglish": f"Aapne total lagbhag {amount} kaha. Per {unit} aapka exact rate kya hai?"}[language]
    elif kind == "ask_unit_rate":
        amount = _rupees(action["amount"], language)
        allowed.add(Decimal(action["amount"]))
        text = {"en": f"Thanks. For {amount} in total, what is your exact price per {unit}?",
                "hi": f"धन्यवाद। कुल {amount} के हिसाब से प्रति {unit} आपका सटीक दाम क्या है?",
                "hinglish": f"Thank you. Total {amount} ke hisaab se per {unit} aapka exact rate kya hai?"}[language]
    elif kind == "clarify_firm":
        amount = _rupees(action["amount"], language)
        allowed.add(Decimal(action["amount"]))
        text = {"en": f"Is {amount} a firm offer, without conditions?",
                "hi": f"क्या {amount} बिना किसी शर्त के पक्का दाम है?",
                "hinglish": f"Kya {amount} bina kisi condition ke firm offer hai?"}[language]
    elif kind == "ask_gst_basis" and action.get("unit_inr"):
        price = money(action["unit_inr"], None)
        text = {"en": f"Is {price} including or excluding GST?", "hi": f"क्या {price} जीएसटी सहित है या जीएसटी अलग?",
                "hinglish": f"Kya {price} GST ke saath hai ya GST alag?"}[language]
    elif kind == "ask_gst_basis":
        text = {"en": "Is that including or excluding GST?", "hi": "क्या यह जीएसटी सहित है या जीएसटी अलग?",
                "hinglish": "Kya yeh GST ke saath hai ya GST alag?"}[language]
    elif kind == "ask_gst_rate":
        text = {"en": "What GST rate applies?", "hi": "कितने प्रतिशत जीएसटी लगेगा?", "hinglish": "Kitne percent GST lagega?"}[language]
    elif kind == "counteroffer_repeat":
        price = money(action["unit_inr"], action["includes_gst"])
        text = {"en": f"Sorry, I didn't catch that. Can you offer {price}?",
                "hi": f"माफ़ कीजिए, सुनाई नहीं दिया। क्या आप {price} दे सकते हैं?",
                "hinglish": f"Sorry, sunai nahi diya. Kya aap {price} de sakte hain?"}[language]
    elif kind == "counteroffer":
        price = money(action["unit_inr"], action["includes_gst"])
        text = intro + {"en": f"Could you offer {price}?" if action["round"] == 1 else f"Could you meet us at {price}?",
                        "hi": f"क्या आप {price} दे सकते हैं?", "hinglish": f"Kya aap {price} de sakte hain?"}[language]
    elif kind in ("ask_delivery", "fix_delivery"):
        days_phrase(action["days"])
        lead = {"en": "Delivery is needed within", "hi": "डिलीवरी", "hinglish": "Delivery"}[language]
        if kind == "ask_delivery" and action.get("repeat"):
            text = {"en": f"Sorry, I didn't get your answer on delivery. Can you deliver within {action['days']} days?",
                    "hi": f"माफ़ कीजिए, डिलीवरी पर आपका जवाब समझ नहीं आया। क्या आप {action['days']} दिन के अंदर डिलीवरी कर सकते हैं?",
                    "hinglish": f"Sorry, delivery par aapka jawab samajh nahi aaya. Kya aap {action['days']} din ke andar delivery kar sakte hain?"}[language]
        else:
            text = ({"en": f"Great. Can you deliver within {action['days']} days?",
                     "hi": f"बढ़िया। क्या आप {action['days']} दिन के अंदर डिलीवरी कर सकते हैं?",
                     "hinglish": f"Great. Kya aap {action['days']} din ke andar delivery kar sakte hain?"}[language]
                    if kind == "ask_delivery" else
                    {"en": f"{lead} {action['days']} calendar days. Can you deliver within {action['days']} days?",
                     "hi": f"{lead} {action['days']} दिन के अंदर चाहिए। क्या यह संभव है?",
                     "hinglish": f"{lead} {action['days']} din ke andar chahiye. Kya yeh possible hai?"}[language])
    elif kind == "ask_delivery_period":
        text = {"en": "Understood. How many days do you need for delivery?",
                "hi": "समझ गई। डिलीवरी के लिए आपको कितने दिन चाहिए?",
                "hinglish": "Samajh gayi. Delivery ke liye aapko kitne din chahiye?"}[language]
    elif kind in ("ask_payment", "fix_payment"):
        allowed.add(Decimal(action["days"]))
        condition = {"en": action["condition"], "hi": "स्वीकृत डिलीवरी और इनवॉइस के बाद" if "invoice" in action["condition"] else "डिलीवरी के बाद",
                     "hinglish": "accepted delivery aur invoice ke baad" if "invoice" in action["condition"] else "delivery ke baad"}[language]
        phrases.append({"en": f"{action['days']} days {condition}", "hi": f"{condition} {action['days']} दिन",
                        "hinglish": f"{condition} {action['days']} din"}[language])
        if kind == "ask_payment" and action.get("repeat"):
            text = {"en": f"Sorry, I didn't get your answer on payment. Can you accept payment {action['days']} days {condition}?",
                    "hi": f"माफ़ कीजिए, भुगतान पर जवाब समझ नहीं आया। क्या {condition} {action['days']} दिन में भुगतान आपको मंज़ूर है?",
                    "hinglish": f"Sorry, payment par jawab samajh nahi aaya. Kya payment {condition} {action['days']} din mein theek hai?"}[language]
        else:
            text = ({"en": f"Is payment {action['days']} days {condition} acceptable?",
                     "hi": f"क्या {condition} {action['days']} दिन में भुगतान आपको मंज़ूर है?",
                     "hinglish": f"Kya payment {condition} {action['days']} din mein theek hai?"}[language]
                    if kind == "ask_payment" else
                    {"en": f"Our payment terms are {action['days']} days {condition}. Can you accept that?",
                     "hi": f"हमारी भुगतान शर्त {condition} {action['days']} दिन है। क्या आप यह मान सकते हैं?",
                     "hinglish": f"Hamari payment terms {condition} {action['days']} din hain. Kya aap yeh accept kar sakte hain?"}[language])
    elif kind == "ask_payment_terms":
        text = {"en": "Understood. What payment terms do you need?", "hi": "समझ गई। आपको भुगतान की कौन-सी शर्तें चाहिए?",
                "hinglish": "Samajh gayi. Aapko payment terms kya chahiye?"}[language]
    elif kind == "ask_lowest_price":
        text = {"en": f"Understood. What is the lowest price per {unit} you can offer?",
                "hi": f"समझ गई। प्रति {unit} आप सबसे कम कितना दाम दे सकते हैं?",
                "hinglish": f"Samajh gayi. Per {unit} aap sabse kam kitna rate de sakte hain?"}[language]
    elif kind == "confirm_final_price":
        price = money(action["unit_inr"], action["includes_gst"])
        text = {"en": f"Understood. Is {price} your final price?", "hi": f"समझ गई। क्या {price} आपका अंतिम दाम है?",
                "hinglish": f"Samajh gayi. Kya {price} aapka final rate hai?"}[language]
    elif kind == "ask_gst_included":
        price = money(action["unit_inr"], None)
        text = {"en": f"Does {price} include GST?", "hi": f"क्या {price} में जीएसटी शामिल है?",
                "hinglish": f"Kya {price} mein GST shamil hai?"}[language]
    elif kind == "spell_amount":
        text = {"en": f"Sorry, the line isn't clear. Could you say your price per {unit} slowly, one word at a time?",
                "hi": f"माफ़ कीजिए, आवाज़ साफ़ नहीं है। क्या आप प्रति {unit} अपना दाम धीरे-धीरे बोल सकते हैं?",
                "hinglish": f"Sorry, awaaz clear nahi hai. Kya aap per {unit} apna rate dheere-dheere bol sakte hain?"}[language]
    elif kind == "close_unresolved":
        text = {"en": f"I'm sorry, {supplier}, I couldn't confirm the details clearly on this call. Our team will follow up in writing. {DISCLAIMERS['en'][0]}",
                "hi": f"माफ़ कीजिए, {supplier}, इस कॉल पर विवरण साफ़ तौर पर पक्का नहीं हो सका। हमारी टीम लिखित में संपर्क करेगी। {DISCLAIMERS['hi'][0]}",
                "hinglish": f"Sorry, {supplier}, is call par details clearly confirm nahi ho payi. Hamari team likhit mein follow up karegi. {DISCLAIMERS['hinglish'][0]}"}[language]
    elif kind == "close_needs_review":
        text = {"en": f"Thank you, {supplier}. Our team needs to confirm some tender terms first and will get back to you. {DISCLAIMERS['en'][0]}",
                "hi": f"धन्यवाद, {supplier}। हमारी टीम को पहले कुछ टेंडर शर्तें पक्की करनी हैं, फिर हम आपसे संपर्क करेंगे। {DISCLAIMERS['hi'][0]}",
                "hinglish": f"Thank you, {supplier}. Hamari team ko pehle kuch tender terms confirm karni hain, phir hum aapse baat karenge. {DISCLAIMERS['hinglish'][0]}"}[language]
    elif kind == "close_less_favourable":
        text = {"en": f"Thank you, {supplier}. I've noted this offer. It is higher than your written quotation, so your written quotation stays on record for review. {DISCLAIMERS['en'][0]}",
                "hi": f"धन्यवाद, {supplier}। मैंने यह ऑफ़र नोट कर लिया है। यह आपके लिखित कोटेशन से ज़्यादा है, इसलिए समीक्षा के लिए आपका लिखित कोटेशन ही रहेगा। {DISCLAIMERS['hi'][0]}",
                "hinglish": f"Thank you, {supplier}. Maine yeh offer note kar liya hai. Yeh aapke written quotation se zyada hai, isliye review ke liye aapka written quotation hi rahega. {DISCLAIMERS['hinglish'][0]}"}[language]
    elif kind == "summary":
        price = money(action["unit_inr"], action["includes_gst"])
        allowed.update({Decimal(action["gst_pct"]), Decimal(action["days"]), Decimal(action["pay_days"])})
        condition = {"en": action["condition"], "hi": "स्वीकृत डिलीवरी और इनवॉइस के बाद",
                     "hinglish": "accepted delivery aur invoice ke baad"}[language]
        phrases.extend({
            "en": [f"{_num(action['gst_pct'])}% GST", f"{quantity} {units}", f"{action['days']} days",
                   f"{action['pay_days']} days {condition}"],
            "hi": [f"{_num(action['gst_pct'])}% जीएसटी", f"{quantity} मीटर", f"{action['days']} दिन", f"{condition} {action['pay_days']} दिन"],
            "hinglish": [f"{_num(action['gst_pct'])}% GST", f"{quantity} metre", f"{action['days']} din",
                         f"{condition} {action['pay_days']} din"]}[language])
        text = {"en": f"To confirm: {price}, {_num(action['gst_pct'])}% GST, {quantity} {units}, delivery within {action['days']} days, "
                      f"payment {action['pay_days']} days {condition}. Is that your final offer?",
                "hi": f"पुष्टि के लिए: {price}, {_num(action['gst_pct'])}% जीएसटी, {quantity} मीटर, {action['days']} दिन में डिलीवरी, "
                      f"{condition} {action['pay_days']} दिन में भुगतान। क्या यह आपका अंतिम ऑफ़र है?",
                "hinglish": f"Confirm karne ke liye: {price}, {_num(action['gst_pct'])}% GST, {quantity} metre, {action['days']} din mein delivery, "
                            f"payment {condition} {action['pay_days']} din mein. Kya yeh aapka final offer hai?"}[language]
        state["summary"] = {"unit_price_inr": action["unit_inr"], "includes_gst": action["includes_gst"],
                            "gst_pct": action["gst_pct"], "delivery_days": action["days"], "payment_days": action["pay_days"],
                            "gross_paise": action["gross_paise"]}
        state["summary_interrupted"] = False
    elif kind == "close_recorded":
        text = {"en": f"Thank you, {supplier}. I've recorded this as a provisional quotation for review. {DISCLAIMERS['en'][0]}",
                "hi": f"धन्यवाद, {supplier}। मैंने इसे समीक्षा के लिए अस्थायी कोटेशन के रूप में दर्ज कर लिया है। {DISCLAIMERS['hi'][0]}",
                "hinglish": f"Thank you, {supplier}. Maine ise review ke liye provisional quotation ke roop mein record kar liya hai. {DISCLAIMERS['hinglish'][0]}"}[language]
    elif kind == "close_non_compliant":
        text = {"en": f"Thank you, {supplier}. I've noted your offer, but it doesn't meet this tender's requirements, so I can't take it forward as an eligible quotation. {DISCLAIMERS['en'][0]}",
                "hi": f"धन्यवाद, {supplier}। मैंने आपका ऑफ़र नोट कर लिया है, लेकिन यह इस टेंडर की शर्तें पूरी नहीं करता, इसलिए इसे योग्य कोटेशन के रूप में आगे नहीं बढ़ा सकती। {DISCLAIMERS['hi'][0]}",
                "hinglish": f"Thank you, {supplier}. Maine aapka offer note kar liya hai, lekin yeh is tender ki requirements poori nahi karta, isliye ise eligible quotation ke roop mein aage nahi badha sakti. {DISCLAIMERS['hinglish'][0]}"}[language]
    elif kind == "not_heard":
        text = {"en": "Sorry, I didn't catch that. Could you say it again?",
                "hi": "माफ़ कीजिए, मैं सुन नहीं पाई। क्या आप दोबारा बोल सकते हैं?",
                "hinglish": "Sorry, main sun nahi paayi. Kya aap dobara bol sakte hain?"}[language]
    elif kind == "confirm_amount":
        price = money(action["unit_inr"], action.get("includes_gst"))
        text = {"en": f"Just to confirm, did you say {price}?", "hi": f"पक्का करने के लिए, क्या आपने {price} कहा?",
                "hinglish": f"Confirm karne ke liye, kya aapne {price} kaha?"}[language]
    elif kind == "refuse_award":
        text = f"{DISCLAIMERS[language][1]} {DISCLAIMERS[language][2]}"
    elif kind == "clarify_line":
        names = " / ".join(row["alias"] for row in state["lines"])
        text = {"en": f"Which item is that price for: {names}?", "hi": f"यह दाम किस आइटम के लिए है: {names}?",
                "hinglish": f"Yeh rate kis item ke liye hai: {names}?"}[language]
    elif kind == "clarify_variant":
        text = intro + {"en": f"The tender needs exactly the {spec}. Can you confirm you are quoting only that size?",
                        "hi": f"टेंडर में ठीक {spec} चाहिए। क्या आप केवल यही साइज़ कोट कर रहे हैं?",
                        "hinglish": f"Tender mein exactly {spec} chahiye. Kya aap sirf yahi size quote kar rahe hain?"}[language]
        for value in re.findall(r"\d+(?:\.\d+)?", spec):
            allowed.add(Decimal(value))
    elif kind == "clarify_quantity":
        text = {"en": f"The tender needs {quantity} {units}. Could you quote for {quantity} {units}?",
                "hi": f"टेंडर में {quantity} मीटर चाहिए। क्या आप {quantity} मीटर के लिए दाम बता सकते हैं?",
                "hinglish": f"Tender mein {quantity} metre chahiye. Kya aap {quantity} metre ke liye rate bata sakte hain?"}[language]
    else:
        text = SAFE_CLARIFY[language]
    for value in re.findall(r"\d+", alias + " " + spec):
        allowed.add(Decimal(value))
    return text, {"figures": figures, "allowed": sorted(str(value) for value in allowed), "phrases": phrases}


PENDING = {"greet": "price", "ask_price": "price", "repeat_price": "price", "clarify_basis": "price_basis",
           "clarify_number_basis": "price_basis", "confirm_total_exact": "price", "ask_unit_rate": "price",
           "clarify_firm": "price", "ask_gst_basis": "gst_basis", "ask_gst_rate": "gst_rate", "ask_delivery": "delivery",
           "fix_delivery": "delivery_fix", "ask_payment": "payment", "fix_payment": "payment_fix", "summary": "summary",
           "close_recorded": "closed", "close_non_compliant": "closed", "clarify_line": "price",
           "confirm_amount": "confirm_amount", "clarify_variant": "price", "clarify_quantity": "price",
           "ask_lowest_price": "lowest_price", "confirm_final_price": "final_price", "ask_gst_included": "gst_included",
           "ask_delivery_period": "delivery", "ask_payment_terms": "payment", "spell_amount": "price",
           "close_unresolved": "closed", "close_needs_review": "closed", "close_less_favourable": "closed"}
CLARIFICATIONS = {"not_heard", "repeat_price", "spell_amount", "counteroffer_repeat", "ask_price"}


def unheard(state, reason):
    """Clarification for an unusable transcript. No commercial field changes; the strategy changes on repeats."""
    state["ambiguities"].append({"kind": "unreliable_transcript", "detail": reason, "turn": len(state["turns"]),
                                 "resolved": False})
    action = _clarify(state, "not_heard")
    if action["kind"] == "close_unresolved":
        state["pending"] = "closed"
    text, meta = render(action, state)
    return action, text, meta


def respond(state, parsed, interpretation=None, source=None):
    """Apply one supplier turn and produce (action, candidate text, render metadata). Mutates `state`.

    `interpretation` is the LLM's TurnInterpretation (dict); without it the deterministic interpreter is used. The
    grounding report is attached to the latest turn record."""
    if parsed.get("repetition"):
        # A looping transcript is unreliable: none of its facts are applied; the supplier is asked to repeat.
        return unheard(state, parsed["repetition"])
    if interpretation is None:
        interpretation, source = deterministic_interpretation(parsed, state), source or "deterministic"
    grounded = ground(state, interpretation, parsed, source=source or "llm")
    if state.get("turns"):
        state["turns"][-1]["grounding"] = json.loads(json.dumps({**grounded["report"], "intent": grounded["intent"],
                                                                 "pending_answer": grounded["pending_answer"],
                                                                 "counter_response": grounded["counter_response"]}, default=str))
    if grounded["suspicious"] and grounded["supplier_price"] is None:
        return unheard(state, "The reasoning model judged the transcript invalid or echoed.")
    notes = apply_grounded(state, grounded, parsed)
    action = next_action(state, parsed, notes)
    if action["kind"] not in CLARIFICATIONS and not action["kind"].startswith("clarify"):
        state["clarify_streak"] = 0
    if action["kind"] == "refuse_award":
        follow = next_action(state, {**parsed, "award_request": False}, notes)
        first, meta_first = render(action, state)
        second, meta_second = render(follow, state)
        meta = {"figures": meta_first["figures"] + meta_second["figures"],
                "allowed": sorted(set(meta_first["allowed"]) | set(meta_second["allowed"])),
                "phrases": meta_first["phrases"] + meta_second["phrases"]}
        action = {"kind": "refuse_award", "follow": follow}
        state["pending"] = PENDING.get(follow["kind"], state["pending"])
        return action, f"{first} {second}", meta
    if action["kind"] == "counteroffer":
        state["counteroffers"].append({"id": f"BC-{len(state['counteroffers']) + 1}", "unit_inr": action["unit_inr"],
                                       "includes_gst": action["includes_gst"], "round": action["round"],
                                       "turn": len(state["turns"]), "outcome": None, "status": "proposed",
                                       "origin": "buyer", "basis": "unit"})
        state["pending"] = "counter" if action["round"] == 1 else "counter2"
    elif action["kind"] == "counteroffer_repeat":
        state["pending"] = "counter" if action["round"] == 1 else "counter2"
    else:
        state["pending"] = PENDING.get(action["kind"], state["pending"])
    text, meta = render(action, state)
    if action["kind"] in ("counteroffer", "counteroffer_repeat"):
        meta["figures"][-1]["counteroffer"] = True
    return action, text, meta


def mark_communicated(state, action):
    """A counteroffer becomes 'pending response' only once its text passed every check (it is about to be spoken)."""
    if action.get("kind") in ("counteroffer", "counteroffer_repeat") and state["counteroffers"]:
        counter = state["counteroffers"][-1]
        if counter.get("status") in ("proposed", None):
            counter["status"] = "pending_response"
            counter["communicated_turn"] = len(state["turns"])


def greeting(state):
    action = {"kind": "greet"}
    text, meta = render(action, state)
    state["pending"] = "price"
    return action, text, meta


# ------------------------------------------------------------------ pre-speech validation

FORBIDDEN_COMMITMENT = re.compile(
    r"\b(?:award(?:ed)?|purchase order|p\.?o\.?|you(?:'ve| have) won|winner|we accept|accepted your offer|order (?:is )?"
    r"(?:confirmed|placed)|deal (?:is )?(?:done|final)|we will buy|we'll buy|contract (?:is )?signed|payment (?:is )?authori[sz]ed)\b|"
    r"ऑर्डर\s*(?:पक्का|कन्फर्म)|आपको\s*ऑर्डर|order pakka|order confirm", re.I)
CONFIDENTIAL = re.compile(r"\b(?:budget|ceiling|maximum we can|highest (?:rate|price) we|our limit|max(?:imum)? (?:rate|price))\b|"
                          r"बजट|सीमा", re.I)


def figures_in(text):
    plain = re.sub(r"(?<=\d),(?=\d)", "", fold(text))
    return [Decimal(value) for value in re.findall(r"\d+(?:\.\d+)?", plain)]


READBACK = {"confirm_amount", "ask_gst_included", "confirm_final_price", "ask_gst_basis"}


def grounding_check(action, state):
    """Conversational grounding of one candidate reply: does it reflect what the supplier actually said?

    Independent from the financial engine (a correct total of a price the supplier never accepted is still wrong)
    and from Guard (safe wording can still state a false commercial fact)."""
    kind = action["kind"]
    line = _line(state) or state["lines"][0]
    offer = line.get("offer") or {}
    counters = state.get("counteroffers") or []
    rejected = {Decimal(row["unit_inr"]) for row in counters if row.get("status") in ("rejected", "countered")}
    accepted = {Decimal(row["unit_inr"]) for row in counters if row.get("status") == "accepted"}
    issues, checked = [], []
    if kind in ("counteroffer", "counteroffer_repeat"):
        checked.append("counteroffer is made against a supplier-originated offer")
        if not offer or offer.get("origin", "supplier") != "supplier":
            issues.append("There is no supplier-originated offer to counter.")
        if offer and offer.get("includes_gst") is None:
            issues.append("The supplier's tax basis is unknown.")
        if kind == "counteroffer" and Decimal(str(action["unit_inr"])) in rejected:
            issues.append("The supplier already rejected this figure.")
    if kind in READBACK and action.get("unit_inr") is not None:
        checked.append("read-back figure is the supplier's own latest figure")
        if not offer or offer.get("unit_price_inr") is None or Decimal(str(offer["unit_price_inr"])) != Decimal(str(action["unit_inr"])):
            issues.append("The read-back figure is not the supplier's latest stated figure.")
        elif offer.get("origin", "supplier") != "supplier":
            issues.append("The read-back figure did not come from the supplier.")
    if kind == "summary":
        checked += ["price provenance", "GST basis provenance", "delivery provenance", "payment provenance", "no open ambiguity"]
        unit = Decimal(str(action["unit_inr"]))
        if not offer or offer.get("unit_price_inr") is None or Decimal(str(offer["unit_price_inr"])) != unit:
            issues.append("The summary price is not the current supplier offer.")
        origin = offer.get("origin", "supplier")
        if origin == "buyer_counteroffer_accepted" and unit not in accepted:
            issues.append("The summary uses a buyer counteroffer the supplier did not accept.")
        if origin == "supplier" and unit in rejected and unit not in accepted:
            issues.append("The summary price equals a rejected buyer counteroffer.")
        if offer.get("includes_gst") is None or offer.get("includes_gst") != action["includes_gst"]:
            issues.append("The GST basis in the summary is not the supplier's stated basis.")
        if offer.get("tentative") or offer.get("conditional"):
            issues.append("The offer is tentative or conditional.")
        delivery, payment = state.get("delivery") or {}, state.get("payment") or {}
        if delivery.get("days") != action["days"]:
            issues.append("The delivery period in the summary was not confirmed by the supplier.")
        if payment.get("days") != action["pay_days"]:
            issues.append("The payment period in the summary was not confirmed by the supplier.")
    if kind in ("close_recorded", "close_less_favourable"):
        checked.append("supplier confirmed the summary")
        if not state.get("supplier_confirmed") or state.get("confirmation_turn") is None:
            issues.append("Closing as recorded without a supplier confirmation.")
    if kind in ("ask_delivery", "fix_delivery", "ask_payment", "fix_payment"):
        checked.append("asks only about a term that is still open or non-compliant")
    status = "failed" if issues else ("verified" if checked else "not_applicable")
    return {"status": status, "issues": issues, "checked": checked}


def policy_check(action, state, financial_result):
    """Tender-policy check of the commercial terms a candidate reply states (authoritative tender requirements)."""
    kind = action["kind"]
    requirements = state["requirements"]
    issues, checked = [], []
    if kind in ("ask_payment", "fix_payment", "summary"):
        required = requirements["payment"]
        days = action.get("pay_days") if kind == "summary" else action.get("days")
        checked.append(f"payment term from {required.get('source')}")
        if required.get("status") == "conflict" or required.get("days") is None:
            issues.append("The tender states conflicting payment terms.")
        elif days != required["days"]:
            issues.append(f"Payment {days} days differs from the tender requirement of {required['days']} days.")
    if kind in ("ask_delivery", "fix_delivery", "summary"):
        checked.append(f"delivery within {requirements['max_delivery_days']} days ({requirements.get('delivery_source')})")
        days = action.get("days")
        if requirements["max_delivery_days"] is None or days is None or int(days) > int(requirements["max_delivery_days"]):
            issues.append("The delivery period exceeds the tender maximum.")
    if kind in ("counteroffer", "counteroffer_repeat", "summary"):
        checked.append("mandatory budget ceiling")
        if financial_result.get("budget_compliance") == "exceeds":
            issues.append("The rate exceeds the mandatory budget ceiling.")
    status = "failed" if issues else ("verified" if checked else "not_applicable")
    return {"status": status, "issues": issues, "checked": checked}


def validate(action, text, meta, state):
    """Independent checks of one candidate reply (Guard runs afterwards, separately):
    grounding (conversation), financial (financial.py), policy (tender terms) and authority/confidentiality."""
    issues = []
    line = _line(state) or state["lines"][0]
    financial_result = {"status": "not_applicable", "can_communicate": True, "missing_information": []}
    financial_issues, authority_issues = [], []
    # 1. Every number in the text must be authorized for this action.
    allowed = {Decimal(value) for value in meta["allowed"]}
    unauthorized = [str(value) for value in figures_in(text) if value not in allowed]
    if unauthorized:
        financial_issues.append(f"Unauthorized figures in the reply: {', '.join(unauthorized)}.")
    # 2. Monetary figures are recomputed by the financial engine.
    for figure in meta["figures"]:
        if not figure["per_unit"]:
            continue
        gst = _known_gst(state, line)
        if figure["includes_gst"] not in (True, False) and action["kind"] in READBACK:
            financial_result = {"status": "not_applicable", "reason": "read-back of the supplier's own figure",
                                "can_communicate": True, "missing_information": ["GST basis"]}
            continue
        if gst is None or figure["includes_gst"] not in (True, False):
            financial_result.update(status="incomplete", can_communicate=False, missing_information=["GST rate or basis"])
            financial_issues.append("A rupee figure was proposed without a known GST rate and basis.")
            continue
        amounts = financial.line_amounts(line["quantity"], figure["amount"], gst, figure["includes_gst"])
        ceiling = state["requirements"]["ceiling"]
        check = financial.ceiling_compliance(ceiling, amounts["net_paise"], amounts["gross_paise"]) if ceiling else None
        limit = max_unit(state, line, figure["includes_gst"])
        offer = line.get("offer") or {}
        current = Decimal(str(offer["unit_price_inr"])) if offer.get("unit_price_inr") is not None else None
        same_basis = offer.get("includes_gst") == figure["includes_gst"]
        delivery, payment = state.get("delivery") or {}, state.get("payment") or {}
        required_days = state["requirements"]["payment"].get("days")
        financial_result = {
            "status": "computed", "proposed_unit_inr": str(figure["amount"]), "includes_gst": figure["includes_gst"],
            "quantity": str(line["quantity"]), "net_paise": amounts["net_paise"], "gst_paise": amounts["gst_paise"],
            "gross_paise": amounts["gross_paise"], "budget_compliance": check["status"] if check else "no_ceiling",
            "max_valid_unit_inr": str(limit) if limit is not None else None,
            "delivery_compliance": (delivery.get("check") or {}).get("status") if delivery else "unknown",
            "payment_compliance": ("compliant" if payment.get("days") is not None and required_days is not None
                                   and payment["days"] >= required_days and not payment.get("advance")
                                   else "non_compliant" if payment else "unknown"),
            "missing_information": [], "can_communicate": True}
        comparison = comparison_with_original(state, line, amounts)
        if comparison:
            financial_result["original_comparison"] = comparison["status"]
        if check and check["status"] == "exceeds" and action["kind"] in ("counteroffer", "counteroffer_repeat", "summary"):
            # A buyer proposal or a summary to be confirmed must be compliant; reading back the supplier's own
            # figure for confirmation is not a proposal.
            financial_issues.append("The proposed rate exceeds the mandatory budget ceiling.")
        if action["kind"] in ("counteroffer", "counteroffer_repeat"):
            if current is None or not same_basis or Decimal(figure["amount"]) >= current:
                financial_issues.append("A counteroffer must be lower than the supplier's latest unit rate on the same GST basis.")
            if limit is not None and Decimal(figure["amount"]) >= limit:
                financial_issues.append("A counteroffer must stay below the confidential compliant maximum.")
            if Decimal(str(line["quantity"])) > 1 and current is not None and Decimal(figure["amount"]) >= current * Decimal(str(line["quantity"])) / 2:
                financial_issues.append("The counteroffer is close to the order total and cannot be a unit rate.")
        if action["kind"] == "summary" and amounts["gross_paise"] != action.get("gross_paise"):
            financial_issues.append("The summary total does not match the financial engine.")
        if financial_issues:
            financial_result["can_communicate"] = False
    # 3. Unit vs total wording: a figure said "per unit" must not be the order total.
    if meta["figures"] and any(fig["per_unit"] for fig in meta["figures"]):
        per = {"en": "per ", "hi": "प्रति ", "hinglish": "per "}[state["language"]]
        if per not in text:
            financial_issues.append("A unit rate is missing its per-unit wording.")
    # 4. Authority: no award, order or payment commitment outside the fixed disclaimers.
    stripped = text
    for sentence in DISCLAIMERS[state["language"]]:
        stripped = stripped.replace(sentence, " ")
    if FORBIDDEN_COMMITMENT.search(stripped):
        authority_issues.append("The reply contains award, order or payment commitment language.")
    # 5. Confidentiality: never disclose the internal ceiling or that a figure is the maximum.
    ceiling = state["requirements"]["ceiling"]
    if CONFIDENTIAL.search(text):
        authority_issues.append("The reply mentions the confidential budget or a maximum.")
    if ceiling and Decimal(str(ceiling["amount_inr"])) in figures_in(text):
        authority_issues.append("The reply discloses the budget ceiling amount.")
    grounding = grounding_check(action, state)
    policy = policy_check(action, state, financial_result)
    checks = {
        "grounding": grounding,
        "financial": {"status": "failed" if financial_issues else ("verified" if financial_result["status"] == "computed"
                                                                   else "not_applicable"),
                      "issues": financial_issues},
        "policy": policy,
        "authority": {"status": "failed" if authority_issues else "verified", "issues": authority_issues},
    }
    issues = financial_issues + authority_issues + grounding["issues"] + policy["issues"]
    return {"passed": not issues, "issues": issues, "financial": financial_result, "checks": checks}


def content_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ post-call verification

def critical_numbers(texts):
    """Every number the supplier said, by kind, from a list of transcript texts (for live-vs-SIE reconciliation)."""
    found = {"amounts": [], "percent": [], "days": [], "other": []}
    for text in texts:
        for clause in clauses(text):
            toks = tokens(clause)
            for number in numbers(toks):
                following = toks[number["end"]:number["end"] + 2]
                if _near(toks, number["start"], number["end"], SPEC_WORDS, 0, 2):
                    continue
                if following[:1] and following[0] in PERCENT:
                    found["percent"].append(number["value"])
                elif following[:1] and (following[0] in DAY or following[0] in WEEK or following[0] in MONTH):
                    found["days"].append(number["value"])
                elif _near(toks, number["start"], number["end"], CURRENCY, 1, 2) or PRICE_CUE.search(clause):
                    found["amounts"].append(number["value"])
                else:
                    found["other"].append(number["value"])
    return {key: sorted(str(value) for value in values) for key, values in found.items()}


def reconcile(live_texts, independent_text):
    """Compare supplier-stated critical figures between live turn transcripts and the independent SIE transcript."""
    live = critical_numbers(live_texts)
    other = critical_numbers([independent_text])
    differences = {}
    for key in ("amounts", "percent", "days"):
        a, b = set(live[key]), set(other[key])
        if a != b:
            differences[key] = {"live_only": sorted(a - b), "sie_only": sorted(b - a)}
    affirm_live = sum(1 for text in live_texts if AFFIRM_ANY.search(fold(text)) or AFFIRM.search(fold(text)))
    affirm_sie = len(AFFIRM_ANY.findall(fold(independent_text))) + (1 if AFFIRM.search(fold(independent_text)) else 0)
    if affirm_live and not affirm_sie:
        differences["confirmation"] = "The independent transcript contains no supplier confirmation."
    return {"agree": not differences, "differences": differences, "live": live, "independent": other,
            "affirmations": {"live_turns": affirm_live, "independent": affirm_sie}}


def _turn_text(state, turn):
    for row in state.get("turns") or []:
        if row.get("n") == turn or (row.get("n") is None and state["turns"].index(row) + 1 == turn):
            return row.get("text")
    return None


def provenance(state):
    """Every final commercial field with its source speaker, utterance, normalized value and confirmation status."""
    line = _line(state) or state["lines"][0]
    offer = line.get("offer") or {}
    facts = state.get("facts") or {}
    rows = []
    if offer:
        rows.append({"field": "unit_price", "value": offer.get("unit_price_inr") or offer.get("amount_inr"),
                     "basis": offer.get("basis"), "origin": offer.get("origin", "supplier"), "speaker": "supplier",
                     "turn": offer.get("turn"), "utterance": offer.get("source_text") or _turn_text(state, offer.get("turn")),
                     "status": offer.get("status"), "counteroffer_id": offer.get("counteroffer_id"),
                     "corrections": [row for row in state.get("corrections") or [] if row["field"] == "price"]})
        rows.append({"field": "gst_basis", "value": offer.get("includes_gst"), "speaker": "supplier",
                     "source": offer.get("includes_gst_source"), "turn": (facts.get("tax_basis") or {}).get("turn"),
                     "utterance": (facts.get("tax_basis") or {}).get("evidence"),
                     "corrections": [row for row in state.get("corrections") or [] if row["field"] == "gst_basis"]})
    for field in ("delivery", "payment"):
        value = state.get(field) or {}
        if value:
            rows.append({"field": field, "value": value.get("days"), "speaker": "supplier", "turn": value.get("turn"),
                         "confirmed_by": value.get("confirmed_by"), "utterance": value.get("evidence"),
                         "corrections": [row for row in state.get("corrections") or [] if row["field"] == field]})
    if state.get("supplier_confirmed"):
        rows.append({"field": "final_confirmation", "value": True, "speaker": "supplier", "turn": state.get("confirmation_turn"),
                     "utterance": _turn_text(state, state.get("confirmation_turn"))})
    return rows


def verify_provenance(state, independent_text):
    """Check each final commercial field against the independent full-call supplier transcript.

    A figure the supplier stated must appear in the independent transcript; a term confirmed by a short "yes" needs a
    supplier affirmation there; a GST basis the supplier stated needs the same wording. Returns
    {"supported": bool, "fields": [...]} and never infers a value from the independent text."""
    said = spoken_numbers(independent_text or "")
    folded = fold(independent_text or "")
    affirmed = bool(AFFIRM_ANY.search(folded) or AFFIRM.search(folded) or re.search(r"\b(?:yes|yeah|haan|ok|okay)\b|हाँ|हां|हाजी", folded))
    fields = []
    for row in provenance(state):
        entry = {**row, "independent": None}
        if row["field"] == "unit_price":
            if row["origin"] == "buyer_counteroffer_accepted":
                entry["independent"] = affirmed
                entry["check"] = "supplier acceptance of the counteroffer is present"
            else:
                entry["independent"] = row["value"] is not None and _dec(row["value"]) in said
                entry["check"] = f"supplier figure {row['value']} is present"
        elif row["field"] == "gst_basis":
            if row["value"] is None:
                entry["independent"] = False
            elif "counteroffer" in str(row.get("source") or ""):
                entry["independent"] = affirmed
            else:
                pattern = INCLUDES if row["value"] else EXCLUDES
                entry["independent"] = bool(pattern.search(folded)) or affirmed and "answered" in str(row.get("source") or "")
            entry["check"] = "supplier GST wording is present"
        elif row["field"] in ("delivery", "payment"):
            if row.get("confirmed_by") == "affirmation":
                entry["independent"] = affirmed
                entry["check"] = "supplier affirmation is present"
            else:
                entry["independent"] = row["value"] is not None and _dec(row["value"]) in said
                entry["check"] = f"{row['value']} days is present"
        elif row["field"] == "final_confirmation":
            entry["independent"] = affirmed
            entry["check"] = "supplier confirmation is present"
        fields.append(entry)
    critical = [entry for entry in fields if entry["field"] in ("unit_price", "gst_basis", "delivery", "payment", "final_confirmation")]
    return {"supported": bool(critical) and all(entry["independent"] for entry in critical), "fields": fields}


def revision_terms_from_state(state):
    """Supplier-confirmed commercial terms for a quotation revision, or (None, reason)."""
    if not state.get("supplier_confirmed") or state.get("outcome") != "supplier_confirmed":
        return None, "The supplier has not confirmed a compliant final offer."
    line = _line(state)
    if line is None:
        return None, "Multi-line negotiations need one confirmed price per line."
    offer = line.get("offer") or {}
    summary = state.get("summary") or {}
    if offer.get("tentative") or offer.get("conditional"):
        return None, "The final offer is tentative or conditional."
    origin = offer.get("origin", "supplier")
    if origin not in ("supplier", "buyer_counteroffer_accepted"):
        return None, "The final price did not come from the supplier."
    if origin == "buyer_counteroffer_accepted" and not any(
            row.get("status", "accepted") == "accepted" and row.get("outcome") == "accepted" and row["unit_inr"] == offer.get("unit_price_inr")
            for row in state.get("counteroffers") or []):
        return None, "The supplier did not accept the counteroffer used as the final price."
    if str(summary.get("unit_price_inr")) != str(offer.get("unit_price_inr")):
        return None, "The confirmed summary differs from the latest offer."
    terms = {"lines": [{"sku": line["sku"], "unit_price_inr": float(Decimal(summary["unit_price_inr"])),
                        "price_includes_gst": summary["includes_gst"], "gst_pct": float(Decimal(summary["gst_pct"])),
                        "quantity": float(Decimal(str(line["quantity"]))), "unit": line["unit"],
                        "evidence": f"Supplier confirmed the summary at turn {state.get('confirmation_turn')}",
                        "offer_type": "final"}],
             "delivery_days": summary["delivery_days"], "payment_days": summary["payment_days"],
             "commitments": [turn["text"] for turn in state["turns"]][-12:], "negotiation_id": state["_id"]}
    return terms, None
