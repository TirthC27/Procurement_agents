"""Quote normalization, catalogue resolution and the demo's deterministic decision policy."""

import html
import os
import re
import unicodedata
from decimal import Decimal
from io import BytesIO
from statistics import median
from typing import ClassVar, Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

import financial
import supplier_identity
from demo_data import HISTORY, POLICY, PRODUCTS, PRODUCT_BY_ID, SUPPLIERS
from demo_matching import resolve_with_sie
from demo_models import ModelFailure


def quote_limits():
    """Configurable quotation resource limits, shared by uploads, the evaluation engine and the UI."""
    return {
        "max_pages": int(os.getenv("QUOTE_MAX_PAGES", "60")),
        "max_file_bytes": int(float(os.getenv("QUOTE_MAX_FILE_MB", "8")) * 1024 * 1024),
        "max_ocr_pages": int(os.getenv("QUOTE_MAX_OCR_PAGES", "20")),
        "window_chars": int(os.getenv("QUOTE_WINDOW_CHARS", "9000")),
        "max_windows": int(os.getenv("QUOTE_MAX_WINDOWS", "8")),
    }


class QuoteLine(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    product: str | None
    quantity: float | None = Field(gt=0, le=1000000)
    unit: str | None
    unit_price_inr: float | None = Field(ge=0, le=10000000)
    gst_pct: float | None = Field(ge=0, le=40)
    price_includes_gst: bool | None


LINE_FIELDS = ("product", "quantity", "unit", "unit_price_inr", "gst_pct", "price_includes_gst")


class SupplierQuote(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    supplier: str | None
    reference: str | None
    currency: Literal["INR"] | None
    lines: list[QuoteLine] = Field(max_length=8)
    total_inr: float | None = Field(ge=0, le=1000000000)
    delivery_days: int | None = Field(ge=0, le=365)
    payment_days: int | None = Field(ge=0, le=365)
    documents: list[Literal["quotation", "gst_certificate", "company_registration", "product_certificate"]]
    evidence: list[str] = Field(max_length=24)


class QuoteCharge(BaseModel):
    """An explicitly stated freight, other charge or discount. Tax treatment fields stay null unless stated."""
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    kind: Literal["freight", "other", "discount_percent", "discount_amount"]
    description: str | None
    amount_inr: float | None = Field(ge=0, le=1000000000)
    percent: float | None = Field(ge=0, le=100)
    gst_pct: float | None = Field(ge=0, le=40)
    includes_gst: bool | None
    before_gst: bool | None


class CommercialQuote(SupplierQuote):
    """SupplierQuote plus explicitly stated commercial terms. Older records without these fields stay valid."""
    EXTRA_INSTRUCTIONS: ClassVar[str] = ""
    charges: list[QuoteCharge] = Field(max_length=6)
    freight_included: bool | None


CommercialQuote.EXTRA_INSTRUCTIONS = COMMERCIAL_INSTRUCTIONS = (
    " List each explicitly stated freight charge, other charge, percentage discount or fixed discount in charges, "
    "with the amount or percentage exactly as printed. Set gst_pct, includes_gst and before_gst only when the "
    "quotation states them; otherwise null. Set freight_included true only for an explicit 'freight included', false "
    "only for explicit 'freight extra', otherwise null. Do not compute discounted or freight totals."
)


def normalize(text):
    unicode_text = unicodedata.normalize("NFKC", text or "").casefold()
    digits = "".join(str(unicodedata.decimal(char, char)) for char in unicode_text)
    return " ".join("".join(char if char.isalnum() or unicodedata.category(char).startswith("M") else " "
                            for char in digits).split())


def aliases(product):
    return [product["sku"], product["name"], product["hindi"], *product["aliases"]]


def catalogue_text(product):
    return " | ".join(aliases(product)) + f" | unit {product['unit']}"


def exact_match(text, products=PRODUCTS):
    query = normalize(text)
    return next((item["sku"] for item in products if query in map(normalize, aliases(item))), None)


def qualifier_present(text, item):
    qualifier = item["qualifier"]
    if not qualifier:
        return True
    tokens = set(normalize(text).split())
    number_aliases = {
        "4": {"char", "chaar", "4mm", "4sqmm", "चार"},
        "6": {"chhe", "che", "6mm", "6sqmm", "छह"},
        "20": {"bees", "20mm", "बीस"}, "25": {"pachis", "25mm", "पच्चीस"},
        "2925": {"is2925"}, "18": {"18w"},
        "12": {"12mm"}, "16": {"16mm"},
    }
    return all(token in tokens or bool(tokens & number_aliases.get(token, set()))
               for token in normalize(qualifier).split())


def resolve_product(query, models, catalogue_vectors, stage, minimum=None, margin=None, *, products=PRODUCT_BY_ID):
    query_vector = models.embed([{"id": "query", "text": query}], f"{stage} · query embedding", True)["query"]
    if len(query_vector) != len(next(iter(catalogue_vectors.values()))):
        raise ModelFailure("Query and catalogue embedding dimensions differ.")
    similarities = {
        sku: sum(left * right for left, right in zip(query_vector, vector))
        for sku, vector in catalogue_vectors.items()
    }
    shortlist = sorted(similarities, key=similarities.get, reverse=True)[:8]
    exact = exact_match(query, products.values())
    if exact and exact not in shortlist:
        shortlist[-1] = exact
    ranked = models.rerank(query, [{"id": sku, "text": catalogue_text(products[sku])} for sku in shortlist],
                           f"{stage} · reranking")
    candidates = [{
        "sku": entry["item_id"], "name": products[entry["item_id"]]["name"],
        "hindi": products[entry["item_id"]]["hindi"],
        "embedding_cosine": round(similarities[entry["item_id"]], 6), "rerank_score": entry["score"],
        "embedding_rank": shortlist.index(entry["item_id"]) + 1,
        "reason": "Lower rerank score",
    } for entry in ranked]
    best = candidates[0]
    item = products[best["sku"]]
    minimum = float(os.getenv("DEMO_MIN_RERANK", "0.55")) if minimum is None else minimum
    margin = float(os.getenv("DEMO_RERANK_MARGIN", "0.04")) if margin is None else margin
    competing = []
    for candidate in candidates[1:]:
        alternative = products[candidate["sku"]]
        if alternative["family"] == item["family"] and not qualifier_present(query, alternative):
            candidate["reason"] = "The quoted variant does not support this candidate."
        else:
            competing.append(candidate)
    gap = best["rerank_score"] - competing[0]["rerank_score"] if competing else None
    if not qualifier_present(query, item):
        reason = "The quoted description omits the catalogue variant specification or gives a different one."
        selected = None
    elif best["rerank_score"] < minimum or best["embedding_cosine"] < 0.35:
        reason = "The leading candidate did not meet the relevance thresholds."
        selected = None
    elif gap is not None and gap < margin and exact != item["sku"]:
        reason = "The leading candidates are too close to select safely."
        selected = None
    else:
        reason = "Highest rerank score with a supported variant and acceptable relevance."
        selected = item["sku"]
    best["reason"] = reason
    return {"query": query, "selected": selected, "reason": reason, "candidates": candidates,
            "margin": round(gap, 6) if gap is not None else None,
            "thresholds": {"rerank_floor": minimum, "margin": margin, "cosine_floor": 0.35}}


def round_paise(value):
    return financial.round_paise(value)


def money(value):
    return financial.to_decimal(value)


PAGE_MARK = re.compile(r"^--- Page (\d+)(?: \(continued\))? ---$")
GROUNDING_CONTEXTS = {
    "total_inr": r"\btotal\b|\bgross\b|\bpayable\b|\bgrand\b|amount due|\bconsideration\b|\bkul\b|कुल|योग",
    "delivery_days": r"\bdeliver(?:y|ed)?\b|lead time|dispatch|डिलीवरी|वितरण",
    "payment_days": r"\bpayment\b|\bnet\b|भुगतान",
    "quantity": r"\bquantity\b|\bqty\b|मात्रा|\d\s*(?:metres?|meters?|mtrs?|m|pcs?|pieces?|nos?|units?|kg)\b|\d\s*(?:मीटर|नग)",
    "unit_price_inr": (r"unit price|\brate\b|per (?:unit|metre|meter|piece|kg|m)\b|"
                       r"\d\s*/\s*(?:-\s*)?(?:m|mtr|metre|meter|pc|piece|kg|unit)\b|प्रति|दर"),
    "gst_pct": r"\bgst\b|जीएसटी",
}
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def logical_rows(source):
    """(page, row) pairs used for grounding.

    OCR tables arrive as HTML or Markdown and PDF tables as label/value lines. Each table row becomes one row, and a
    short label line without digits is also paired with the value line that follows it. Values must still appear
    next to their own label; nothing is grounded against the document as a whole.
    """
    text = re.sub(r"(?<=\d)[\u00a0\u202f\u2009](?=\d{2,3}(?!\d))", "", source or "")
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?is)</t[dh]>\s*<t[dh][^>]*>", " | ", text)
    text = re.sub(r"(?is)</?(?:tr|thead|tbody|table|br|p|div)\b[^>]*>", "\n", text)
    text = re.sub(r"(?s)<[^<>]{1,80}>", " ", text)
    text = html.unescape(text)
    rows, page, previous = [], None, None
    for raw in text.splitlines():
        line = " ".join(raw.strip(" |").split())
        mark = PAGE_MARK.match(line)
        if mark:
            page, previous = int(mark.group(1)), None
            continue
        if not line or re.fullmatch(r"[-|: ]+", line):
            continue
        rows.append((page, line))
        if previous and not re.search(r"\d", previous) and len(previous) <= 60 and re.search(r"\d", line):
            rows.append((page, f"{previous} | {line}"))
        previous = line
    return rows


def row_numbers(row):
    return {money(token.replace(",", "")) for token in NUMBER.findall(row)}


# A number followed by one of these is a product dimension or rating (4 sq mm, 20 mm, 18 W, 32 A), not an
# ordered quantity.
DIMENSION_SUFFIX = re.compile(
    r"\s*(?:sq\.?\s*mm|sqmm|mm2|mm²|square\s+millimet\w*|millimet\w*|mm\b|cm\b|watts?\b|w\b|amps?\b|a\b|volts?\b|v\b|"
    r"वर्ग|मिमी|मिली|एमएम|वाट|एम्पियर)", re.I)
# Bid or offer validity periods are not delivery or payment periods.
VALIDITY = re.compile(r"(?i)\bvalid(?:ity)?\b|वैधता")


def quantity_numbers(row):
    """Numbers in a row that are not immediately followed by a dimension or rating unit."""
    return {money(match.group().replace(",", "")) for match in NUMBER.finditer(row)
            if not DIMENSION_SUFFIX.match(row, match.end())}


PERIOD_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "a": 1, "an": 1, "ek": 1, "do": 2, "एक": 1, "दो": 2}
PERIOD = re.compile(r"(?i)\b(\d+|one|two|three|four|an?|ek|do|एक|दो)\s*(weeks?|months?|mahin[ae]|hafte|हफ्ते|सप्ताह|महीने|महीना|माह)(?!\w)")


