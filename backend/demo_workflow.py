"""Quote normalization, catalogue resolution and the demo's deterministic decision policy."""

import os
import re
import unicodedata
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from statistics import median
from typing import Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from demo_data import HISTORY, POLICY, PRODUCTS, PRODUCT_BY_ID, SUPPLIERS
from demo_matching import resolve_with_sie
from demo_models import ModelFailure
from groq_ai import read_pdf_pages


class QuoteLine(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    product: str | None
    quantity: float | None = Field(gt=0, le=1000000)
    unit: str | None
    unit_price_inr: float | None = Field(ge=0, le=10000000)
    gst_pct: float | None = Field(ge=0, le=40)
    price_includes_gst: bool | None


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
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def money(value):
    return Decimal(str(value))


def grounded_quote(quote, source):
    values = quote.model_dump(mode="json")
    text = normalize(source)
    lowered = unicodedata.normalize("NFKC", source)
    contexts = {
        "total_inr": r"\btotal\b|\bkul\b|कुल",
        "delivery_days": r"\bdeliver(?:y|ed)?\b|lead time|dispatch|डिलीवरी|वितरण",
        "payment_days": r"\bpayment\b|\bnet\b|भुगतान",
        "quantity": r"\bquantity\b|\bqty\b|मात्रा|\d\s*(?:metres?|meters?|pcs?|kg|मीटर|नग)",
        "unit_price_inr": r"unit price|\brate\b|per (?:unit|metre|meter|piece|kg)|प्रति|दर",
        "gst_pct": r"\bgst\b|जीएसटी",
    }
    missing = []

    def grounded_value(target, key, path, is_text=False):
        value = target[key]
        if value is not None:
            if is_text:
                literal = normalize(value)
                present = bool(literal) and literal in text
            else:
                relevant_lines = [line for line in lowered.splitlines() if re.search(contexts[key], line, re.I)]
                candidates = {money(token.replace(",", "")) for line in relevant_lines
                              for token in re.findall(r"\d[\d,]*(?:\.\d+)?", line)}
                present = money(value) in candidates
            if not present:
                target[key] = None
                missing.append(path)

    for field in ("supplier", "reference"):
        grounded_value(values, field, field, True)
    for field in ("total_inr", "delivery_days", "payment_days"):
        grounded_value(values, field, field)
    if values["currency"] and not re.search(r"(?i)\b(?:INR|Rs\.?|rupees?)\b|₹|रुपये|रुपए", source):
        values["currency"] = None
        missing.append("currency")
    for index, line in enumerate(values["lines"]):
        grounded_value(line, "product", f"lines.{index}.product", True)
        for field in ("quantity", "unit_price_inr", "gst_pct"):
            grounded_value(line, field, f"lines.{index}.{field}")
        inclusive = re.search(r"(?i)includ(?:e[ds]?|ing)|inclusive|s[ae]met|सहित|समेत", source)
        exclusive = re.search(r"(?i)exclud(?:e[ds]?|ing)|exclusive|gst extra|plus gst|जीएसटी अलग", source)
        if ((line["price_includes_gst"] is True and (not inclusive or exclusive))
                or (line["price_includes_gst"] is False and not exclusive)):
            line["price_includes_gst"] = None
            missing.append(f"lines.{index}.price_includes_gst")
    values["evidence"] = [snippet for snippet in values["evidence"] if normalize(snippet) and normalize(snippet) in text]
    if "quotation" in values["documents"] and not re.search(r"(?i)\bquote\b|quot(?:ation|e)|कोटेशन", source):
        values["documents"].remove("quotation")
    return values, missing


UNIT_ALIASES = {
    "m": {"m", "meter", "meters", "metre", "metres", "मीटर"},
    "km": {"km", "kilometer", "kilometers", "kilometre", "kilometres", "किलोमीटर"},
    "pc": {"pc", "pcs", "piece", "pieces", "unit", "units", "nos", "no", "नग", "पीस"},
    "kg": {"kg", "kgs", "kilogram", "kilograms", "किलो", "किलोग्राम"},
    "g": {"g", "gram", "grams", "ग्राम"},
}


def unit_factor(quoted_unit, catalogue_unit):
    """Conversion factor from a quoted unit to the catalogue unit, or None if incompatible."""
    unit = next((key for key, variants in UNIT_ALIASES.items() if normalize(quoted_unit) in variants), None)
    if unit == catalogue_unit:
        return Decimal(1)
    return {("km", "m"): Decimal(1000), ("g", "kg"): Decimal("0.001")}.get((unit, catalogue_unit))


def normalize_line(line, product):
    factor = unit_factor(line["unit"], product["unit"])
    if factor is None:
        return None

    quantity = money(line["quantity"]) * factor
    unit_paise = money(line["unit_price_inr"]) * 100
    tax = 1 + money(line["gst_pct"]) / 100
    gross_unit = unit_paise if line["price_includes_gst"] else unit_paise * tax
    net_unit = gross_unit / tax
    gross = round_paise(gross_unit * money(line["quantity"]))
    net = round_paise(net_unit * money(line["quantity"]))
    return {"sku": product["sku"], "quantity": float(quantity), "unit": product["unit"],
            "net_unit_paise": round_paise(net_unit / factor), "net_paise": net,
            "gst_paise": gross - net, "gross_paise": gross}


def source_text(record, models, stage):
    if record["format"] == "text":
        return record["text"]
    data = record["content"]
    if record["format"] == "pdf":
        if not data.startswith(b"%PDF-"):
            raise ModelFailure("The uploaded file is not a PDF.")
        pages = read_pdf_pages(data, max_pages=6)
        return "\n\n".join(page if isinstance(page, str) else models.ocr(page, f"{stage} · OCR page {index}")
                          for index, page in enumerate(pages, start=1))
    with Image.open(BytesIO(data)) as image:
        if image.width * image.height > 20_000_000:
            raise ModelFailure("The uploaded image exceeds 20 megapixels.")
        image = image.convert("RGB")
        image.thumbnail((2200, 2200))
        output = BytesIO()
        image.save(output, format="JPEG", quality=92)
        return models.ocr(output.getvalue(), f"{stage} · image OCR")


def explicitly_alternative_specification(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    # The procurement gate cannot turn a supplier's shared-unit alternatives into
    # a confirmed order. This is independent of the matching score.
    units = r"(?:sq\.?\s*mm|mm|cm|watts?|w|amps?|a|way|मिमी|एमएम)"
    number = r"\d+(?:\.\d+)?"
    return re.search(rf"{number}\s*(?:{units}\s*)?(?:\bor\b|या)\s*{number}\s*{units}(?!\w)", normalized) is not None


def evaluate_quote(extracted, tender, models, get_catalogue, stage, *, derive_total=False):
    flags = []

    def flag(code, level, message, evidence):
        flags.append({"code": code, "level": level, "message": message, "evidence": evidence})

    supplier = next((item for item in SUPPLIERS if normalize(item["name"]) == normalize(extracted["supplier"])), None)
    if not supplier:
        flag("supplier_reference", "clarify", "Confirm the supplier's registered name.", {"quoted": extracted["supplier"]})
    elif not supplier["gst_verified"] or not supplier["company_registered"]:
        flag("supplier_eligibility", "hold", "The mock supplier register could not verify mandatory compliance.",
             {"supplier_id": supplier["id"], "gst_verified": supplier["gst_verified"],
              "company_registered": supplier["company_registered"], "source": "Synthetic supplier register"})
    if supplier and supplier["on_time_pct"] < POLICY["min_on_time_pct"]:
        flag("historical_delivery", "hold", "Historical on-time delivery is below policy.",
             {"actual_pct": supplier["on_time_pct"], "minimum_pct": POLICY["min_on_time_pct"]})
    for key in ("reference", "currency", "total_inr", "delivery_days", "payment_days"):
        if extracted[key] is None:
            if key == "total_inr" and derive_total:
                continue
            flag(f"missing_{key}", "clarify", f"Confirm {key.replace('_', ' ')}.", {"field": key})
    if extracted["delivery_days"] is not None and extracted["delivery_days"] > POLICY["max_delivery_days"]:
        flag("delivery_deadline", "hold", "Quoted delivery exceeds the mandatory deadline.",
             {"offered_days": extracted["delivery_days"], "maximum_days": POLICY["max_delivery_days"]})
    if extracted["payment_days"] is not None and extracted["payment_days"] < POLICY["min_payment_days"]:
        flag("payment_terms", "hold", "Payment terms are shorter than policy permits.",
             {"offered_days": extracted["payment_days"], "minimum_days": POLICY["min_payment_days"]})
    documents = sorted(set(tender["mandatory_documents"]) - set(extracted["documents"]))
    if documents:
        flag("mandatory_documents", "hold", "A mandatory document is missing.", {"missing_documents": documents})
    if not extracted["lines"]:
        flag("no_line_items", "clarify", "No grounded line items were extracted.", {})
    if not tender["items"]:
        flag("tender_items_missing", "clarify",
             "The tender has no catalogue line items, so substitution and quantity cannot be checked.",
             {"tender_id": tender["id"], "reason": tender.get("items_reason")})

    requirements = {item["sku"]: item["quantity"] for item in tender["items"]}
    matches = []
    lines = []
    for index, line in enumerate(extracted["lines"], start=1):
        if not line["product"]:
            flag("product_description", "clarify", "Confirm the product description.", {"line": index})
            continue
        match = resolve_with_sie(line["product"], models, get_catalogue(), f"{stage} · item {index}")
        matches.append(match)
        if explicitly_alternative_specification(line["product"]):
            flag("product_ambiguity", "clarify", "The quote offers alternative specifications. Confirm a single variant.",
                 {"line": index, "description": line["product"], "candidates": match["candidates"][:3]})
            continue
        sku = match["selected"]
        if sku is None:
            flag("product_ambiguity", "clarify", match["reason"],
                 {"line": index, "description": line["product"], "candidates": match["candidates"][:3]})
            continue
        if requirements and sku not in requirements:
            flag("incompatible_substitution", "hold", "The matched item is not an approved tender SKU.",
                 {"offered_sku": sku, "approved_skus": list(requirements)})
        missing = [key for key, value in line.items() if value is None]
        if missing:
            flag("line_values", "clarify", "Confirm missing line item details.", {"line": index, "missing": missing})
            continue
        result = normalize_line(line, PRODUCT_BY_ID[sku])
        if result is None:
            flag("unit_mismatch", "hold", "The quoted unit cannot be converted to the catalogue unit.",
                 {"offered": line["unit"], "required": PRODUCT_BY_ID[sku]["unit"]})
            continue
        lines.append(result)
        previous = [record for record in HISTORY if record["sku"] == sku]
        if previous:
            prices = [record["net_unit_paise"] for record in previous]
            mid = median(prices)
            deviation = (result["net_unit_paise"] - mid) * 100 / mid
            if abs(deviation) > POLICY["price_review_percent"]:
                flag("historical_price", "review", "The normalized net price is outside the historical review band.",
                     {"sku": sku, "net_unit_paise": result["net_unit_paise"], "median_paise": mid,
                      "min_paise": min(prices), "max_paise": max(prices), "deviation_pct": round(deviation, 2),
                      "historical_record_ids": [record["id"] for record in previous]})

    gross = sum(line["gross_paise"] for line in lines) if lines and len(lines) == len(extracted["lines"]) else None
    if gross is not None:
        for sku, quantity in requirements.items():
            actual = sum(line["quantity"] for line in lines if line["sku"] == sku)
            if actual != quantity:
                flag("required_quantity", "hold", "The offered quantity does not match the tender.",
                     {"sku": sku, "required": quantity, "offered": actual})
        if extracted["total_inr"] is not None:
            printed_total = round_paise(money(extracted["total_inr"]) * 100)
            if abs(gross - printed_total) > POLICY["arithmetic_tolerance_paise"]:
                flag("quote_arithmetic", "hold", "The printed total differs from normalized line totals.",
                     {"computed_paise": gross, "printed_paise": printed_total})

    checks = [
        {"rule": code, "passed": passed, "observed": observed, "required": required}
        for code, passed, observed, required in (
            ("GST verification", supplier["gst_verified"] if supplier else None,
             supplier["gst_verified"] if supplier else None, True),
            ("Company registration", supplier["company_registered"] if supplier else None,
             supplier["company_registered"] if supplier else None, True),
            ("Supplier delivery history", supplier["on_time_pct"] >= POLICY["min_on_time_pct"] if supplier else None,
             supplier["on_time_pct"] if supplier else None, f"≥ {POLICY['min_on_time_pct']}%"),
            ("Delivery deadline", extracted["delivery_days"] <= POLICY["max_delivery_days"] if extracted["delivery_days"] is not None else None,
             extracted["delivery_days"], f"≤ {POLICY['max_delivery_days']} days"),
            ("Payment terms", extracted["payment_days"] >= POLICY["min_payment_days"] if extracted["payment_days"] is not None else None,
             extracted["payment_days"], f"≥ {POLICY['min_payment_days']} days"),
            ("Quote document", not documents, extracted["documents"], tender["mandatory_documents"]),
        )
    ]
    return {"supplier": supplier, "extracted": extracted, "matches": matches, "lines": lines, "flags": flags, "checks": checks,
            "gross_paise": gross, "net_paise": sum(line["net_paise"] for line in lines) if gross is not None else None,
            "gst_paise": sum(line["gst_paise"] for line in lines) if gross is not None else None}


def quote_status(quote):
    levels = {flag["level"] for flag in quote["flags"]}
    if "hold" in levels:
        return "held"
    if "clarify" in levels:
        return "needs_clarification"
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
    weights = POLICY["ranking"]
    for quote in eligible:
        offer = quote["gross_paise"]
        delivery = quote["extracted"]["delivery_days"]
        payment = quote["extracted"]["payment_days"]
        quote["score_components"] = {
            "price": round(weights["price"] * (lowest / offer if offer else 1), 2),
            "on_time": round(weights["on_time"] * quote["supplier"]["on_time_pct"] / 100, 2),
            "delivery": round(weights["delivery"] * (1 - delivery / (POLICY["max_delivery_days"] + 1)), 2),
            "payment": round(weights["payment"] * min(payment, 45) / 45, 2),
        }
        quote["score"] = round(sum(quote["score_components"].values()), 2)
    ordered = sorted(eligible, key=lambda quote: (-quote["score"], quote["gross_paise"], quote["supplier"]["id"]))
    for rank, quote in enumerate(ordered, start=1):
        quote["rank"] = rank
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
                "needs_clarification" if any(q["status"] == "needs_clarification" for q in quotes) else "held")
    return {"status": decision, "recommendation": recommendation, "quotes": quotes, "policy": POLICY}
