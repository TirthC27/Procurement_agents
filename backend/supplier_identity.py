"""Supplier identity resolution against the synthetic supplier register, for every quotation format.

Names are compared after deterministic canonicalisation (case, whitespace, punctuation, legal suffixes and common
abbreviations). The remaining difference is measured with difflib's SequenceMatcher ratio on the canonical names:
a 0–1 character-sequence similarity. It is NOT a probability that the match is correct; thresholds are policy.

Outcomes
  exact       canonical names are identical                                  -> accepted
  variant     ratio >= ACCEPT and the runner-up is at least MARGIN lower      -> accepted, recorded for review
  code        the printed register code agrees and ratio >= CODE_SUPPORT      -> accepted on the register code
  unresolved  some similarity but not enough, or two close candidates         -> clarification
  none        nothing similar                                                -> clarification
A printed register code or GSTIN state that belongs to a different register entry is a conflict and is held by the
existing supplier_code / supplier_identity rules; a different registered supplier is never accepted automatically.
"""
import re
import unicodedata
from difflib import SequenceMatcher

from demo_data import SUPPLIERS

ACCEPT = 0.90
MARGIN = 0.08
CODE_SUPPORT = 0.70
CONSIDER = 0.70
SCALE = "SequenceMatcher ratio on canonical names, 0–1 (1 = identical). Not a probability of correctness."

SUFFIXES = {"pvt", "private", "ltd", "limited", "llp", "co", "company", "corp", "corporation", "inc", "the", "m", "s",
            "ms", "and", "pvtltd"}
ABBREVIATIONS = {"ind": "industrial", "inds": "industrial", "indl": "industrial", "industries": "industrial",
                 "supp": "supply", "suppl": "supply", "supplies": "supply", "supplier": "supply", "suppliers": "supply",
                 "elec": "electrical", "elect": "electrical", "electricals": "electrical", "engg": "engineering",
                 "mfg": "manufacturing", "bros": "brothers", "intl": "international", "trdg": "trading",
                 "dist": "distributors", "distributor": "distributors", "matl": "materials", "matls": "materials",
                 "material": "materials", "wks": "works", "work": "works", "&": "and"}


def canonical(name):
    text = unicodedata.normalize("NFKC", name or "").casefold().replace("&", " and ")
    text = re.sub(r"[^\w\s]", " ", text)
    tokens = [ABBREVIATIONS.get(token, token) for token in text.split()]
    return " ".join(token for token in tokens if token not in SUFFIXES)


def similarity(left, right):
    a, b = canonical(left), canonical(right)
    if not a or not b:
        return 0.0
    direct = SequenceMatcher(None, a, b).ratio()
    ordered = SequenceMatcher(None, " ".join(sorted(a.split())), " ".join(sorted(b.split()))).ratio()
    return round(max(direct, ordered), 4)


def resolve(quoted_name, quoted_code=None, gstin=None):
    """Match a quoted supplier name (and optional register code / GSTIN) to one register entry.

    Returns {"supplier", "method", "score", "scale", "candidates", "accepted", "conflict"}.
    """
    by_id = {item["id"]: item for item in SUPPLIERS}
    scored = sorted(((similarity(quoted_name, item["name"]), item) for item in SUPPLIERS), key=lambda pair: -pair[0])
    candidates = [{"supplier_id": item["id"], "name": item["name"], "score": score}
                  for score, item in scored[:3] if score >= 0.5]
    best_score, best = scored[0] if scored else (0.0, None)
    runner = scored[1][0] if len(scored) > 1 else 0.0
    result = {"quoted": quoted_name, "quoted_code": quoted_code, "gstin": gstin, "scale": SCALE,
              "thresholds": {"accept": ACCEPT, "margin": MARGIN, "code_support": CODE_SUPPORT},
              "candidates": candidates, "supplier": None, "method": "none", "score": best_score, "accepted": False,
              "conflict": None}
    coded = by_id.get((quoted_code or "").upper())
    if canonical(quoted_name) and best and canonical(quoted_name) == canonical(best["name"]):
        plain = lambda text: " ".join(re.sub(r"[^\w]+", " ", unicodedata.normalize("NFKC", text or "").casefold()).split())
        result.update(supplier=best, method="exact" if plain(quoted_name) == plain(best["name"]) else "canonical",
                      accepted=True, score=1.0)
    elif best and best_score >= ACCEPT and best_score - runner >= MARGIN:
        result.update(supplier=best, method="variant", accepted=True)
    elif coded and similarity(quoted_name, coded["name"]) >= CODE_SUPPORT and (best is coded or best_score - runner < MARGIN
                                                                                or best_score < ACCEPT):
        result.update(supplier=coded, method="code", accepted=True, score=similarity(quoted_name, coded["name"]))
    elif best and best_score >= CONSIDER:
        result.update(method="unresolved")
    if result["supplier"] and quoted_code and quoted_code.upper() != result["supplier"]["id"]:
        result["conflict"] = {"kind": "register_code", "quoted_code": quoted_code.upper(), "matched_id": result["supplier"]["id"]}
    if result["supplier"] and gstin and result["supplier"].get("gst_band") and gstin[:2] != result["supplier"]["gst_band"]:
        result["conflict"] = {"kind": "gstin_state", "gstin": gstin, "register_state": result["supplier"]["gst_band"]}
    return result