def delivery_period(text):
    """{count, unit, text} for a delivery period stated in weeks or months, or None."""
    match = PERIOD.search(text or "")
    if not match:
        return None
    count = match.group(1).casefold()
    unit = match.group(2).casefold()
    return {"count": int(count) if count.isdigit() else PERIOD_WORDS.get(count),
            "unit": "week" if re.match(r"week|hafte|हफ्ते|सप्ताह", unit) else "month", "text": match.group(0)}


def day_value_present(row, value, payment=False):
    """True when the row states `value` as a number of calendar days (or "net N" for payment terms).

    Weeks, months, working days or business days are not converted: they need clarification.
    """
    number = money(value)
    if number != number.to_integral_value():
        return False
    token = rf"(?<![\d.,])0*{int(number)}(?![\d.,])"
    if re.search(token + r"\s*(?:calendar\s+)?(?:days?|din|दिन)(?!\w)", row, re.I):
        return True
    return payment and re.search(r"\bnet\s*" + token, row, re.I) is not None


def arithmetic_basis(line, numbers):
    """GST basis established by the quotation's own arithmetic (base, GST amount and gross), or None."""
    if any(line.get(key) is None for key in ("quantity", "unit_price_inr", "gst_pct")):
        return None
    base = money(line["quantity"]) * money(line["unit_price_inr"])
    rate = money(line["gst_pct"]) / 100

    def present(value):
        return any(abs(value - number) <= Decimal("0.5") for number in numbers)

    exclusive = present(base) and (present(base * (1 + rate)) or present(base * rate))
    inclusive = present(base) and present(base / (1 + rate)) and not present(base * (1 + rate))
    if exclusive != inclusive:
        return inclusive
    return None


