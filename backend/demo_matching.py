"""Catalogue retrieval, technical compatibility and conservative SIE selection."""

import re
import os
import unicodedata
from dataclasses import dataclass
from difflib import get_close_matches
from functools import lru_cache

from demo_data import PRODUCT_BY_ID
from demo_models import ModelFailure


@dataclass(frozen=True)
class SearchProfile:
    canonical: bool = False
    hybrid: bool = False
    spelling: bool = False
    expansion: bool = False
    labelled_catalogue: bool = False
    technical_instruction: bool = False
    depth: int = 8


RELEASE_PROFILE = SearchProfile(canonical=True, depth=4)


# Normalized engineering terms are shared across the catalogue. Qualification keeps
# the original material/size evidence separate from optional search-only spelling.
TERMS = (
    (r"chlorinated\s+polyvinyl\s+chloride|सीपीवीसी|c\s+p\s+v\s+c", "cpvc"),
    (r"polyvinyl\s+chloride|पीवीसी|p\s+v\s+c", "pvc"),
    (r"flame\s+retardant(?:\s+and)?\s+low\s+smoke|low[- ]smoke|f\s+r\s+l\s+s|एफआरएलएस|frlss", "frls"),
    (r"pp[- ]r|p\s+p\s+r|पीपीआर", "ppr"),
    (r"कॉपर|तांबे(?:\s+की)?|koppar|cu", "copper"),
    (r"तार|taar|copper building wire", "wire"),
    (r"कॉपर क्रिम्प लग|क्रिम्प लग", "copper crimp lug"),
    (r"ट्रे", "tray"),
    (r"पीने का पानी|पानी|potable", "water"),
    (r"पाइप", "pipe"),
    (r"हल्की सुरक्षा टोपी|light[- ]duty|low[- ]ceiling", "light duty"),
    (r"हेलमेट", "helmet"),
    (r"एलईडी", "led"),
    (r"बैटन", "batten"),
    (r"कैट\s*6|cat[- ]6|cat\s+six", "cat6"),
    (r"miniature circuit breaker|एमसीबी", "mcb"),
    (r"मोटर सुरक्षा ब्रेकर", "motor protection breaker"),
    (r"डिस्ट्रिब्यूशन बोर्ड", "distribution board"),
    (r"एफई\s*500\s*डी|fe\s*500\s*d", "fe500d"),
    (r"सरिया|sariya", "rebar"),
    (r"जीआई|galvanised", "gi"),
    (r"कंड्यूट", "conduit"),
    (r"एल्बो", "elbow"),
    (r"वर्ग\s+मिमी|square\s+mm|sq\s*mm|mm²", "sq mm"),
    (r"मिमी|एमएम", "mm"),
    (r"double\s+pole|two\s+pole|डबल\s+पोल", "dp"),
    (r"एम्पियर|amps|ampere", "amp"),
    (r"chaar|char|four|चार", "4"),
    (r"chhe|che|six|छह", "6"),
    (r"pachis|pachchis|twenty[- ]five|पच्चीस", "25"),
    (r"bees|twenty|बीस", "20"),
    (r"battis|बत्तीस", "32"),
    (r"cate?gory\s+6|cat\s+6", "cat6"),
    (r"भारतीय\s+मानक|indian\s+standard|आईएस", "is"),
    (r"वाट|watts", "w"),
    (r"वे", "way"),
)

# Each family needs evidence that identifies the product kind. The more specific
# variant checks below still apply when the kind is identifiable.
FAMILY_TERMS = {
    "copper-wire": ("wire", "cable", "frls"), "ppr-pipe": ("ppr",),
    "helmet": ("helmet", "hard hat", "bump", "baseball", "safety cap", "light duty"),
    "batten": ("led", "batten", "tube light"), "NET-CAT6": ("cat6",),
    "MCB-32-C": ("mcb", "breaker"), "rebar": ("rebar", "reinforcement", "tmt", "fe500d"),
    "GI": ("conduit", "gi"), "CPVC": ("cpvc",), "MPCB": ("mpcb", "motor protection"),
    "DB": ("distribution board", "db"), "LUG": ("lug",), "TRAY": ("tray",),
    "GLOVE": ("glove", "gloves"), "FAN": ("fan",),
}

DIMENSION_UNIT = {
    "copper-wire": ("sq mm", "mm"), "ppr-pipe": ("mm",), "batten": ("w", "watt"),
    "MCB-32-C": ("amp", "a"), "rebar": ("mm",), "GI": ("mm",), "CPVC": ("mm",),
    "MPCB": ("amp", "a"), "DB": ("way", "ways"), "LUG": ("sq mm", "mm"), "TRAY": ("mm",), "FAN": ("cm", "mm"),
}

VOCABULARY = ("baseball", "batten", "conduit", "distribution", "crimp", "compliant",
              "galvanized", "insulating", "industrial", "ethernet", "breaker", "perforated")
DOMAIN_INSTRUCTION = ("Rank the same procurable product first. Material, protection rating, size and certifications "
                      "must agree. An adjacent size or different grade is a different product.")


