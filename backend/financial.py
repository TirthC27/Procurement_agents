"""Authoritative, deterministic procurement arithmetic for BidTrust.

Every procurement money value is an integer number of paise (1 rupee = 100 paise). Intermediate arithmetic uses
`decimal.Decimal`, never binary floating point. Rounding to paise happens once per stored amount (line totals),
with ROUND_HALF_UP. Percentages and scores are rounded only for presentation; ranking uses the unrounded value.

This module is the single source for: quotation line amounts, GST splits, budget limits, negotiation savings,
policy scores, section scores and the ranking order. The frontend formats these values and never recomputes them.
No language model output is used as a financial calculation; model values are inputs that must first be grounded.
"""
import math
import re
import unicodedata
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation

PAISE_PER_RUPEE = 100
HUNDRED = Decimal(100)
# Payment terms longer than this earn no further policy credit (part of policy IN-DEMO-2026-01's score definition).
PAYMENT_SCORE_CAP_DAYS = 45


# ------------------------------------------------------------------ numbers

def to_decimal(value):
    """Exact Decimal for an int, float, Decimal or numeric string. Rejects bool, None, NaN and infinity."""
    if isinstance(value, bool) or value is None:
        raise ValueError("A numeric value is required.")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("The value must be finite.")
    try:
        # str() keeps the float as printed (0.1 -> "0.1"), not its binary expansion.
        result = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"{value!r} is not a number.") from None
    if not result.is_finite():
        raise ValueError("The value must be finite.")
    return result