def grounded_quote(quote, source, *, details=None):
    values = quote.model_dump(mode="json") if hasattr(quote, "model_dump") else quote
    text = normalize(source)
    rows = logical_rows(source)
    all_numbers = set().union(*(row_numbers(row) for _, row in rows)) if rows else set()
    page_refs = {}
    missing = []

    def grounded_value(target, key, path, is_text=False):
        value = target[key]
        if value is None:
            return
        if is_text:
            literal = normalize(value)
            pages = sorted({page for page, row in rows if literal and literal in normalize(row) and page})
            present = bool(literal) and literal in text
        else:
            def supports(row):
                if key in ("delivery_days", "payment_days"):
                    return not VALIDITY.search(row) and day_value_present(row, value, key == "payment_days")
                if key == "quantity":
                    return money(value) in quantity_numbers(row)
                return money(value) in row_numbers(row)
            matches = [page for page, row in rows if re.search(GROUNDING_CONTEXTS[key], row, re.I) and supports(row)]
            pages = sorted({page for page in matches if page})
            present = bool(matches)
        if present:
            page_refs[path] = pages
        else:
            target[key] = None
            missing.append(path)

    for field in ("supplier", "reference"):
        grounded_value(values, field, field, True)
    period = next((found for _, row in rows if re.search(GROUNDING_CONTEXTS["delivery_days"], row, re.I) and not VALIDITY.search(row)
                   for found in [delivery_period(row)] if found), None)
    for field in ("total_inr", "delivery_days", "payment_days"):
        grounded_value(values, field, field)
    if values["currency"] and not re.search(r"(?i)\b(?:INR|Rs\.?|rupees?|rupaye|rupaiye|rupay|rupiya|rupaiya)\b|₹|रुपये|रुपए", source):
        values["currency"] = None
        missing.append("currency")
    basis_sources = {}
    # A GST basis counts only when stated in a row that names GST or tax ("Freight included" is not a GST basis).
    tax_rows = [row for _, row in rows if re.search(r"(?i)\bgst\b|\btax(?:es)?\b|जीएसटी|कर\b", row)]
    inclusive = any(re.search(r"(?i)includ(?:e[ds]?|ing)|inclusive|\bincl\b|s[ae]met|sahit|सहित|समेत", row) for row in tax_rows)
    exclusive = any(re.search(r"(?i)exclud(?:e[ds]?|ing)|exclusive|\bexcl\b|\bextra\b|\bplus\b|\badditional\b|\balag\b|"
                              r"\+\s*(?:\d+\s*%\s*)?gst|अलग|अतिरिक्त", row) for row in tax_rows)
    for index, line in enumerate(values["lines"]):
        grounded_value(line, "product", f"lines.{index}.product", True)
        for field in ("quantity", "unit_price_inr", "gst_pct"):
            grounded_value(line, field, f"lines.{index}.{field}")
        stated = line["price_includes_gst"]
        textual = not ((stated is True and (not inclusive or exclusive)) or (stated is False and not exclusive))
        if stated is not None and textual:
            basis_sources[str(index)] = "stated GST basis"
        elif stated is not None and arithmetic_basis(line, all_numbers) is stated:
            # Base amount, GST amount and gross printed in the quotation establish the basis for this unit price.
            basis_sources[str(index)] = "quotation arithmetic"
        elif stated is not None:
            line["price_includes_gst"] = None
            missing.append(f"lines.{index}.price_includes_gst")
    values["evidence"] = [snippet for snippet in values["evidence"] if normalize(snippet) and normalize(snippet) in text]
    if values.get("delivery_days") is None and period:
        values["delivery_period"] = period
    for index, charge in enumerate(values.get("charges") or []):
        # A charge amount or percentage counts only when printed in a row naming the charge; otherwise it is unstated.
        cue = (r"freight|transport|carriage|delivery charge|packing|loading|handling|installation|charge"
               if charge["kind"] in ("freight", "other") else r"discount|rebate|less\b")
        for field in ("amount_inr", "percent"):
            if charge.get(field) is not None and not any(
                    re.search(cue, row, re.I) and money(charge[field]) in row_numbers(row) for _, row in rows):
                charge[field] = None
                missing.append(f"charges.{index}.{field}")
        for field, pattern in (("gst_pct", r"\bgst\b|tax"), ("includes_gst", r"\bgst\b|tax"), ("before_gst", r"\bgst\b|tax|before|after")):
            if charge.get(field) is not None and not any(re.search(cue, row, re.I) and re.search(pattern, row, re.I) for _, row in rows):
                charge[field] = None
                missing.append(f"charges.{index}.{field}")
    if values.get("freight_included") is not None and not re.search(r"(?i)freight", source):
        values["freight_included"] = None
        missing.append("freight_included")
    if "quotation" in values["documents"] and not re.search(r"(?i)\bquote\b|quot(?:ation|e)|कोटेशन", source):
        values["documents"].remove("quotation")
    if details is not None:
        details.update(page_refs=page_refs, basis_sources=basis_sources)
    return values, missing


