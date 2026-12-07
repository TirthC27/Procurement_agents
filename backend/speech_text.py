"""Pronunciation normalization of an approved buyer reply before text-to-speech.

The validated reply keeps digits (that is what the financial and grounding checks verify and what Procure OS shows).
The spoken form writes amounts, percentages and abbreviations as words so the voice reads them correctly:

    "127 rupees per metre, including GST" -> "one hundred and twenty-seven rupees per metre, including G S T"
    "18% GST"                             -> "eighteen percent G S T"
    "4 sq mm FRLS"                        -> "four square millimetre F R L S"

`numbers_preserved` re-reads the spoken form with the negotiation's own number parser and requires exactly the same
multiset of numbers as the validated text, so normalization can never change a commercial amount. The spoken form is
what SIE Qwen3Guard checks and what is hashed and sent to ElevenLabs.
"""
import re
from collections import Counter
from decimal import Decimal

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def _below_thousand(value):
    words = []
    hundreds, rest = divmod(value, 100)
    if hundreds:
        words.append(f"{ONES[hundreds]} hundred")
    if rest:
        if hundreds:
            words.append("and")
        if rest < 20:
            words.append(ONES[rest])
        else:
            tens, ones = divmod(rest, 10)
            words.append(TENS[tens] + (f"-{ONES[ones]}" if ones else ""))
    return " ".join(words)


def number_words(value):
    """Indian English number words: 12744 -> 'twelve thousand seven hundred and forty-four'; 150000 -> 'one lakh
    fifty thousand'. Decimals are read digit by digit after 'point'."""
    number = Decimal(str(value))
    whole = int(number)
    fraction = str(number).split(".")[1].rstrip("0") if "." in str(number) else ""
    if whole == 0:
        words = "zero"
    else:
        parts = []
        crore, whole_rest = divmod(whole, 10_000_000)
        lakh, whole_rest = divmod(whole_rest, 100_000)
        thousand, rest = divmod(whole_rest, 1000)
        if crore:
            parts.append(f"{number_words(crore)} crore")
        if lakh:
            parts.append(f"{_below_thousand(lakh)} lakh")
        if thousand:
            parts.append(f"{_below_thousand(thousand)} thousand")
        if rest:
            if parts and rest < 100:
                parts.append("and")
            parts.append(_below_thousand(rest))
        words = " ".join(parts)
    if fraction:
        words += " point " + " ".join(ONES[int(digit)] for digit in fraction)
    return words


ABBREVIATIONS = [
    (re.compile(r"\bGST\b"), "G S T"),
    (re.compile(r"\bFRLS\b"), "F R L S"),
    (re.compile(r"\bsq\.?\s*mm\b", re.I), "square millimetre"),
    (re.compile(r"\bmm\b"), "millimetre"),
    (re.compile(r"\bPO\b"), "P O"),
]
CODE = re.compile(r"\b[A-Z]{2,5}-\d{1,3}-[A-Z]{2,6}\b")
NUMBER = re.compile(r"(?<![\w.])(₹\s?)?(\d{1,3}(?:,\d{2,3})+|\d+)(?:\.(\d+))?(\s?%)?")


def for_speech(text, language="en", aliases=None):
    """Spoken form of an approved reply. English and Hinglish are written out in words; Hindi (Devanagari) keeps its
    digits, which ElevenLabs' text normalization reads in Hindi."""
    spoken = text
    for code, alias in (aliases or {}).items():
        spoken = spoken.replace(code, alias)
    spoken = CODE.sub("the item", spoken)
    if language == "hi":
        return re.sub(r"\bGST\b", "जीएसटी", spoken)

    def replace(match):
        rupee, whole, fraction, percent = match.groups()
        value = Decimal(whole.replace(",", "") + (f".{fraction}" if fraction else ""))
        words = number_words(value)
        if percent:
            words += " percent"
        if rupee:
            words += " rupees" if language == "en" else " rupaye"
        return words

    spoken = NUMBER.sub(replace, spoken)
    spoken = re.sub(r"\bpercent\s+percent\b", "percent", spoken)
    for pattern, replacement in ABBREVIATIONS:
        spoken = pattern.sub(replacement, spoken)
    return re.sub(r"\s{2,}", " ", spoken).strip()


def numbers_preserved(validated, spoken):
    """True when the spoken form contains exactly the numbers of the validated text (re-read by the parser)."""
    import voice_negotiation as vn

    def digits(text):
        plain = re.sub(r"(?<=\d),(?=\d)", "", text)
        return Counter(Decimal(value).normalize() for value in re.findall(r"\d+(?:\.\d+)?", plain))

    expected = digits(validated)
    if not expected:
        return not digits(spoken) and not _word_numbers(spoken, vn)
    found = digits(spoken) + _word_numbers(spoken, vn)
    return found == expected


def _word_numbers(text, vn):
    values = Counter()
    for clause in vn.clauses(text):
        for number in vn.numbers(vn.tokens(clause)):
            values[Decimal(str(number["value"])).normalize()] += 1
    return values