def round_paise(value):
    """Round a Decimal amount in paise to whole paise, half away from zero."""
    return int(to_decimal(value).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def rupees_to_paise(rupees):
    return round_paise(to_decimal(rupees) * PAISE_PER_RUPEE)


def paise_to_rupees(paise):
    """Exact rupee Decimal for display or JSON. Never use it for further arithmetic on stored values."""
    return Decimal(int(paise)) / PAISE_PER_RUPEE


def round_half_up(value, places):
    quantum = Decimal(1).scaleb(-places)
    return to_decimal(value).quantize(quantum, rounding=ROUND_HALF_UP)


def percentage(numerator, denominator, places=1):
    """numerator / denominator × 100, rounded half up; None when the denominator is zero or missing."""
    if numerator is None or denominator is None:
        return None
    denominator = to_decimal(denominator)
    if denominator == 0:
        return None
    return float(round_half_up(to_decimal(numerator) * HUNDRED / denominator, places))


# ------------------------------------------------------------------ INR parsing

_SCALE_WORDS = {
    "thousand": 1_000, "hazaar": 1_000, "hazar": 1_000, "हजार": 1_000, "हज़ार": 1_000, "k": 1_000,
    "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000, "लाख": 100_000,
    "crore": 10_000_000, "crores": 10_000_000, "cr": 10_000_000, "करोड़": 10_000_000, "करोड": 10_000_000,
}
_INR_TEXT = re.compile(
    r"^(?:₹|rs\.?|inr|rupees?)?\s*(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?P<scale>[^\d\s/.,]+)?\s*(?:/-)?\s*(?:rupees?|रुपये|रुपए)?$",
    re.I)


def parse_inr(text):
    """Rupee Decimal for "₹1,50,000", "Rs. 12,744.00", "1.5 lakh", "20 thousand", "2 crore"; None when unclear.

    Commas are thousands separators in both Indian (1,50,000) and international (150,000) grouping, so they are
    removed. Per-unit qualifiers ("per metre") are not part of an amount and make the text unparseable here.
    """
    if not isinstance(text, str):
        return None
    cleaned = " ".join(unicodedata.normalize("NFKC", text).replace("\u20b9", "₹").split())
    match = _INR_TEXT.match(cleaned)
    if not match:
        return None
    number = match.group("number")
    groups = number.split(".")[0].split(",")
    # A malformed grouping such as "1,5000" is not silently accepted.
    if len(groups) > 1 and (not all(len(part) in (2, 3) for part in groups[1:]) or len(groups[-1]) != 3):
        return None
    value = to_decimal(number.replace(",", ""))
    scale = match.group("scale")
    if scale:
        factor = _SCALE_WORDS.get(scale.casefold())
        if factor is None:
            return None
        value *= factor
    return value


# ------------------------------------------------------------------ quotation lines

def line_amounts(quantity, unit_price_inr, gst_pct, price_includes_gst, factor=Decimal(1)):
    """Net, GST and gross paise of one quotation line.

    `quantity` and `unit_price_inr` are in the quoted unit; `factor` converts one quoted unit to catalogue units.
    GST-exclusive price: net = quantity × unit price; gross = net × (1 + rate).
    GST-inclusive price: gross = quantity × unit price; net = gross ÷ (1 + rate).
    Each total is rounded once to paise and GST = gross − net, so net + GST = gross exactly.
    """
    quantity, unit_price, rate = to_decimal(quantity), to_decimal(unit_price_inr), to_decimal(gst_pct)
    factor = to_decimal(factor)
    if quantity <= 0:
        raise ValueError("Quantity must be positive.")
    if unit_price < 0:
        raise ValueError("Unit price cannot be negative.")
    if not 0 <= rate <= 100:
        raise ValueError("GST rate must be between 0 and 100 percent.")
    if factor <= 0:
        raise ValueError("The unit conversion factor must be positive.")
    if price_includes_gst not in (True, False):
        raise ValueError("The GST basis of the price must be known.")
    tax = 1 + rate / HUNDRED
    stated = quantity * unit_price * PAISE_PER_RUPEE
    gross = round_paise(stated if price_includes_gst else stated * tax)
    net = round_paise(stated / tax if price_includes_gst else stated)
    net_unit = (unit_price * PAISE_PER_RUPEE / (tax if price_includes_gst else 1)) / factor
    return {"quantity": quantity * factor, "net_unit_paise": round_paise(net_unit), "net_paise": net,
            "gst_paise": gross - net, "gross_paise": gross}


def inclusive_split(gross_paise, gst_pct):
    """(net, GST) paise of a GST-inclusive gross amount."""
    tax = 1 + to_decimal(gst_pct) / HUNDRED
    net = round_paise(Decimal(int(gross_paise)) / tax)
    return net, int(gross_paise) - net


def quote_totals(lines):
    """Sum of line amounts in paise. Returns None totals when there are no lines."""
    if not lines:
        return {"net_paise": None, "gst_paise": None, "gross_paise": None}
    return {key: sum(int(line[key]) for line in lines) for key in ("net_paise", "gst_paise", "gross_paise")}


def printed_total_check(computed_gross_paise, printed_total_inr, tolerance_paise):
    """Compare the supplier's printed total with the computed gross. Both values are preserved in the result."""
    if computed_gross_paise is None or printed_total_inr is None:
        return None
    printed = rupees_to_paise(printed_total_inr)
    difference = printed - int(computed_gross_paise)
    return {"computed_paise": int(computed_gross_paise), "printed_paise": printed, "difference_paise": difference,
            "within_tolerance": abs(difference) <= tolerance_paise}


# ------------------------------------------------------------------ budget

def budget_limits(budget_inr, quantity, gst_pct, budget_includes_gst=True):
    """Largest unit prices that keep the computed total within a budget ceiling.

    Returns exact limits and the conservative two-decimal limits (rounded down). The two-decimal net limit is
    verified with the same line arithmetic used for quotations so rounding can never admit an over-budget total.
    """
    budget, quantity, rate = to_decimal(budget_inr), to_decimal(quantity), to_decimal(gst_pct)
    if budget < 0 or quantity <= 0:
        raise ValueError("The budget must be non-negative and the quantity positive.")
    tax = 1 + rate / HUNDRED
    budget_paise = rupees_to_paise(budget)
    gross_budget = budget if budget_includes_gst else budget * tax
    net_budget = budget / tax if budget_includes_gst else budget
    exact_gross_unit = gross_budget / quantity
    exact_net_unit = net_budget / quantity
    cent = Decimal("0.01")
    net_unit_2dp = exact_net_unit.quantize(cent, rounding=ROUND_FLOOR)
    gross_unit_2dp = exact_gross_unit.quantize(cent, rounding=ROUND_FLOOR)

    def within(price, inclusive):
        amounts = line_amounts(quantity, price, rate, inclusive)
        return amounts["gross_paise" if budget_includes_gst else "net_paise"] <= budget_paise

    # Rounding each line total to paise can push a floor-rounded price one paisa over; step down until it fits.
    while net_unit_2dp > 0 and not within(net_unit_2dp, False):
        net_unit_2dp -= cent
    while gross_unit_2dp > 0 and not within(gross_unit_2dp, True):
        gross_unit_2dp -= cent
    return {"budget_inr": budget, "budget_includes_gst": budget_includes_gst, "quantity": quantity, "gst_pct": rate,
            "max_gross_unit_inr": exact_gross_unit, "max_net_unit_inr": exact_net_unit,
            "max_gross_unit_inr_2dp": gross_unit_2dp, "max_net_unit_inr_2dp": net_unit_2dp}


def budget_check(estimate_inr, net_paise, gross_paise):
    """Compare a quotation with the tender's estimated value without assuming the estimate's tax basis.

    The Tender Manager records an estimated value, not a mandatory ceiling, and does not record whether it includes
    GST. The result therefore states the comparison on both bases and never labels the estimate a budget limit.
    """
    if estimate_inr is None or isinstance(estimate_inr, bool) or net_paise is None or gross_paise is None:
        return None
    try:
        estimate = to_decimal(estimate_inr)
    except ValueError:
        return None
    if estimate <= 0:
        return None  # an unset or zero estimate is not a usable comparison basis
    estimate_paise = rupees_to_paise(estimate)
    if gross_paise <= estimate_paise:
        status = "within"
    elif net_paise <= estimate_paise:
        status = "depends_on_tax_basis"
    else:
        status = "exceeds"
    return {"estimate_paise": estimate_paise, "net_paise": int(net_paise), "gross_paise": int(gross_paise),
            "status": status, "estimate_is_ceiling": False, "estimate_tax_basis": "not recorded",
            "gross_difference_paise": int(gross_paise) - estimate_paise,
            "net_difference_paise": int(net_paise) - estimate_paise}


def ceiling_compliance(ceiling, net_paise, gross_paise):
    """Check a quotation against a confirmed mandatory ceiling {"amount_inr", "includes_gst"}.

    A GST-inclusive ceiling is compared with the gross amount and a GST-exclusive one with the net amount, so the
    bases always match. Returns None when no confirmed ceiling applies.
    """
    if not ceiling or ceiling.get("amount_inr") is None or ceiling.get("includes_gst") not in (True, False):
        return None
    if net_paise is None or gross_paise is None:
        return {"status": "unknown", "reason": "The quotation total is not known.", "ceiling_paise": rupees_to_paise(ceiling["amount_inr"]),
                "includes_gst": ceiling["includes_gst"], "compared_paise": None, "excess_paise": None}
    limit = rupees_to_paise(ceiling["amount_inr"])
    compared = int(gross_paise) if ceiling["includes_gst"] else int(net_paise)
    excess = compared - limit
    return {"status": "exceeds" if excess > 0 else "within", "ceiling_paise": limit, "includes_gst": ceiling["includes_gst"],
            "compared_basis": "gross including GST" if ceiling["includes_gst"] else "net excluding GST",
            "compared_paise": compared, "excess_paise": max(excess, 0), "headroom_paise": max(-excess, 0)}


CEILING_CUE = re.compile(
    r"(?i)\b(?:budget\s+ceiling|ceiling\s+(?:price|value|amount)|price\s+ceiling|maximum\s+(?:budget|price|bid\s+value|"
    r"permissible\s+(?:amount|value)|amount|value)|upper\s+(?:price\s+)?limit|ceiling\s+for\s+the\s+(?:lot|tender|contract|order)|"
    r"(?:shall|must|should)\s+not\s+exceed|not\s+to\s+exceed)\b")
CEILING_AMOUNT = re.compile(r"(?i)(?:\binr\b|\brs\.?|₹)\s*(\d[\d,]*(?:\.\d+)?\s*(?:lakh|lakhs|crore|crores)?)")
INCLUSIVE = re.compile(r"(?i)\b(?:inclusive\s+of|including|incl\.?)\s+(?:all\s+)?(?:taxes|gst)\b")
EXCLUSIVE = re.compile(r"(?i)\b(?:exclusive\s+of|excluding|excl\.?|plus|\+)\s+(?:all\s+)?(?:taxes|gst)\b")


def ceiling_mentions(pages):
    """Explicit mandatory budget ceilings stated in tender pages: [{amount_inr, includes_gst, page, quote, document_id}].

    Deterministic: a ceiling cue ("budget ceiling", "maximum price", "shall not exceed") followed within the same
    sentence by a rupee amount. "Estimated cost" alone is never a ceiling. The GST basis is taken from the same
    sentence and is None when not stated.
    """
    found = []
    for page in pages:
        text = " ".join(str(page.get("content") or "").split())
        for sentence in re.split(r"(?<=[.;])\s+", text):
            cue = CEILING_CUE.search(sentence)
            if not cue:
                continue
            # "shall not exceed" only counts for the price of the bid, never for penalties or deductions.
            if re.search(r"(?i)not\s+(?:to\s+)?exceed", cue.group()) and (
                    not re.search(r"(?i)\b(?:budget|bid|quot(?:e|ed|ation)|price|tender\s+value|contract\s+value|order\s+value)\b", sentence)
                    or re.search(r"(?i)\b(?:penalt|damages|deduct|compensation|fine|interest|advance)\w*", sentence)):
                continue
            amount = CEILING_AMOUNT.search(sentence, cue.end())
            if not amount or amount.start() - cue.end() > 90:
                continue
            value = parse_inr("₹" + amount.group(1))
            if value is None or value <= 0:
                continue
            inclusive, exclusive = bool(INCLUSIVE.search(sentence)), bool(EXCLUSIVE.search(sentence))
            found.append({"amount_inr": float(value), "includes_gst": None if inclusive == exclusive else inclusive,
                          "page": page.get("page"), "document_id": page.get("document_id"), "quote": sentence[:300]})
    return found


def resolve_ceiling(entered, mentions):
    """Combine the buyer-entered ceiling with ceilings stated in the tender document.

    entered: None or {"amount_inr", "includes_gst", "resolution_note"?}. Returns {"status", "ceiling", "reason",
    "entered", "extracted"} with status
      none        no mandatory ceiling entered or stated: the estimated value is not a ceiling
      confirmed   an entered ceiling agrees with the document (or the document states none)
      unresolved  the document states a ceiling the buyer has not confirmed
      conflict    entered and stated ceilings differ, or the document states different ceilings
    Only `confirmed` is enforced; `unresolved` and `conflict` block eligibility until resolved.
    """
    amounts = sorted({mention["amount_inr"] for mention in mentions})
    bases = {mention["includes_gst"] for mention in mentions if mention["includes_gst"] is not None}
    extracted = None
    if mentions:
        extracted = {"amount_inr": amounts[0] if len(amounts) == 1 else None, "amounts": amounts,
                     "includes_gst": next(iter(bases)) if len(bases) == 1 else None, "bases_conflict": len(bases) > 1,
                     "evidence": mentions[:6]}
    state = {"entered": entered, "extracted": extracted, "ceiling": None, "status": "none", "reason": None}
    override = bool(entered and str(entered.get("resolution_note") or "").strip())
    if entered:
        ceiling = {"amount_inr": entered["amount_inr"], "includes_gst": entered["includes_gst"]}
        if not extracted:
            return {**state, "status": "confirmed", "ceiling": ceiling, "reason": "Entered by the buyer."}
        matches = (len(amounts) == 1 and to_decimal(amounts[0]) == to_decimal(entered["amount_inr"])
                   and not extracted["bases_conflict"]
                   and extracted["includes_gst"] in (None, entered["includes_gst"]))
        if matches or override:
            return {**state, "status": "confirmed", "ceiling": ceiling,
                    "reason": "Matches the tender document." if matches else "Buyer resolution recorded: " + entered["resolution_note"]}
        return {**state, "status": "conflict",
                "reason": "The entered ceiling differs from the ceiling stated in the tender document. Correct it or record "
                          "a resolution note."}
    if not extracted:
        return state
    if len(amounts) > 1 or extracted["bases_conflict"]:
        return {**state, "status": "conflict", "reason": "The tender document states different ceilings or tax bases."}
    return {**state, "status": "unresolved",
            "reason": "The tender document states a mandatory ceiling. Confirm it and its GST basis before evaluation."}


# ------------------------------------------------------------------ charges

CHARGE_KINDS = ("freight", "other", "discount_percent", "discount_amount")


def apply_charges(lines, charges, freight_included=None):
    """Quotation totals after explicitly stated freight, other charges and discounts.

    `lines` are normalized lines with net_paise, gst_paise and gst_pct. `charges` are grounded charge dicts:
      kind            freight | other | discount_percent | discount_amount
      amount_inr      stated amount (charges, fixed discounts); None if not stated
      percent         stated percentage (percentage discounts)
      before_gst      True: applied to the taxable value before GST; False: applied after GST; None: not stated
      gst_pct         GST rate on a charge (0 when explicitly exempt); None when not stated
      includes_gst    whether a charge amount already includes GST; None when not stated
    Returns (totals, issues). Every issue is a clarification: no tax treatment is assumed. Explicit zero amounts
    are valid and differ from missing ones.
    """
    issues = []
    base_net = sum(int(line["net_paise"]) for line in lines)
    base_gst = sum(int(line["gst_paise"]) for line in lines)
    net, gst, gross_adjustment = Decimal(base_net), Decimal(base_gst), Decimal(0)
    applied = []
    rates = {to_decimal(line["gst_pct"]) for line in lines if line.get("gst_pct") is not None}
    for index, charge in enumerate(charges or [], 1):
        kind = charge.get("kind")
        if kind not in CHARGE_KINDS:
            issues.append({"charge": index, "reason": "The charge type is not recognised."})
            continue
        if kind == "freight" and freight_included is True:
            issues.append({"charge": index, "reason": "The quotation says freight is included but also lists a freight charge."})
            continue
        if kind == "discount_percent":
            percent = charge.get("percent")
            if percent is None or not 0 <= to_decimal(percent) <= 100:
                issues.append({"charge": index, "reason": "Confirm the discount percentage."})
                continue
            if charge.get("before_gst") is not True:
                issues.append({"charge": index, "reason": "Confirm whether the percentage discount applies before GST."})
                continue
            # A percentage trade discount reduces every line's taxable value; GST falls by the same proportion.
            factor = to_decimal(percent) / HUNDRED
            line_net = sum((to_decimal(line["net_paise"]) * factor for line in lines), Decimal(0))
            line_gst = sum((to_decimal(line["net_paise"]) * factor * to_decimal(line["gst_pct"]) / HUNDRED for line in lines), Decimal(0))
            net, gst = net - line_net, gst - line_gst
            applied.append({**charge, "net_effect_paise": -round_paise(line_net), "gst_effect_paise": -round_paise(line_gst)})
            continue
        amount = charge.get("amount_inr")
        if amount is None or to_decimal(amount) < 0:
            issues.append({"charge": index, "reason": "Confirm the charge or discount amount."})
            continue
        paise = to_decimal(amount) * PAISE_PER_RUPEE
        if paise == 0:
            # An explicitly stated zero (e.g. "Freight: ₹0") is valid and changes nothing; no tax basis is needed.
            applied.append({**charge, "net_effect_paise": 0, "gst_effect_paise": 0})
            continue
        if kind == "discount_amount":
            if charge.get("before_gst") is None:
                issues.append({"charge": index, "reason": "Confirm whether the fixed discount applies before or after GST."})
                continue
            if charge["before_gst"]:
                if len(rates) != 1:
                    issues.append({"charge": index, "reason": "A fixed pre-GST discount across lines with different GST rates "
                                                             "needs an allocation; confirm it per line."})
                    continue
                rate = next(iter(rates))
                net, gst = net - paise, gst - paise * rate / HUNDRED
                applied.append({**charge, "net_effect_paise": -round_paise(paise), "gst_effect_paise": -round_paise(paise * rate / HUNDRED)})
            else:
                gross_adjustment -= paise
                applied.append({**charge, "net_effect_paise": 0, "gst_effect_paise": 0, "gross_effect_paise": -round_paise(paise)})
            continue
        # Freight or another charge: its GST treatment must be stated.
        if charge.get("gst_pct") is None:
            issues.append({"charge": index, "reason": "Confirm the GST rate that applies to this charge (0 if exempt)."})
            continue
        rate = to_decimal(charge["gst_pct"])
        if rate == 0:
            charge_net, charge_gst = paise, Decimal(0)
        elif charge.get("includes_gst") is None:
            issues.append({"charge": index, "reason": "Confirm whether the charge amount includes GST."})
            continue
        elif charge["includes_gst"]:
            charge_net = paise / (1 + rate / HUNDRED)
            charge_gst = paise - charge_net
        else:
            charge_net, charge_gst = paise, paise * rate / HUNDRED
        net, gst = net + charge_net, gst + charge_gst
        applied.append({**charge, "net_effect_paise": round_paise(charge_net), "gst_effect_paise": round_paise(charge_gst)})
    if freight_included is False and not any(charge.get("kind") == "freight" for charge in charges or []):
        issues.append({"charge": None, "reason": "Freight is stated as extra but its amount is not stated."})
    net_paise, gst_paise = round_paise(net), round_paise(gst)
    gross_paise = net_paise + gst_paise + round_paise(gross_adjustment)
    if net_paise < 0 or gross_paise < 0:
        issues.append({"charge": None, "reason": "Discounts exceed the quotation value."})
    return {"lines_net_paise": base_net, "lines_gst_paise": base_gst, "lines_gross_paise": base_net + base_gst,
            "net_paise": net_paise, "gst_paise": gst_paise, "gross_paise": gross_paise,
            "after_gst_adjustment_paise": round_paise(gross_adjustment), "charges": applied}, issues


# ------------------------------------------------------------------ negotiation

def negotiation_savings(opening, revised):
    """Savings between two comparable offers.

    `opening` and `revised` are dicts with net_paise, gross_paise and quantity (catalogue units). Optional keys:
    `confirmed` (False for a tentative or conditional revised offer). Savings are positive for a reduction and
    negative for an increase; `direction` states which. The percentage uses the opening net amount as denominator.
    """
    result = {"status": "not_comparable", "reason": None, "direction": None,
              "opening_net_paise": (opening or {}).get("net_paise"), "opening_gross_paise": (opening or {}).get("gross_paise"),
              "revised_net_paise": (revised or {}).get("net_paise"), "revised_gross_paise": (revised or {}).get("gross_paise"),
              "savings_net_paise": None, "savings_gross_paise": None, "reduction_pct": None}
    if not opening or opening.get("net_paise") is None or opening.get("gross_paise") is None:
        result["reason"] = "The opening price is not known on a confirmed tax basis."
    elif not revised or revised.get("net_paise") is None or revised.get("gross_paise") is None:
        result["reason"] = "The revised price is not known on a confirmed tax basis."
    elif revised.get("confirmed") is False:
        result["reason"] = "The revised offer is tentative or conditional."
    elif opening.get("quantity") is None or revised.get("quantity") is None:
        result["reason"] = "The quantity is not confirmed for both offers."
    elif to_decimal(opening["quantity"]) != to_decimal(revised["quantity"]):
        result["reason"] = "The opening and revised offers are for different quantities."
    elif int(opening["net_paise"]) <= 0:
        result["reason"] = "The opening amount is zero, so a reduction cannot be measured."
    else:
        saved_net = int(opening["net_paise"]) - int(revised["net_paise"])
        saved_gross = int(opening["gross_paise"]) - int(revised["gross_paise"])
        result.update(status="computed", savings_net_paise=saved_net, savings_gross_paise=saved_gross,
                      reduction_pct=percentage(saved_net, opening["net_paise"]),
                      direction="reduction" if saved_net > 0 else "increase" if saved_net < 0 else "unchanged")
    return result


def price_basis(text):
    """'unit', 'total' or 'unknown' for the wording around a spoken or written amount.

    Explicit per-unit wording ("per metre", "प्रति मीटर", "/m", "each") or an explicit total ("total", "कुल",
    "overall", "lump sum") decides. "rate"/"दर" alone means a unit rate and "for 100 metres" alone a total. Conflicting
    or absent wording is 'unknown', and an unknown basis must not be used in a calculation.
    """
    if not isinstance(text, str) or not text.strip():
        return "unknown"
    value = unicodedata.normalize("NFKC", text).casefold()
    strong_unit = re.search(
        r"\bper\s*(?:unit|metre|meter|mtr|m|piece|pc|pcs|kg|kilo(?:gram)?|no\.?|nos|length|item)\b|"
        r"/\s*(?:-\s*)?(?:m|mtr|metre|meter|pc|pcs|piece|kg|unit|no)\b|\b(?:each|apiece|a (?:metre|meter|piece|kg))\b|"
        r"\bhar\s+(?:meter|metre|piece|kg)\b|प्रति|प्रती|हर\s+मीटर|फी\s+मीटर", value)
    strong_total = re.search(
        r"\btotal\b|\boverall\b|\bin all\b|\baltogether\b|\blump\s*-?\s*sum\b|\bgrand\b|\bwhole (?:order|lot|quantity)\b|"
        r"\bentire (?:order|lot|quantity)\b|\bkul\b|\bsab mila(?:ke|kar)\b|\bpoor[ae]\b|कुल|टोटल|सब मिलाकर|पूरे|पूरा", value)
    weak_unit = re.search(r"\b(?:unit (?:price|rate)|rate|bhav)\b|दर|रेट|भाव", value)
    weak_total = re.search(r"\bfor (?:all )?(?:the )?\d[\d,]*\s*(?:metres?|meters?|mtrs?|m|pieces?|pcs|kgs?|units?|nos)\b|"
                           r"\d[\d,]*\s*(?:मीटर|नग)\s*(?:के|का)\s*(?:लिए|दाम)", value)
    if strong_unit and strong_total:
        return "unknown"
    if strong_unit:
        return "unit"
    if strong_total:
        return "total"
    if weak_unit and weak_total:
        return "unknown"
    if weak_unit:
        return "unit"
    if weak_total:
        return "total"
    return "unknown"


MINIMUM_DAYS = {"day": 1, "week": 7, "month": 28, "year": 365}


def delivery_check(count, unit, max_days):
    """Compare an offered period with a maximum in calendar days without inventing a date.

    Weeks convert exactly (7 days). A month is at least 28 days and a year at least 365, so a period whose
    minimum already exceeds the limit is a certain violation; one that could fit is 'unconfirmed'.
    """
    if count is None or unit not in MINIMUM_DAYS or max_days is None:
        return {"status": "unknown", "minimum_days": None, "max_days": max_days}
    count = to_decimal(count)
    if count <= 0:
        return {"status": "unknown", "minimum_days": None, "max_days": max_days}
    minimum = count * MINIMUM_DAYS[unit]
    exact = unit in ("day", "week")
    status = "exceeds" if minimum > max_days else ("within" if exact else "unconfirmed")
    return {"status": status, "minimum_days": int(minimum) if minimum == minimum.to_integral_value() else float(minimum),
            "exact": exact, "max_days": max_days}


def _fmt(value):
    return f"{to_decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def negotiation_position(state, supplier_amount_inr=None, amount_basis=None, includes_gst=None, quantity=None,
                         proposed_unit_inr=None, gst_pct=None, delivery_count=None, delivery_unit=None):
    result = _position(state if state.get("gst_pct") is not None or gst_pct is None else {**state, "gst_pct": gst_pct},
                       supplier_amount_inr, amount_basis, includes_gst, quantity, proposed_unit_inr)
    if delivery_count is not None:
        check = delivery_check(delivery_count, delivery_unit, state.get("max_delivery_days"))
        result["delivery_check"] = check
        if check["status"] == "exceeds":
            result["say"] = (result["say"] or "") + (f" Delivery must be within {state['max_delivery_days']} calendar days; "
                                                     f"the offered period is longer.")
        elif check["status"] == "unconfirmed":
            result["say"] = (result["say"] or "") + (f" Please confirm delivery in calendar days; the limit is "
                                                     f"{state['max_delivery_days']} days.")
    return result