# ---------------------------------------------------------------- long quotations

COMMERCIAL_CUES = re.compile(
    r"(?i)quot|rate|price|amount|total|gst|tax|deliver|payment|quantity|qty|supplier|vendor|product|item|specif|"
    r"validity|freight|invoice|₹|\binr\b|\brs\b|rupee|rupay|metre|meter|annex|schedule|boq|bill of quantities|"
    r"कुल|दर|मात्रा|डिलीवरी|भुगतान|जीएसटी|कोटेशन")


def page_relevance(text):
    return len(COMMERCIAL_CUES.findall(text or ""))


def quotation_windows(pages, limit):
    """Pack relevant pages into extraction windows of at most `limit` characters, keeping page markers.

    Pages without any commercial or product term are listed as skipped rather than dropped silently.
    """
    windows, skipped, current, size = [], [], [], 0
    for page in pages:
        if page_relevance(page["text"]) == 0:
            skipped.append(page["page"])
            continue
        header = f"--- Page {page['page']} ---"
        block = f"{header}\n{page['text'].strip()}"
        parts = [block]
        if len(block) > limit:
            parts, chunk = [], header
            for line in page["text"].splitlines():
                for offset in range(0, max(len(line), 1), limit - 200):
                    piece = line[offset:offset + limit - 200]
                    if len(chunk) + len(piece) + 1 > limit:
                        parts.append(chunk)
                        chunk = f"--- Page {page['page']} (continued) ---"
                    chunk += "\n" + piece
            parts.append(chunk)
        for part in parts:
            if current and size + len(part) + 2 > limit:
                windows.append(current)
                current, size = [], 0
            current.append((page["page"], part))
            size += len(part) + 2
    if current:
        windows.append(current)
    return windows, skipped


def _same(left, right):
    if isinstance(left, str) and isinstance(right, str):
        return normalize(left) == normalize(right)
    if isinstance(left, (int, float)) and isinstance(right, (int, float)) and not isinstance(left, bool):
        return money(left) == money(right)
    return left == right


def _agree(field, found, conflicts, label):
    """One value when every window that grounded the field agrees; None plus a recorded conflict otherwise."""
    distinct = []
    for value, pages in found:
        if not any(_same(value, existing) for existing, _ in distinct):
            distinct.append((value, pages))
    if len(distinct) > 1:
        conflicts.append({"field": label, "values": [{"value": value, "pages": pages} for value, pages in distinct]})
        return None
    return distinct[0][0] if distinct else None


def merge_extractions(parts):
    """Merge grounded extraction windows. Returns (values, ungrounded field paths, conflicts)."""
    if len(parts) == 1:
        values, missing, _ = parts[0]
        return values, missing, []
    conflicts = []
    merged = {"documents": [], "evidence": [], "lines": []}
    grounded_paths, missing_paths = set(), set()
    for field in ("supplier", "reference", "currency", "total_inr", "delivery_days", "payment_days"):
        found = [(values[field], (details.get("page_refs") or {}).get(field, [])) for values, _, details in parts
                 if values[field] is not None]
        merged[field] = _agree(field, found, conflicts, field)
        if found:
            grounded_paths.add(field)
    groups = []
    for values, missing, details in parts:
        for index, line in enumerate(values["lines"]):
            key = normalize(line["product"]) if line["product"] else None
            group = next((item for item in groups if key and item["key"] and (key in item["key"] or item["key"] in key)), None)
            if group is None:
                group = {"key": key, "rows": []}
                groups.append(group)
            prefix = f"lines.{index}."
            refs = {name[len(prefix):]: pages for name, pages in (details.get("page_refs") or {}).items() if name.startswith(prefix)}
            group["rows"].append((line, refs, {path[len(prefix):] for path in missing if path.startswith(prefix)}))
    line_missing = []
    for number, group in enumerate(groups):
        line = {}
        for field in ("product", "quantity", "unit", "unit_price_inr", "gst_pct", "price_includes_gst"):
            found = [(row[field], refs.get(field, [])) for row, refs, _ in group["rows"] if row[field] is not None]
            line[field] = _agree(field, found, conflicts, f"lines.{number}.{field}")
            if not found and any(field in absent for _, _, absent in group["rows"]):
                line_missing.append(f"lines.{number}.{field}")
        merged["lines"].append(line)
    if any("charges" in values for values, _, _ in parts):
        # Charges are taken from every window and de-duplicated; differing freight statements are a conflict.
        merged["charges"] = []
        for values, _, _ in parts:
            for charge in values.get("charges") or []:
                if charge not in merged["charges"]:
                    merged["charges"].append(charge)
        found = [(values["freight_included"], []) for values, _, _ in parts if values.get("freight_included") is not None]
        merged["freight_included"] = _agree("freight_included", found, conflicts, "freight_included")
    period = next((values["delivery_period"] for values, _, _ in parts if values.get("delivery_period")), None)
    if period and merged.get("delivery_days") is None:
        merged["delivery_period"] = period
    for values, missing, _ in parts:
        missing_paths.update(path for path in missing if not path.startswith("lines."))
        for document in values["documents"]:
            if document not in merged["documents"]:
                merged["documents"].append(document)
        for snippet in values["evidence"]:
            if snippet not in merged["evidence"] and len(merged["evidence"]) < 24:
                merged["evidence"].append(snippet)
    return merged, sorted(missing_paths - grounded_paths) + line_missing, conflicts