def canonicalize(text, *, spelling=False, expansion=False):
    source = unicodedata.normalize("NFKC", text or "").casefold()
    source = "".join(str(unicodedata.decimal(char, char)) for char in source)
    source = re.sub(r"(?<=\d)(?=(?:sqmm|sq|mm|cm|w|amp|a|way)\b)", " ", source)
    for pattern, replacement in TERMS:
        source = re.sub(rf"(?<![\w\u0900-\u0963])(?:{pattern})(?![\w\u0900-\u0963])", replacement, source)
    source = re.sub(r"(?<=\d)(?=(?:sq|mm|cm|w|amp|a|way)\b)", " ", source)
    source = re.sub(r"\bis\s*(?=\d)", "is ", source)
    source = re.sub(r"[^\w.\s\u0900-\u097f-]", " ", source).replace("-", " ")
    tokens = source.split()
    if spelling:
        words = []
        for token in tokens:
            matches = get_close_matches(token, VOCABULARY, n=2, cutoff=0.79) if token.isascii() and token.isalpha() and len(token) >= 5 else []
            words.append(matches[0] if len(matches) == 1 else token)
        tokens = words
    normalized = " ".join(tokens)
    if expansion:
        phrases = {"frls": "flame retardant low smoke", "pvc": "polyvinyl chloride",
                   "ppr": "polypropylene random copolymer", "gi": "galvanized steel",
                   "dp": "double pole", "cat6": "category 6 ethernet"}
        normalized += "".join(f" {expansion}" for term, expansion in phrases.items() if has(normalized, term))
    return normalized


def has(text, term):
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text) is not None


def positive(text):
    # Do not turn an explicitly excluded material into positive compatibility evidence.
    return re.sub(r"\b(?:not|no|except|without)\s+(?:(?:standard|regular|ordinary|a|the)\s+){0,2}(pvc|frls|shielded|unshielded)\b", "", text)


def dimension_values(text, units):
    values = set()
    for unit in units:
        for number in re.findall(rf"(?<![\w.])(\d+(?:\.\d+)?)\s*{re.escape(unit)}\b", text):
            value = float(number)
            values.add(value / 10 if unit == "mm" and "cm" in units else value)
    return values