def _position(state, supplier_amount_inr=None, amount_basis=None, includes_gst=None, quantity=None,
              proposed_unit_inr=None):
    """Authoritative negotiation figures for a live call, computed only from the structured state.

    `state` (built when the call starts): quantity, unit, gst_pct, ceiling {amount_inr, includes_gst} or None,
    max_delivery_days. The supplier's latest offer is described by amount, basis ('unit'|'total'), GST basis and
    quantity. Returns a dict with `status`:
      clarify   - a required fact is missing; `say` is the clarification question to ask
      within    - the offer satisfies the ceiling (or there is none); no counteroffer figure is authorised
      exceeds   - the offer is above the ceiling; `counteroffer_unit_inr` is the largest compliant unit price on the
                  supplier's own tax basis, rounded down to the paisa and verified with the line arithmetic
    and, when `proposed_unit_inr` is given, `proposal` = {valid, reasons}.
    """
    unit, gst = state.get("unit") or "unit", state.get("gst_pct")
    required_quantity = state.get("quantity")
    questions = []
    if supplier_amount_inr is None:
        questions.append(f"your current price for {required_quantity:g} {unit}" if required_quantity else "your current price")
    if amount_basis not in ("unit", "total"):
        questions.append(f"whether the price is per {unit} or the total")
    if includes_gst not in (True, False):
        questions.append("whether it includes GST")
    if quantity is None:
        quantity = required_quantity
    if quantity is None:
        questions.append("the quantity")
    if gst is None:
        questions.append("the GST rate")
    result = {"status": "clarify", "quantity": quantity, "unit": unit, "gst_pct": gst, "ceiling": state.get("ceiling"),
              "supplier_unit_net_inr": None, "supplier_unit_gross_inr": None, "supplier_net_paise": None,
              "supplier_gross_paise": None, "ceiling_check": None, "counteroffer_unit_inr": None,
              "counteroffer_includes_gst": includes_gst, "proposal": None, "say": None}
    if questions:
        result["say"] = "Before we discuss price, please confirm " + ", ".join(questions) + "."
        return result
    if required_quantity is not None and to_decimal(quantity) != to_decimal(required_quantity):
        result["say"] = (f"The tender requires {required_quantity:g} {unit}. Please quote for {required_quantity:g} {unit} "
                         f"and confirm whether the price is per {unit} or the total.")
        result["quantity_mismatch"] = True
        return result
    amount = to_decimal(supplier_amount_inr)
    unit_price = amount if amount_basis == "unit" else unit_price_from_total(amount, quantity)
    if unit_price is None or unit_price <= 0:
        result["say"] = f"Please state your price per {unit} so it can be checked exactly."
        return result
    amounts = line_amounts(quantity, unit_price, gst, includes_gst)
    tax = 1 + to_decimal(gst) / HUNDRED
    result.update(supplier_net_paise=amounts["net_paise"], supplier_gross_paise=amounts["gross_paise"],
                  supplier_unit_net_inr=float(unit_price / tax if includes_gst else unit_price),
                  supplier_unit_gross_inr=float(unit_price if includes_gst else unit_price * tax))
    ceiling = state.get("ceiling")
    check = ceiling_compliance(ceiling, amounts["net_paise"], amounts["gross_paise"])
    result["ceiling_check"] = check
    limit = None
    if check:
        limits = budget_limits(ceiling["amount_inr"], quantity, gst, ceiling["includes_gst"])
        limit = limits["max_gross_unit_inr_2dp"] if includes_gst else limits["max_net_unit_inr_2dp"]
        result["max_unit_inr"] = float(limit)
    if check and check["status"] == "exceeds":
        result.update(status="exceeds", counteroffer_unit_inr=float(limit))
        basis = "including GST" if includes_gst else "excluding GST"
        result["say"] = (f"Your price of ₹{_fmt(unit_price)} per {unit} {basis} is above the tender's mandatory budget. "
                         f"The highest rate we can accept is ₹{_fmt(limit)} per {unit} {basis} for {quantity:g} {unit}. "
                         f"Can you supply at or below that rate?")
    else:
        result["status"] = "within"
        result["say"] = (f"Thank you. Please confirm ₹{_fmt(unit_price)} per {unit} "
                         f"{'including' if includes_gst else 'excluding'} GST for {quantity:g} {unit} is your best rate.")
    if proposed_unit_inr is not None:
        proposal = to_decimal(proposed_unit_inr)
        reasons = []
        if proposal <= 0:
            reasons.append("A proposed rate must be positive.")
        if proposal >= unit_price:
            reasons.append("A proposed rate must be lower than the supplier's latest rate on the same tax basis.")
        if limit is not None and proposal > limit:
            reasons.append("The proposed rate is above the maximum rate permitted by the mandatory budget.")
        if to_decimal(quantity) > 1 and proposal >= unit_price * to_decimal(quantity) / 2:
            reasons.append("The proposed figure is close to the order total and cannot be a unit rate.")
        if limit is None and result["status"] == "within":
            reasons.append("No budget ceiling applies, so no numeric counteroffer is authorised; ask for the best rate.")
        result["proposal"] = {"unit_inr": float(proposal), "valid": not reasons, "reasons": reasons}
    return result