UNIT_ALIASES = {
    "m": {"m", "meter", "meters", "metre", "metres", "mtr", "mtrs", "मीटर"},
    "km": {"km", "kilometer", "kilometers", "kilometre", "kilometres", "किलोमीटर"},
    "cm": {"cm", "centimeter", "centimeters", "centimetre", "centimetres", "सेंटीमीटर"},
    "mm": {"mm", "millimeter", "millimeters", "millimetre", "millimetres", "मिलीमीटर"},
    "pc": {"pc", "pcs", "piece", "pieces", "unit", "units", "nos", "no", "each", "ea", "नग", "पीस"},
    "kg": {"kg", "kgs", "kilogram", "kilograms", "किलो", "किलोग्राम"},
    "g": {"g", "gram", "grams", "ग्राम"},
    # "MT" is not accepted: in Indian quotations it can mean metric tonne or metre.
    "t": {"t", "tonne", "tonnes", "ton", "tons", "टन"},
}
# Exact conversion factors from a quoted unit to a catalogue unit. Packs, boxes, rolls and coils are deliberately
# absent: they convert only when the pack size is known, which the quotation schema does not record.
UNIT_FACTORS = {("km", "m"): Decimal(1000), ("cm", "m"): Decimal("0.01"), ("mm", "m"): Decimal("0.001"),
                ("g", "kg"): Decimal("0.001"), ("t", "kg"): Decimal(1000)}


def unit_factor(quoted_unit, catalogue_unit):
    """Conversion factor from a quoted unit to the catalogue unit, or None if incompatible or unknown."""
    unit = next((key for key, variants in UNIT_ALIASES.items() if normalize(quoted_unit) in variants), None)
    if unit is None:
        return None
    if unit == catalogue_unit:
        return Decimal(1)
    return UNIT_FACTORS.get((unit, catalogue_unit))


def normalize_line(line, product):
    """Catalogue-unit line amounts from the shared financial engine, or None if the unit does not convert."""
    factor = unit_factor(line["unit"], product["unit"])
    if factor is None:
        return None
    amounts = financial.line_amounts(line["quantity"], line["unit_price_inr"], line["gst_pct"],
                                     line["price_includes_gst"], factor)
    return {"sku": product["sku"], "quantity": float(amounts["quantity"]), "unit": product["unit"],
            "net_unit_paise": amounts["net_unit_paise"], "net_paise": amounts["net_paise"],
            "gst_paise": amounts["gst_paise"], "gross_paise": amounts["gross_paise"]}


def quotation_pages(record, models, stage):
    """Readable pages of a quotation with their source method. Native PDF text is used directly and SIE OCR reads
    pages that carry little or no text (the same rule the tender indexer uses)."""
    from tender_evidence import document_pages

    limits = quote_limits()
    if record["format"] == "text":
        return [{"page": 1, "text": record["text"], "method": "message text"}], {"pages": 1, "ocr_pages": [], "unread_pages": []}
    data = record["content"]
    if record["format"] == "pdf":
        if not data.startswith(b"%PDF-"):
            raise ModelFailure("The uploaded file is not a PDF.")
        pages, ocr_pages, unread = [], [], []
        for number, page in enumerate(document_pages(data, max_pages=limits["max_pages"]), 1):
            if isinstance(page, tuple):
                base, image = page
                if len(ocr_pages) >= limits["max_ocr_pages"]:
                    pages.append({"page": number, "text": base, "method": "PDF text (OCR page budget reached)"})
                    unread.append(number)
                    continue
                pages.append({"page": number, "text": models.ocr(image, f"{stage} · OCR page {number}"), "method": "SIE OCR"})
                ocr_pages.append(number)
            else:
                pages.append({"page": number, "text": page, "method": "PDF text"})
        return pages, {"pages": len(pages), "ocr_pages": ocr_pages, "unread_pages": unread}
    with Image.open(BytesIO(data)) as image:
        if image.width * image.height > 20_000_000:
            raise ModelFailure("The uploaded image exceeds 20 megapixels.")
        image = image.convert("RGB")
        image.thumbnail((2200, 2200))
        output = BytesIO()
        image.save(output, format="JPEG", quality=92)
        text = models.ocr(output.getvalue(), f"{stage} · image OCR")
    return [{"page": 1, "text": text, "method": "SIE image OCR"}], {"pages": 1, "ocr_pages": [1], "unread_pages": []}