def compatibility(text, item):
    family = item["family"]
    if text in {canonicalize(item["sku"]), *(canonicalize(alias) for alias in item["aliases"])}:
        return None
    if "catalogue_spec" in item:
        spec = item["catalogue_spec"]
        if (not has(text, canonicalize(spec["kind"]))
                or not has(text, canonicalize(spec["finish"]))
                or dimension_values(text, ("mm",)) != {float(spec["size_mm"])}):
            return "The quote does not establish the catalogue kind, size and finish."
    kind = FAMILY_TERMS.get(family)
    structural_board = family == "DB" and has(text, "board") and bool(dimension_values(text, ("way", "ways")))
    if kind and not structural_board and not any(has(text, word) for word in kind):
        return "Product kind is not supported by the quoted text."
    evidence = positive(text)
    if family == "copper-wire":
        insulation = {material for material in ("pvc", "frls") if has(evidence, material)}
        expected = "pvc" if item["sku"].endswith("PVC") else "frls"
        if insulation != {expected}:
            return "Insulation is missing, conflicting, or different from the catalogue."
    if family == "helmet":
        standard = re.findall(r"\bis\s*(\d+)\b", evidence)
        if item["sku"] == "PPE-IS2925" and (set(standard) != {"2925"} and not (not standard and has(evidence, "2925"))):
            return "The quoted helmet does not establish IS 2925."
        if item["sku"] == "PPE-BUMP" and (standard or not any(has(evidence, term) for term in ("bump", "baseball", "light duty"))):
            return "The quote does not establish a light-duty bump cap."
        return None
    if family == "NET-CAT6" and (has(evidence, "cat6a") or has(evidence, "shielded") or has(evidence, "aluminium")):
        return "The quote specifies a different cable construction."
    if family == "MCB-32-C" and not (has(evidence, "c curve") and has(evidence, "dp")):
        return "C-curve and double-pole specifications are required."
    if family == "rebar" and not has(evidence, "fe500d"):
        return "The quote does not establish Fe500D grade."
    if family == "LUG" and (has(evidence, "aluminium") or has(evidence, "aluminum")):
        return "Aluminium is not compatible with the copper lug."
    if family == "TRAY" and (has(evidence, "solid bottom") or has(evidence, "ladder")):
        return "The offered tray is not the perforated construction."
    if family == "GLOVE":
        expected = item["qualifier"].split()
        offered = re.findall(r"\bclass\s*(00|[0-4])\b", evidence)
        if set(offered) != {expected[0]} or has(evidence, "long") != ("long" in expected):
            return "Glove class or cuff length is missing or incompatible."
    elif family in DIMENSION_UNIT and item["qualifier"]:
        offered = dimension_values(evidence, DIMENSION_UNIT[family])
        if not offered:
            offered = {float(number) for number in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", evidence)}
        if offered != {float(item["qualifier"].split()[0])}:
            return "The quoted size/rating is missing, conflicting, or incompatible."
    return None


def catalogue_document(item, labelled=False):
    if labelled:
        material = "pvc polyvinyl chloride" if item["sku"].endswith("-PVC") else "frls flame retardant low smoke" if item["sku"].endswith("-FRLS") else ""
        variant = f"Variant specification: {item['qualifier']}." if item["qualifier"] else ""
        return f"Product: {item['name']}. SKU: {item['sku']}. {variant} {material}. Unit: {item['unit']}. Hindi: {item['hindi']}. Other names: {'; '.join(item['aliases'])}"
    return " | ".join([item["sku"], item["name"], item["hindi"], *item["aliases"]]) + f" | unit {item['unit']}"


@lru_cache(maxsize=8192)
def document_tokens(document):
    return frozenset(canonicalize(document).split())


def make_plan(query, vector, vectors, profile, products=PRODUCT_BY_ID):
    if len(vector) != len(next(iter(vectors.values()))):
        raise ModelFailure("Query and catalogue embedding dimensions differ.")
    similarities = {sku: sum(a * b for a, b in zip(vector, values)) for sku, values in vectors.items()}
    semantic = sorted(similarities, key=similarities.get, reverse=True)
    shortlist = semantic[:profile.depth]
    if profile.hybrid:
        query_terms = set(canonicalize(query, spelling=profile.spelling).split()) - {
            "a", "for", "the", "of", "and", "need", "for", "size", "unit", "with", "me", "ka",
        }
        lexical = []
        for sku in vectors:
            terms = query_terms & document_tokens(catalogue_document(products[sku]))
            score = sum(2 if word.isnumeric() or word in {"pvc", "frls", "cpvc", "ppr", "cat6"} else 1 for word in terms)
            if score:
                lexical.append((score, similarities[sku], sku))
        lexical.sort(reverse=True)
        semantic_count = max(2, profile.depth - 2)
        shortlist = list(dict.fromkeys([*semantic[:semantic_count], *[sku for _, _, sku in lexical[:2]], *semantic]))[:profile.depth]
    return {"query": query, "model_query": canonicalize(query, spelling=profile.spelling, expansion=profile.expansion)
            if (profile.canonical or profile.spelling or profile.expansion) else query,
            "technical_query": canonicalize(query), "similarities": similarities, "semantic": semantic,
            "shortlist": shortlist, "items": [{"id": sku, "text": catalogue_document(products[sku], profile.labelled_catalogue)}
                                              for sku in shortlist]}


def optimized_result(plan, ranked, products=PRODUCT_BY_ID, *, minimum=0.55, margin=0.04):
    candidates = []
    for entry in ranked:
        sku = entry["item_id"]
        item = products[sku]
        conflict = compatibility(plan["technical_query"], item)
        candidates.append({"sku": sku, "name": item["name"], "hindi": item["hindi"],
                           "embedding_cosine": round(plan["similarities"][sku], 6),
                           "embedding_rank": plan["semantic"].index(sku) + 1, "rerank_score": entry["score"],
                           "compatible": conflict is None, "reason": conflict or "Lower supporting score"})
    eligible = [item for item in candidates if item["compatible"]]
    best = eligible[0] if eligible else None
    gap = best["rerank_score"] - eligible[1]["rerank_score"] if len(eligible) > 1 else None
    selected = None
    if best is None:
        reason = candidates[0]["reason"]
    elif best["rerank_score"] < minimum or best["embedding_cosine"] < 0.35:
        reason = "Compatible candidate did not meet the relevance thresholds."
    elif gap is not None and gap < margin:
        reason = "Multiple compatible candidates are too close to select safely."
    else:
        selected = best["sku"]
        reason = "Highest supported rerank score with compatible technical specifications."
        best["reason"] = reason
    return {"query": plan["query"], "normalized_query": plan["model_query"], "selected": selected, "reason": reason,
            "candidates": candidates, "retrieved": plan["shortlist"], "semantic_top": plan["semantic"][:20],
            "margin": round(gap, 6) if gap is not None else None,
            "thresholds": {"rerank_floor": minimum, "margin": margin, "cosine_floor": 0.35}}


def resolve_with_sie(query, models, catalogue_vectors, stage):
    normalized = canonicalize(query)
    vector = models.embed([{"id": "query", "text": normalized}], f"{stage} · query embedding", True)["query"]
    plan = make_plan(query, vector, catalogue_vectors, RELEASE_PROFILE)
    ranked = models.rerank(plan["model_query"], plan["items"], f"{stage} · reranking")
    result = optimized_result(
        plan, ranked, minimum=float(os.getenv("DEMO_MIN_RERANK", "0.55")),
        margin=float(os.getenv("DEMO_RERANK_MARGIN", "0.04")),
    )
    models.trace({"stage": f"{stage} · catalogue compatibility", "provider": "Deterministic", "model": None,
                  "status": "completed", "output": {
                      "original_query": query, "normalized_query": result["normalized_query"],
                      "retrieved": result["retrieved"], "selected": result["selected"],
                      "reason": result["reason"], "score_margin": result["margin"], "thresholds": result["thresholds"],
                  }})
    return result