CURRENCY_CUE = re.compile(r"(?i)₹|\brs\.?|\binr\b|\brupees?\b|\brupay\w*|रुपये|रुपए|\bper\s+(?:unit|metre|meter|piece|kg|m)\b|प्रति")


def check_buyer_utterance(text, authorised):
    """Validate figures the AI buyer spoke. Every number in a clause that names money or a per-unit price must be one of
    the authorised figures (values returned by the backend's validated checks, the tender quantity, GST rate and
    delivery limit). Returns {"valid", "unauthorised"}."""
    allowed = {to_decimal(value).normalize() for value in authorised if value is not None}
    bad = []
    for clause in re.split(r"[.;!?।]|,\s(?=\D)", text or ""):
        if not CURRENCY_CUE.search(clause):
            continue
        for token in re.findall(r"\d[\d,]*(?:\.\d+)?", clause):
            value = to_decimal(token.replace(",", "")).normalize()
            if value not in allowed:
                bad.append(float(value))
    return {"valid": not bad, "unauthorised": bad}


def unit_price_from_total(total_inr, quantity):
    """Per-unit rupee price for a confirmed total, only when it is exact to the paisa; otherwise None."""
    total, quantity = to_decimal(total_inr), to_decimal(quantity)
    if quantity <= 0:
        return None
    unit = total / quantity
    if (unit * PAISE_PER_RUPEE) != (unit * PAISE_PER_RUPEE).to_integral_value():
        return None
    return unit