def joined_pages(pages):
    return "\n\n".join(f"--- Page {page['page']} ---\n{page['text'].strip()}" for page in pages)


def source_text(record, models, stage):
    pages, _ = quotation_pages(record, models, stage)
    return pages[0]["text"] if record["format"] == "text" else joined_pages(pages)


def spreadsheet_pages(record, models, stage):
    """Native worksheet sections (no OCR). SIE is consulted only for headers the synonym table cannot classify."""
    import spreadsheet
    from time import monotonic

    started = monotonic()
    analysis = spreadsheet.analyse(record["content"], record.get("name") or "quotation.xlsx", models, stage)
    parse_ms = round((monotonic() - started) * 1000)
    pages = analysis["pages"]
    document = {"pages": len(pages), "ocr_pages": [], "unread_pages": [], "format": "spreadsheet",
                "spreadsheet": analysis["preview"], "parse_ms": parse_ms,
                "semantic_header_calls": analysis["semantic_calls"]}
    return pages, document, analysis


def _same_value(left, right):
    if isinstance(left, (int, float)) and isinstance(right, (int, float)) and not isinstance(left, bool):
        return money(left) == money(right)
    if isinstance(left, str) and isinstance(right, str):
        unit = lambda text: next((key for key, variants in UNIT_ALIASES.items() if normalize(text) in variants), normalize(text))
        return unit(left) == unit(right)  # "metre" and "m" are the same unit
    return left == right


def reconcile_spreadsheet(book, grounded, ungrounded, conflicts):
    """Combine the deterministic cell reading with the SIE extraction.

    Product-table rows with mapped headers are read straight from their cells; SIE values fill fields the cells do not
    give (for example a GST basis stated only in prose). Where both state a value and they differ, the field is a
    recorded conflict and is left empty, so it is clarified with the supplier rather than guessed.
    """
    import spreadsheet

    table = spreadsheet.table_lines(book)
    pairs = spreadsheet.pair_fields(book)
    model_lines = list(grounded.get("lines") or [])
    lines, used = [], set()
    for row in table:
        if not row["product"] or row["quantity"] is None or row["unit_price_inr"] is None:
            continue
        key = normalize(row["product"])
        position = next((index for index, line in enumerate(model_lines) if index not in used and line.get("product")
                         and (normalize(line["product"]) in key or key in normalize(line["product"]))), None)
        model = model_lines[position] if position is not None else {}
        if position is not None:
            used.add(position)
        line = {}
        for field in LINE_FIELDS:
            cell_value = row.get(field)
            model_value = model.get(field)
            if cell_value is not None and model_value is not None and field != "product" and not _same_value(cell_value, model_value):
                conflicts.append({"field": f"lines.{len(lines)}.{field}", "values": [
                    {"value": cell_value, "source": "spreadsheet cells", "cell": f"{row['sheet']}!{row['cells'].get(_ROLE.get(field), '')}"},
                    {"value": model_value, "source": "SIE structured extraction"}]})
                line[field] = None
            else:
                line[field] = cell_value if cell_value is not None else model_value
        lines.append(line)
    if lines:
        # Extra model lines are kept only when their product text was grounded (e.g. an item stated in prose);
        # a model line whose product failed grounding is a misreading of a row the cells already describe.
        lines += [line for index, line in enumerate(model_lines) if index not in used and line.get("product")]
        grounded["lines"] = lines
        ungrounded = [path for path in ungrounded if not path.startswith("lines.")]
    for field in ("supplier", "reference", "total_inr", "delivery_days", "payment_days"):
        found = pairs.get(field)
        if not found:
            continue
        if grounded.get(field) is None:
            grounded[field] = found["value"]
            ungrounded = [path for path in ungrounded if path != field]
        elif field in ("total_inr", "delivery_days", "payment_days") and not _same_value(grounded[field], found["value"]):
            conflicts.append({"field": field, "values": [
                {"value": found["value"], "source": "spreadsheet cells", "cell": found["evidence"]["ref"]},
                {"value": grounded[field], "source": "SIE structured extraction"}]})
            grounded[field] = None
    for field in ("validity_days", "gstin", "supplier_code"):
        if pairs.get(field):
            grounded[field] = pairs[field]["value"]
    if grounded.get("supplier") and not pairs.get("supplier_code"):
        code = SUPPLIER_CODE.search(" ".join(value["text"] for sheet in book["sheets"] for pair in sheet.get("pairs", [])
                                             if pair["label"] and re.search(r"(?i)supplier|vendor|register", pair["label"])
                                             for value in pair["values"]))
        if code:
            grounded["supplier_code"] = code.group(1).upper()
    return grounded, ungrounded, conflicts, table, pairs


_ROLE = {"product": "product", "quantity": "quantity", "unit": "unit", "unit_price_inr": "unit_price", "gst_pct": "gst_pct",
         "price_includes_gst": "unit_price"}