def counteroffer_warnings(offers, quantity=None):
    """Check buyer proposals against the supplier's offers. Buyer prices never become commitments; these warnings
    show when an AI buyer proposed a price that is not a reduction or confused a total with a unit rate."""
    warnings = []
    supplier_units = []
    for offer in offers:
        amount, basis = offer.get("unit_price_inr"), offer.get("price_basis")
        if amount is None:
            continue
        unit = None
        if basis == "unit":
            unit = to_decimal(amount)
        elif basis == "total" and quantity:
            unit = unit_price_from_total(amount, quantity)
        if offer.get("speaker") == "supplier":
            if unit is not None:
                supplier_units.append(unit)
            continue
        if basis == "unknown":
            warnings.append({"code": "buyer_amount_basis", "amount_inr": float(to_decimal(amount)), "evidence": offer.get("evidence"),
                             "message": "The buyer stated an amount without saying whether it is per unit or a total."})
            continue
        if unit is None or not supplier_units:
            continue
        reference = supplier_units[-1]
        if unit >= reference:
            warnings.append({"code": "buyer_proposal_not_lower", "amount_inr": float(unit), "supplier_unit_inr": float(reference),
                             "evidence": offer.get("evidence"),
                             "message": "The buyer's proposed unit price is not lower than the supplier's latest unit price."})
        if quantity and to_decimal(quantity) > 1 and unit >= reference * to_decimal(quantity) / 2:
            warnings.append({"code": "buyer_total_as_unit", "amount_inr": float(unit), "supplier_unit_inr": float(reference),
                             "evidence": offer.get("evidence"),
                             "message": "The buyer's proposed unit price is close to the order total; a total may have been "
                                        "treated as a unit price."})
    return warnings


# ------------------------------------------------------------------ scoring

def policy_components(weights, *, lowest_gross_paise, gross_paise, on_time_pct, delivery_days, payment_days,
                      max_delivery_days):
    """Exact policy score components (Decimal) for one eligible quotation.

    price    = w_price × lowest eligible gross ÷ this gross          (lower price scores higher; max w_price)
    on_time  = w_on_time × on-time % ÷ 100                           (better history scores higher)
    delivery = w_delivery × (1 − delivery days ÷ (max days + 1))     (faster scores higher; 0 days = full weight)
    payment  = w_payment × min(payment days, 45) ÷ 45                (longer buyer credit scores higher)
    Missing delivery, payment or history is not given a default: the caller must not score such a quotation.
    """
    for name, value in (("gross", gross_paise), ("lowest gross", lowest_gross_paise), ("on-time history", on_time_pct),
                        ("delivery days", delivery_days), ("payment days", payment_days)):
        if value is None or isinstance(value, bool):
            raise ValueError(f"The {name} is required for a policy score.")
    gross, lowest = to_decimal(gross_paise), to_decimal(lowest_gross_paise)
    if gross <= 0 or lowest <= 0 or lowest > gross:
        raise ValueError("Policy scores need positive totals with the lowest eligible total as reference.")
    delivery, payment, on_time = to_decimal(delivery_days), to_decimal(payment_days), to_decimal(on_time_pct)
    if delivery < 0 or delivery > max_delivery_days or payment < 0 or not 0 <= on_time <= 100:
        raise ValueError("Delivery, payment or on-time history is outside the scored range.")
    return {
        "price": to_decimal(weights["price"]) * lowest / gross,
        "on_time": to_decimal(weights["on_time"]) * on_time / HUNDRED,
        "delivery": to_decimal(weights["delivery"]) * (1 - delivery / (to_decimal(max_delivery_days) + 1)),
        "payment": to_decimal(weights["payment"]) * min(payment, Decimal(PAYMENT_SCORE_CAP_DAYS)) / PAYMENT_SCORE_CAP_DAYS,
    }