def spreadsheet_findings(book, extracted, table, refs):
    """Stated line amounts (cells) next to the engine's amounts, and formula issues that affect grounded fields."""
    stated = []
    for index, line in enumerate(extracted.get("lines") or []):
        row = next((item for item in table if item["product"] and line.get("product")
                    and normalize(item["product"]) == normalize(line["product"])), None)
        if not row:
            continue
        entry = {"line": index, "net_inr": row["stated_net_inr"], "gst_inr": row["stated_gst_inr"], "gross_inr": row["stated_gross_inr"],
                 "refs": {key: refs.get(f"lines.{index}.{key}", [{}])[0].get("ref") for key in ("stated_net", "stated_gst", "stated_gross")}}
        if all(line.get(field) is not None for field in ("quantity", "unit_price_inr", "gst_pct", "price_includes_gst")):
            amounts = financial.line_amounts(line["quantity"], line["unit_price_inr"], line["gst_pct"], line["price_includes_gst"])
            entry["computed"] = {"net_paise": amounts["net_paise"], "gst_paise": amounts["gst_paise"], "gross_paise": amounts["gross_paise"]}
            entry["differences"] = {}
            for key, paise in (("net_inr", "net_paise"), ("gst_inr", "gst_paise"), ("gross_inr", "gross_paise")):
                if entry[key] is not None:
                    difference = int(financial.round_half_up(Decimal(str(entry[key])) * 100, 0)) - amounts[paise]
                    entry["differences"][key] = difference
        stated.append(entry)
    # A formula affects the evaluation when it feeds a grounded field or a mapped product-table cell (rate, GST, amounts).
    referenced = {item["ref"] for values in refs.values() for item in values}
    referenced |= {f"{row['sheet']}!{address}" for row in table for address in row["cells"].values()}
    issues = [{**issue, "affects_evaluation": issue["cell"] in referenced or issue["status"] == "stale"}
              for issue in book.get("formula_issues", [])]
    return stated, issues


def extract_quotation(record, models, stage, schema):
    """Read, window, extract and ground one quotation. Long documents are never sent in a single model request."""
    limits = quote_limits()
    analysis = None
    if record["format"] == "spreadsheet":
        pages, document, analysis = spreadsheet_pages(record, models, stage)
        if not pages:
            raise ModelFailure("No worksheet contains readable cells.")
    else:
        pages, document = quotation_pages(record, models, stage)
    text = pages[0]["text"] if record["format"] == "text" else joined_pages(pages)
    if not text.strip():
        raise ModelFailure("The quotation contains no readable text.")
    if record["format"] == "text":
        windows, skipped = [[(1, text)]], []
    else:
        windows, skipped = quotation_windows(pages, limits["window_chars"])
    if not windows:
        raise ModelFailure("No page of the quotation mentions products, prices or commercial terms.")
    unanalysed = []
    if len(windows) > limits["max_windows"]:
        ranked = sorted(range(len(windows)), key=lambda i: -sum(page_relevance(part) for _, part in windows[i]))
        keep = sorted(ranked[:limits["max_windows"]])
        unanalysed = sorted({page for index, window in enumerate(windows) if index not in keep for page, _ in window})
        windows = [windows[index] for index in keep]
    parts, ranges = [], []
    for window in windows:
        window_text = "\n\n".join(part for _, part in window)
        first, last = window[0][0], window[-1][0]
        ranges.append([first, last])
        label = f"{stage} · structured extraction" + (f" · pages {first}–{last}" if len(windows) > 1 else "")
        extracted = models.extract_quote(window_text, schema, label)
        details = {}
        values, missing = grounded_quote(extracted, window_text, details=details)
        parts.append((values, missing, details))
    grounded, ungrounded, conflicts = merge_extractions(parts)
    spreadsheet_issues = []
    if analysis is not None:
        import spreadsheet
        grounded, ungrounded, conflicts, table, _ = reconcile_spreadsheet(analysis["book"], grounded, ungrounded, conflicts)
        # Every value, including those read from cells, must still pass the shared grounding rules.
        regrounded, missing = grounded_quote(grounded, text)
        grounded = {**regrounded, **{key: grounded[key] for key in ("validity_days", "gstin", "supplier_code") if key in grounded}}
        ungrounded = sorted(set(ungrounded) | set(missing))
    else:
        validity = next((int(match.group(1)) for _, row in logical_rows(text) if VALIDITY.search(row)
                         for match in [re.search(r"(\d{1,3})\s*(?:calendar\s+)?(?:days?|din|दिन)", row, re.I)] if match), None)
        if validity is not None:
            grounded["validity_days"] = validity
    refs = {}
    grounded_quote({**grounded, "lines": [dict(line) for line in grounded["lines"]],
                    "documents": list(grounded["documents"]), "evidence": list(grounded["evidence"]),
                    "charges": [dict(charge) for charge in grounded.get("charges") or []]},
                   text, details=refs)
    document.update(windows=ranges, skipped_pages=skipped, unanalysed_pages=unanalysed,
                    methods={str(page["page"]): page["method"] for page in pages},
                    page_refs=refs.get("page_refs", {}), basis_sources=refs.get("basis_sources", {}))
    if analysis is not None:
        # Spreadsheets cite cells (Sheet!C8), never PDF-style page numbers.
        cell_refs = spreadsheet.cell_references(analysis["book"], grounded, table)
        stated, spreadsheet_issues = spreadsheet_findings(analysis["book"], grounded, table, cell_refs)
        document.update(page_refs={}, cell_refs=cell_refs, stated_lines=stated, formula_issues=spreadsheet_issues,
                        sheets={str(page["page"]): page["sheet"] for page in pages})
    review_text = "\n\n".join("\n\n".join(part for _, part in window) for window in windows)[:8000]
    return {"text": text, "review_text": review_text, "extracted": grounded, "ungrounded": ungrounded,
            "conflicts": conflicts, "document": document, "spreadsheet_issues": spreadsheet_issues}