def policy_score(components):
    """(exact total, total rounded to 2 dp, components rounded to 2 dp). Rounding happens after summing."""
    exact = sum(components.values(), Decimal(0))
    return exact, float(round_half_up(exact, 2)), {key: float(round_half_up(value, 2)) for key, value in components.items()}


def score_population(entries, weights, max_delivery_days):
    """Score and rank one comparison population.

    `entries` are dicts with key, gross_paise, on_time_pct, delivery_days, payment_days and supplier_id; every entry
    must already be an eligible, active quotation. The lowest gross among exactly these entries is the price
    reference, so held, superseded or failed quotations can never change another supplier's score. Ties on the exact
    score are broken by lower gross, then supplier ID, then key, so the order is deterministic.
    """
    if not entries:
        return {}
    lowest = min(int(entry["gross_paise"]) for entry in entries)
    scored = {}
    for entry in entries:
        components = policy_components(weights, lowest_gross_paise=lowest, gross_paise=entry["gross_paise"],
                                       on_time_pct=entry["on_time_pct"], delivery_days=entry["delivery_days"],
                                       payment_days=entry["payment_days"], max_delivery_days=max_delivery_days)
        exact, rounded, shown = policy_score(components)
        scored[entry["key"]] = {"exact": exact, "policy_score": rounded, "components": shown,
                                "gross_paise": int(entry["gross_paise"]), "supplier_id": entry.get("supplier_id") or ""}
    ordered = sorted(scored, key=lambda key: (-scored[key]["exact"], scored[key]["gross_paise"],
                                              scored[key]["supplier_id"], str(key)))
    for position, key in enumerate(ordered, 1):
        scored[key]["rank"] = position
    return scored