def explicitly_alternative_specification(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    # The procurement gate cannot turn a supplier's shared-unit alternatives into
    # a confirmed order. This is independent of the matching score.
    units = r"(?:sq\.?\s*mm|mm|cm|watts?|w|amps?|a|way|मिमी|एमएम)"
    number = r"\d+(?:\.\d+)?"
    return re.search(rf"{number}\s*(?:{units}\s*)?(?:\bor\b|या)\s*{number}\s*{units}(?!\w)", normalized) is not None


SUPPLIER_CODE = re.compile(r"\b(SUP-\d{2,3})\b", re.I)


def split_supplier(value):
    """Separate a printed register code ("Name | SUP-01") from the quoted company name. The name match is unchanged."""
    if not isinstance(value, str) or not value.strip():
        return value, None
    code = SUPPLIER_CODE.search(value)
    if not code:
        return value, None
    name = re.split(r"\s*(?:[|;(\[]|,\s*SUP-|\s-\s)\s*", value[:code.start()] + "|" + value[code.end():], maxsplit=1)[0].strip()
    return name or value, code.group(1).upper()


def evaluate_quote(extracted, tender, models, get_catalogue, stage, *, derive_total=False, agent_context=None):
    """Evaluate one extracted quotation with the four procurement agents (procurement_agents.py).

    The Supplier Validation, RFI, Technical and Financial agents receive one immutable shared context; the supervisor
    resolves their dependencies and aggregates the same flags, checks and totals the single-function engine produced.
    `agent_context` optionally adds the submission (bidder identity), a tender-clause review for the RFI Agent, the
    agent-result store and the execution mode.
    """
    import procurement_agents

    context = procurement_agents.build_context(extracted, tender, stage=stage, derive_total=derive_total,
                                               **(agent_context or {}))
    quote, agents = procurement_agents.evaluate(context, models, get_catalogue)
    if agents["tender_evidence"] is not None:
        quote["tender_evidence"] = agents["tender_evidence"]  # its flags came from the RFI Agent
    quote["agents"] = {"agents": agents["agents"], "execution": agents["execution"]}
    return quote


def budget_block_for(tender, net_paise, gross_paise):
    gate = financial.budget_gate((tender or {}).get("budget"), net_paise, gross_paise)
    return gate


def quote_status(quote):
    """Deterministic holds win; supplier clarifications come next. A quote whose only gap is a failed provider
    request is `awaiting_provider`: never eligible, and never presented to the supplier as a clarification."""
    levels = {flag["level"] for flag in quote["flags"]}
    if "hold" in levels:
        return "held"
    if "clarify" in levels:
        return "needs_clarification"
    if "provider" in levels:
        return "awaiting_provider"
    return "eligible"


def compare_quotes(quotes, tender):
    by_identity = {}
    for quote in quotes:
        supplier = quote["supplier"]
        reference = normalize(quote["extracted"]["reference"])
        if supplier and reference:
            by_identity.setdefault((supplier["id"], reference), []).append(quote)
        elif quote.get("fingerprint"):
            by_identity.setdefault((None, quote["fingerprint"]), []).append(quote)
    for (supplier_id, reference), duplicates in by_identity.items():
        if len(duplicates) > 1:
            for quote in duplicates:
                quote["flags"].append({
                    "code": "duplicate_quote", "level": "hold", "message": "The same supplier quote appears more than once.",
                    "evidence": {"supplier_id": supplier_id, "reference": reference, "count": len(duplicates)},
                })

    for quote in quotes:
        quote["status"] = quote_status(quote)
    eligible = [quote for quote in quotes if quote["status"] == "eligible"]
    lowest = min((quote["gross_paise"] for quote in eligible), default=None)
    scores = financial.score_population([
        {"key": quote["input_id"], "gross_paise": quote["gross_paise"], "on_time_pct": quote["supplier"]["on_time_pct"],
         "delivery_days": quote["extracted"]["delivery_days"], "payment_days": quote["extracted"]["payment_days"],
         "supplier_id": quote["supplier"]["id"]} for quote in eligible], POLICY["ranking"], POLICY["max_delivery_days"])
    for quote in eligible:
        score = scores[quote["input_id"]]
        quote.update(score_components=score["components"], score=score["policy_score"], rank=score["rank"])
    ordered = sorted(eligible, key=lambda quote: quote["rank"])
    recommendation = None
    if ordered:
        winner = ordered[0]
        history = {entry["sku"]: [money(row["net_unit_paise"]) for row in HISTORY if row["sku"] == entry["sku"]]
                   for entry in tender["items"]}
        baseline = (sum(round_paise(median(history[entry["sku"]]) * money(entry["quantity"])) for entry in tender["items"])
                    if tender["items"] and all(history.values()) else None)
        recommendation = {
            "input_id": winner["input_id"], "quote_reference": winner["extracted"]["reference"],
            "supplier_id": winner["supplier"]["id"], "supplier": winner["supplier"]["name"],
            "quotation_net_paise": winner["net_paise"], "historical_net_baseline_paise": baseline,
            "historical_net_savings_paise": baseline - winner["net_paise"] if baseline is not None else None,
            "least_eligible_total_paise": lowest, "total_paise": winner["gross_paise"], "gst_paise": winner["gst_paise"],
            "items": winner["lines"], "delivery_days": winner["extracted"]["delivery_days"],
            "payment_days": winner["extracted"]["payment_days"], "currency": "INR",
            "tender_id": tender["id"], "policy_id": POLICY["id"], "state": "pending_human_approval", "simulated": True,
        }
    decision = ("ready_for_approval" if recommendation else
                "needs_clarification" if any(q["status"] == "needs_clarification" for q in quotes) else
                "awaiting_provider" if any(q["status"] == "awaiting_provider" for q in quotes) else "held")
    return {"status": decision, "recommendation": recommendation, "quotes": quotes, "policy": POLICY}