def budget_gate(state, net_paise, gross_paise):
    """Eligibility block from a tender budget state (see resolve_ceiling), or None.

    hold    the quotation exceeds a confirmed mandatory ceiling (never award-eligible)
    clarify the tender's ceiling is unresolved or conflicting, so no quotation can be eligible yet
    """
    if not state or state.get("status") in (None, "none"):
        return None
    if state["status"] in ("unresolved", "conflict"):
        return {"code": "budget_ceiling_unresolved", "level": "clarify",
                "message": "The tender's mandatory budget ceiling must be confirmed by the buyer before evaluation.",
                "evidence": {"status": state["status"], "reason": state.get("reason"), "extracted": state.get("extracted"),
                             "entered": state.get("entered")}}
    check = ceiling_compliance(state.get("ceiling"), net_paise, gross_paise)
    if check and check["status"] == "exceeds":
        return {"code": "budget_ceiling", "level": "hold", "message": "The quotation exceeds the mandatory budget ceiling.",
                "evidence": check}
    return None


def section_score(results):
    """Percentage of known checks that passed, rounded half up to a whole number; None when nothing is known."""
    known = [value for value in results if value is not None]
    if not known:
        return None
    return int(round_half_up(Decimal(sum(1 for value in known if value)) * HUNDRED / len(known), 0))


def mean_score(scores, places=1):
    if not scores or any(value is None for value in scores):
        return None
    return float(round_half_up(sum((to_decimal(value) for value in scores), Decimal(0)) / len(scores), places))
