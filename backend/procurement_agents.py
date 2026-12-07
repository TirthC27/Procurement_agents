"""Four specialized procurement evaluation agents and the dependency-aware supervisor that runs them.

    Shared extraction and normalization (demo_workflow.extract_quotation) -> immutable SharedContext
        |
    Supplier Validation Agent   (register identity, printed codes, GSTIN state, registration, bidder match)
        |
        +-- RFI Agent           (history, mandatory documents, tender-clause review: SIE retrieval + reasoning)
        +-- Technical Agent     (SIE BGE-M3 + Qwen3 reranker catalogue matching, variants, units, quantity, delivery)
        +-- Financial Agent     (phase A: price fields, payment, currency; phase B after Technical: line totals,
        |                        GST, charges, printed total, history band, mandatory budget - financial.py only)
        |
    Dependency resolution -> aggregation -> policy flags (same codes, levels and order as the original engine)

RFI, Technical and Financial phase A run concurrently in a bounded thread pool. Financial phase B is the only
operation deferred until Technical finishes, because unit conversion and SKU history need the matched catalogue item.
Agents never write procurement state: they return results; `agent.py` (the supervisor) is the only state writer.

Each result records its input hash. A stored result is reused only for an identical input hash, so a price-only
revision re-runs the Financial Agent and reuses the other three; a changed tender snapshot, policy, catalogue,
budget or supplier changes the hash and forces a fresh run.
"""
import copy
import hashlib
import json
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timezone
from statistics import median
from time import perf_counter

import financial
import supplier_identity
from demo_data import HISTORY, POLICY, PRODUCTS, PRODUCT_BY_ID, SUPPLIERS
from demo_models import ModelFailure, ProviderFailure

log = logging.getLogger("bidtrust.agents")

AGENT_VERSION = "2026.12-agents-1"
ORDER = ("supplier_validation", "rfi", "technical", "financial")
AGENTS = {
    "supplier_validation": {
        "label": "Supplier Validation Agent", "depends_on": [],
        "responsibilities": ["Match the quoted supplier to the register (canonical name, variants, printed code)",
                             "Detect conflicting printed register codes and GSTIN state codes",
                             "Check mock GST verification and company registration",
                             "Confirm the quotation belongs to the registered bidder of the submission",
                             "Request clarification when identity is ambiguous"]},
    "rfi": {
        "label": "RFI Agent", "depends_on": ["supplier_validation"],
        "responsibilities": ["Supplier historical delivery performance against the mandatory minimum",
                             "Mandatory documents", "Tender-clause compliance review (SIE retrieval + reasoning)"]},
    "technical": {
        "label": "Technical Evaluation Agent", "depends_on": ["supplier_validation"],
        "responsibilities": ["Catalogue matching with SIE BGE-M3 embeddings and Qwen3 reranking",
                             "Alternative or ambiguous specifications", "Approved tender SKUs",
                             "Unit conversion and quantities", "Delivery requirements"]},
    "financial": {
        "label": "Financial Evaluation Agent", "depends_on": ["supplier_validation"], "deferred_on": ["technical"],
        "responsibilities": ["Grounded price, quantity and GST fields", "Payment terms",
                             "Line net, GST and gross from financial.py (after Technical unit conversion)",
                             "Freight, charges and discounts", "Supplier-stated total check",
                             "Historical price band", "Mandatory budget ceiling"]},
}
LINE_FIELDS = ("product", "quantity", "unit", "unit_price_inr", "gst_pct", "price_includes_gst")
FINANCIAL_LINE_CODES = {"line_values", "zero_price"}
SCORE_MEANINGS = {
    "identity": "difflib SequenceMatcher ratio on canonical names (0-1). A string similarity, not a probability.",
    "embedding_cosine": "Cosine similarity of SIE BGE-M3 dense vectors. A similarity, not a probability.",
    "rerank_score": "SIE Qwen3-Reranker relevance score. Uncalibrated; compared with a configured floor and margin.",
    "compatibility": "Deterministic variant, unit and quantity rules. Pass/fail, not a score.",
}


def max_concurrency():
    return max(1, int(os.getenv("AGENT_MAX_CONCURRENCY", "3")))


def agent_timeout():
    return float(os.getenv("AGENT_TIMEOUT_S", "240"))


_pool_lock = threading.Lock()
_pool = {"executor": None, "size": None}


def _executor():
    size = max_concurrency()
    with _pool_lock:
        if _pool["executor"] is None or _pool["size"] != size:
            _pool["executor"] = ThreadPoolExecutor(max_workers=size, thread_name_prefix="bidtrust-agent")
            _pool["size"] = size
        return _pool["executor"]


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


REGISTER_VERSION = _digest(SUPPLIERS)[:12]
CATALOGUE_VERSION = _digest(PRODUCTS)[:12]
HISTORY_VERSION = _digest(HISTORY)[:12]
POLICY_VERSION = f"{POLICY['id']}:{_digest(POLICY)[:8]}"


# ------------------------------------------------------------------ shared context

def build_context(extracted, tender, *, stage="Q1", derive_total=False, submission=None, quotation_id=None,
                  revision=None, tender_review=None, review_key=None, store=None, execution=None, reuse=True):
    """Versioned, read-only input shared by all four agents (one extraction, never re-extracted per agent)."""
    tender = tender or {}
    data = {
        "tender_id": tender.get("id"), "tender_items": copy.deepcopy(tender.get("items") or []),
        "tender_items_reason": tender.get("items_reason"),
        "mandatory_documents": list(tender.get("mandatory_documents") or []),
        "tender_document_version": list((review_key or {}).get("snapshot") or []),
        "budget": copy.deepcopy(tender.get("budget")),
        "quotation_id": quotation_id, "revision": revision, "stage": stage, "derive_total": bool(derive_total),
        "extracted": copy.deepcopy(extracted),
        "registered_supplier_id": (submission or {}).get("supplier_id") if submission is not None else None,
        "has_submission": submission is not None,
        "submission": ({key: submission.get(key) for key in ("bid_id", "supplier_id", "bidder_name")}
                       if submission is not None else None),
        "policy": copy.deepcopy(POLICY), "policy_version": POLICY_VERSION, "register_version": REGISTER_VERSION,
        "catalogue_version": CATALOGUE_VERSION, "history_version": HISTORY_VERSION,
        "review_key": copy.deepcopy(review_key) if tender_review else None,
        "negotiation": copy.deepcopy((revision or {}).get("negotiation")) if isinstance(revision, dict) else None,
        "evaluation_config": {"max_concurrency": max_concurrency(),
                              "execution": execution or os.getenv("AGENT_EXECUTION", "parallel"),
                              "min_rerank": os.getenv("DEMO_MIN_RERANK", "0.55"),
                              "rerank_margin": os.getenv("DEMO_RERANK_MARGIN", "0.04")},
    }
    data["context_version"] = _digest({key: value for key, value in data.items() if key != "evaluation_config"})[:16]
    return {"data": data, "tender_review": tender_review, "store": store if reuse else None}


def _flag(order, code, level, message, evidence):
    return {"_order": order, "code": code, "level": level, "message": message, "evidence": evidence}


def _decision(flags):
    levels = {flag["level"] for flag in flags}
    if "hold" in levels:
        return "held"
    if "clarify" in levels:
        return "clarification"
    if "provider" in levels:
        return "provider_pending"
    return "passed"


# ------------------------------------------------------------------ agent 1: supplier validation

def supplier_validation_inputs(data):
    extracted = data["extracted"]
    return {"agent": "supplier_validation", "version": AGENT_VERSION, "supplier": extracted.get("supplier"),
            "supplier_code": extracted.get("supplier_code"), "gstin": extracted.get("gstin"),
            "reference_present": extracted.get("reference") is not None, "registered": data["registered_supplier_id"],
            "bidder_name": (data["submission"] or {}).get("bidder_name"),
            "has_submission": data["has_submission"], "register": data["register_version"],
            "thresholds": [supplier_identity.ACCEPT, supplier_identity.MARGIN, supplier_identity.CODE_SUPPORT]}


def run_supplier_validation(data):
    """Identity is established before any supplier-dependent result is authorized."""
    from demo_workflow import split_supplier

    extracted = data["extracted"]
    flags = []
    quoted_name, quoted_code = split_supplier(extracted.get("supplier"))
    quoted_code = quoted_code or extracted.get("supplier_code")
    identity = supplier_identity.resolve(quoted_name, quoted_code, extracted.get("gstin"))
    supplier = identity["supplier"]
    conflict = identity["conflict"] or {}
    if conflict.get("kind") == "register_code":
        flags.append(_flag((10, 0), "supplier_code", "hold",
                           "The supplier code printed on the quotation belongs to a different register entry.",
                           {"quoted": extracted.get("supplier"), "quoted_code": conflict["quoted_code"],
                            "register_id": supplier["id"]}))
    if conflict.get("kind") == "gstin_state":
        flags.append(_flag((10, 1), "supplier_gstin", "clarify",
                           "The GSTIN state code on the quotation differs from the registered supplier's.",
                           {"gstin": conflict["gstin"], "register_state": conflict["register_state"],
                            "supplier_id": supplier["id"]}))
    if not supplier:
        flags.append(_flag((10, 2), "supplier_reference", "clarify", "Confirm the supplier's registered name.",
                           {"quoted": extracted.get("supplier"), "candidates": identity["candidates"],
                            "score": identity["score"], "scale": identity["scale"], "method": identity["method"]}))
    elif identity["method"] in ("variant", "code"):
        flags.append(_flag((10, 2), "supplier_name_variant", "review",
                           f"The quoted supplier name differs slightly from the register entry {supplier['name']}.",
                           {"quoted": quoted_name, "register_name": supplier["name"], "score": identity["score"],
                            "scale": identity["scale"], "method": identity["method"]}))
    elif not supplier["gst_verified"] or not supplier["company_registered"]:
        flags.append(_flag((10, 2), "supplier_eligibility", "hold",
                           "The mock supplier register could not verify mandatory compliance.",
                           {"supplier_id": supplier["id"], "gst_verified": supplier["gst_verified"],
                            "company_registered": supplier["company_registered"], "source": "Synthetic supplier register"}))
    if extracted.get("reference") is None:
        flags.append(_flag((30, 0), "missing_reference", "clarify", "Confirm reference.", {"field": "reference"}))
    if data["has_submission"]:
        registered = next((item for item in SUPPLIERS if item["id"] == data["registered_supplier_id"]), None)
        if not (registered and supplier and supplier["id"] == registered["id"]):
            submission = data["submission"] or {}
            flags.append(_flag((400,), "supplier_identity", "hold",
                               ("The submitting bidder is not in the supplier register." if not registered else
                                "The quotation names a different supplier from the registered bidder."),
                               {"submission_id": submission.get("bid_id"), "bidder_name": submission.get("bidder_name"),
                                "registered_supplier_id": (registered or {}).get("id"),
                                "quoted_supplier": extracted.get("supplier"),
                                "quoted_supplier_id": (supplier or {}).get("id")}))
    checks = [
        {"rule": "GST verification", "passed": supplier["gst_verified"] if supplier else None,
         "observed": supplier["gst_verified"] if supplier else None, "required": True},
        {"rule": "Company registration", "passed": supplier["company_registered"] if supplier else None,
         "observed": supplier["company_registered"] if supplier else None, "required": True},
    ]
    summary = {key: identity[key] for key in ("quoted", "quoted_code", "method", "score", "scale", "thresholds",
                                              "candidates", "accepted", "conflict")}
    summary["supplier_id"] = (supplier or {}).get("id")
    findings = [flag["message"] for flag in flags]
    gstin = extracted.get("gstin")
    findings.append("GSTIN printed on the quotation: state code checked against the register band only; the mock "
                    "register holds no full GSTIN, so full GSTIN verification is not claimed." if gstin else
                    "No GSTIN printed on the quotation; GST status comes from the mock register flag.")
    return {"flags": flags, "checks": checks,
            "output": {"supplier": supplier, "identity": summary, "supplier_id": (supplier or {}).get("id"),
                       "identity_match": {"method": identity["method"], "score": identity["score"],
                                          "score_type": "string_similarity", "is_probability": False,
                                          "scale": identity["scale"]},
                       "registered_supplier_id": data["registered_supplier_id"],
                       "requires_clarification": any(flag["level"] == "clarify" for flag in flags)},
            "findings": findings,
            "evidence": [{"kind": "register", "supplier_id": (supplier or {}).get("id"),
                          "register_name": (supplier or {}).get("name"), "quoted": extracted.get("supplier"),
                          "gstin": gstin}]}


# ------------------------------------------------------------------ agent 2: RFI

def rfi_inputs(data, validation):
    extracted = data["extracted"]
    supplier = validation["output"]["supplier"] or {}
    review = data["review_key"]
    return {"agent": "rfi", "version": AGENT_VERSION, "supplier": {key: supplier.get(key) for key in ("id", "on_time_pct")},
            "documents": sorted(extracted.get("documents") or []), "mandatory": sorted(data["mandatory_documents"]),
            "min_on_time": data["policy"]["min_on_time_pct"], "register": data["register_version"],
            "review": review}


def run_rfi(data, validation, tender_review=None):
    extracted = data["extracted"]
    supplier = validation["output"]["supplier"]
    policy = data["policy"]
    flags = []
    if supplier and supplier["on_time_pct"] < policy["min_on_time_pct"]:
        flags.append(_flag((20,), "historical_delivery", "hold", "Historical on-time delivery is below policy.",
                           {"actual_pct": supplier["on_time_pct"], "minimum_pct": policy["min_on_time_pct"]}))
    documents = sorted(set(data["mandatory_documents"]) - set(extracted.get("documents") or []))
    if documents:
        flags.append(_flag((50,), "mandatory_documents", "hold", "A mandatory document is missing.",
                           {"missing_documents": documents}))
    checks = [
        {"rule": "Supplier delivery history", "passed": supplier["on_time_pct"] >= policy["min_on_time_pct"] if supplier else None,
         "observed": supplier["on_time_pct"] if supplier else None, "required": f"≥ {policy['min_on_time_pct']}%"},
        {"rule": "Quote document", "passed": not documents, "observed": extracted.get("documents"),
         "required": data["mandatory_documents"]},
    ]
    evidence = None
    models_used = []
    if tender_review is not None:
        # SIE retrieval (BGE-M3 + Qwen3 reranker) of mandatory clauses, deterministic clause checks and a grounded
        # reasoning review. A provider failure here is a resumable provider state, never a supplier finding.
        from tender_evidence import apply_tender_evaluation

        evidence = tender_review()
        reviewer = (evidence or {}).get("reviewer") or {}
        models_used = [name for name in (reviewer.get("model"),) if name]
        # The clause-review flags (violation hold, open finding clarification, provider pending) belong to this agent.
        scratch = {"flags": []}
        apply_tender_evaluation(scratch, evidence)
        for position, flag in enumerate(scratch["flags"]):
            flags.append(_flag((300, position), flag["code"], flag["level"], flag["message"], flag["evidence"]))
    findings = [flag["message"] for flag in flags]
    if supplier:
        findings.append(f"On-time delivery history {supplier['on_time_pct']}% (minimum {policy['min_on_time_pct']}%).")
    for row in (evidence or {}).get("findings") or []:
        findings.append(f"Tender clause · {row.get('topic')}: {row.get('finding')} ({row.get('status')})")
    citations = [{"kind": "tender_clause", **ref} for row in (evidence or {}).get("findings") or []
                 for ref in (row.get("evidence") or [])[:2] if isinstance(ref, dict)]
    return {"flags": flags, "checks": checks, "findings": findings, "evidence": citations[:12], "models": models_used,
            "output": {"tender_evidence": evidence, "missing_documents": documents,
                       "on_time_pct": (supplier or {}).get("on_time_pct")}}


# ------------------------------------------------------------------ agent 3: technical

def technical_inputs(data, models):
    extracted = data["extracted"]
    return {"agent": "technical", "version": AGENT_VERSION, "tender_items": data["tender_items"],
            "lines": [{"product": line.get("product"), "unit": line.get("unit"),
                       "quantity": _number_key(line.get("quantity"))} for line in extracted.get("lines") or []],
            "delivery_days": extracted.get("delivery_days"), "delivery_period": extracted.get("delivery_period"),
            "max_delivery": data["policy"]["max_delivery_days"], "catalogue": data["catalogue_version"],
            "models": _model_ids(models),
            "thresholds": [data["evaluation_config"]["min_rerank"], data["evaluation_config"]["rerank_margin"]]}


def _number_key(value):
    """100, 100.0 and "100" hash identically; None stays None."""
    if value is None or isinstance(value, bool):
        return value
    try:
        return format(financial.to_decimal(value).normalize(), "f")
    except ValueError:
        return str(value)


def _model_ids(models):
    values = [getattr(models, "embed_model", None), getattr(models, "rerank_model", None)]
    return [value if isinstance(value, str) else None for value in values]


def run_technical(data, models, get_catalogue):
    import demo_workflow as dw

    extracted = data["extracted"]
    policy = data["policy"]
    flags = []
    if extracted.get("delivery_days") is None:
        flags.append(_flag((30, 3), "missing_delivery_days", "clarify", "Confirm delivery days.", {"field": "delivery_days"}))
    if extracted.get("delivery_days") is not None and extracted["delivery_days"] > policy["max_delivery_days"]:
        flags.append(_flag((40,), "delivery_deadline", "hold", "Quoted delivery exceeds the mandatory deadline.",
                           {"offered_days": extracted["delivery_days"], "maximum_days": policy["max_delivery_days"]}))
    if not extracted.get("lines"):
        flags.append(_flag((60,), "no_line_items", "clarify", "No grounded line items were extracted.", {}))
    if not data["tender_items"]:
        flags.append(_flag((61,), "tender_items_missing", "clarify",
                           "The tender has no catalogue line items, so substitution and quantity cannot be checked.",
                           {"tender_id": data["tender_id"], "reason": data["tender_items_reason"]}))
    requirements = {item["sku"]: item["quantity"] for item in data["tender_items"]}
    lines = []
    for index, line in enumerate(extracted.get("lines") or [], start=1):
        row = {"index": index, "product": line.get("product"), "product_missing": not line.get("product"),
               "match": None, "alternative_spec": False, "selected": None, "substitution_violation": False,
               "unit_factor": None, "catalogue_unit": None, "catalogue_quantity": None, "fractional": False}
        lines.append(row)
        if row["product_missing"]:
            continue
        match = dw.resolve_with_sie(line["product"], models, get_catalogue(), f"{data['stage']} · item {index}")
        row["match"] = match
        if dw.explicitly_alternative_specification(line["product"]):
            row["alternative_spec"] = True
            continue
        sku = match["selected"]
        row["selected"] = sku
        if sku is None:
            continue
        product = PRODUCT_BY_ID[sku]
        row["catalogue_unit"] = product["unit"]
        row["substitution_violation"] = bool(requirements) and sku not in requirements
        if line.get("unit") is not None:
            factor = dw.unit_factor(line["unit"], product["unit"])
            row["unit_factor"] = str(factor) if factor is not None else None
            if factor is not None and line.get("quantity") is not None:
                quantity = dw.money(line["quantity"]) * factor
                row["catalogue_quantity"] = float(quantity)
                row["fractional"] = product["unit"] == "pc" and quantity != quantity.to_integral_value()
    period = extracted.get("delivery_period")
    if extracted.get("delivery_days") is None and period:
        check = financial.delivery_check(period.get("count"), period.get("unit"), policy["max_delivery_days"])
        evidence = {**check, "stated": period.get("text")}
        if check["status"] == "exceeds":
            flags.append(_flag((110,), "delivery_deadline", "hold", "Quoted delivery exceeds the mandatory deadline.", evidence))
        elif check["status"] == "within":
            flags.append(_flag((110,), "delivery_period_days", "clarify", "Confirm the delivery period in calendar days.", evidence))
    checks = [{"rule": "Delivery deadline",
               "passed": extracted["delivery_days"] <= policy["max_delivery_days"] if extracted.get("delivery_days") is not None else None,
               "observed": extracted.get("delivery_days"), "required": f"≤ {policy['max_delivery_days']} days"}]
    findings = []
    matches = []
    for row in lines:
        match = row["match"] or {}
        best = (match.get("candidates") or [{}])[0]
        if row["match"] is not None:
            matches.append({"line": row["index"], "description": row["product"], "selected": row["selected"],
                            "reason": match.get("reason"), "embedding_cosine": best.get("embedding_cosine"),
                            "rerank_score": best.get("rerank_score"), "margin": match.get("margin"),
                            "alternative_spec": row["alternative_spec"], "unit_factor": row["unit_factor"],
                            "candidates": [{key: candidate.get(key) for key in ("sku", "embedding_cosine", "rerank_score")}
                                           for candidate in (match.get("candidates") or [])[:3]]})
        findings.append(f"Line {row['index']}: " + (
            "no product description" if row["product_missing"] else
            "alternative specifications offered; clarification required" if row["alternative_spec"] else
            f"no single catalogue variant ({match.get('reason')})" if row["selected"] is None else
            f"{row['selected']} selected" + (" (not an approved tender SKU)" if row["substitution_violation"] else "")
            + ("" if row["unit_factor"] is not None or row["catalogue_unit"] is None else "; quoted unit does not convert")))
    return {"flags": flags, "checks": checks, "findings": findings + [flag["message"] for flag in flags],
            "models": [name for name in _model_ids(models) if name],
            "evidence": [{"kind": "catalogue_match", **row} for row in matches],
            "output": {"lines": lines, "requirements": requirements, "score_meanings": SCORE_MEANINGS}}


def quantity_findings(requirements, included_quantities):
    """Dependent technical check: offered quantity per approved SKU over the lines that were priced."""
    flags = []
    for position, (sku, quantity) in enumerate(requirements.items()):
        actual = sum((financial.to_decimal(value) for line_sku, value in included_quantities if line_sku == sku),
                     financial.to_decimal(0))
        if actual != financial.to_decimal(quantity):
            # The figures are in the message: TND-2026-144 was held with this flag because its structured line item
            # said 60 while the description and every quotation said 100 metres, which the old message did not show.
            flags.append(_flag((90, position), "required_quantity", "hold",
                               f"The offered quantity ({float(actual):g}) does not match the tender's structured line item "
                               f"for {sku} ({float(financial.to_decimal(quantity)):g}).",
                               {"sku": sku, "required": quantity, "offered": float(actual)}))
    return flags


# ------------------------------------------------------------------ agent 4: financial

def financial_inputs(data):
    extracted = data["extracted"]
    return {"agent": "financial", "version": AGENT_VERSION, "derive_total": data["derive_total"],
            "lines": [{key: line.get(key) for key in LINE_FIELDS} for line in extracted.get("lines") or []],
            "total_inr": extracted.get("total_inr"), "currency": extracted.get("currency"),
            "payment_days": extracted.get("payment_days"), "charges": extracted.get("charges") or [],
            "freight_included": extracted.get("freight_included"), "budget": data["budget"],
            "policy": data["policy_version"], "history": data["history_version"]}


def run_financial_independent(data):
    """Phase A: everything that needs no technical result."""
    extracted = data["extracted"]
    policy = data["policy"]
    flags = []
    if extracted.get("currency") is None:
        flags.append(_flag((30, 1), "missing_currency", "clarify", "Confirm currency.", {"field": "currency"}))
    if extracted.get("total_inr") is None and not data["derive_total"]:
        flags.append(_flag((30, 2), "missing_total_inr", "clarify", "Confirm total inr.", {"field": "total_inr"}))
    if extracted.get("payment_days") is None:
        flags.append(_flag((30, 4), "missing_payment_days", "clarify", "Confirm payment days.", {"field": "payment_days"}))
    if extracted.get("payment_days") is not None and extracted["payment_days"] < policy["min_payment_days"]:
        flags.append(_flag((41,), "payment_terms", "hold", "Payment terms are shorter than policy permits.",
                           {"offered_days": extracted["payment_days"], "minimum_days": policy["min_payment_days"]}))
    lines = []
    for index, line in enumerate(extracted.get("lines") or [], start=1):
        missing = [key for key in LINE_FIELDS if line.get(key) is None]
        zero = not missing and financial.to_decimal(line["unit_price_inr"]) == 0
        lines.append({"index": index, "missing": missing, "zero_price": zero})
    checks = [{"rule": "Payment terms",
               "passed": extracted["payment_days"] >= policy["min_payment_days"] if extracted.get("payment_days") is not None else None,
               "observed": extracted.get("payment_days"), "required": f"≥ {policy['min_payment_days']} days"}]
    return {"flags": flags, "checks": checks, "output": {"lines": lines}}


def run_financial_dependent(data, phase_a, included):
    """Phase B (deferred on Technical): authoritative amounts from financial.py for the technically resolved lines."""
    import demo_workflow as dw

    extracted = data["extracted"]
    policy = data["policy"]
    flags = []
    lines = []
    for index, sku in included:
        line = extracted["lines"][index - 1]
        result = dw.normalize_line(line, PRODUCT_BY_ID[sku])
        result["gst_pct"] = line["gst_pct"]
        lines.append(result)
        previous = [record for record in HISTORY if record["sku"] == sku]
        if previous:
            prices = [record["net_unit_paise"] for record in previous]
            mid = median(prices)
            deviation = (dw.money(result["net_unit_paise"]) - dw.money(mid)) * 100 / dw.money(mid)
            if abs(deviation) > policy["price_review_percent"]:
                flags.append(_flag((70, index, 7), "historical_price", "review",
                                   "The normalized net price is outside the historical review band.",
                                   {"sku": sku, "net_unit_paise": result["net_unit_paise"], "median_paise": mid,
                                    "min_paise": min(prices), "max_paise": max(prices),
                                    "deviation_pct": float(financial.round_half_up(deviation, 2)),
                                    "historical_record_ids": [record["id"] for record in previous]}))
    complete = bool(lines) and len(lines) == len(extracted.get("lines") or [])
    totals = financial.quote_totals(lines if complete else [])
    commercial = None
    charges = extracted.get("charges") or []
    if complete and (charges or extracted.get("freight_included") is not None):
        commercial, issues = financial.apply_charges(lines, charges, extracted.get("freight_included"))
        if issues:
            flags.append(_flag((80,), "commercial_terms", "clarify",
                               "Confirm the tax treatment and amounts of the stated charges or discounts.",
                               {"issues": issues, "charges": charges, "freight_included": extracted.get("freight_included")}))
            totals = {"net_paise": None, "gst_paise": None, "gross_paise": None}
        else:
            totals = {key: commercial[key] for key in ("net_paise", "gst_paise", "gross_paise")}
    gross = totals["gross_paise"]
    if gross is not None:
        check = financial.printed_total_check(gross, extracted.get("total_inr"), policy["arithmetic_tolerance_paise"])
        if check is not None and not check["within_tolerance"]:
            flags.append(_flag((91,), "quote_arithmetic", "hold", "The printed total differs from normalized line totals.",
                               {"computed_paise": check["computed_paise"], "printed_paise": check["printed_paise"],
                                "difference_paise": check["difference_paise"]}))
    block = financial.budget_gate(data["budget"], totals["net_paise"], gross)
    if block:
        flags.append(_flag((100,), block["code"], block["level"], block["message"], block["evidence"]))
    budget_check = financial.ceiling_compliance((data["budget"] or {}).get("ceiling"), totals["net_paise"], gross)
    return {"flags": flags, "output": {"lines": lines, "complete": complete, "commercial": commercial,
                                       "net_paise": totals["net_paise"], "gst_paise": totals["gst_paise"],
                                       "gross_paise": gross, "budget_check": budget_check}}


# ------------------------------------------------------------------ execution helpers

class AgentResultStore:
    """Content-addressed agent results in MongoDB (`agent_results`). Keys include every input and version."""

    def __init__(self, collection, source_run=None):
        self.collection = collection
        self.source_run = source_run

    def get(self, agent, input_hash):
        try:
            row = self.collection.find_one({"_id": f"{agent}:{input_hash}"})
        except Exception:  # a cache read must never stop an evaluation
            return None
        return row if isinstance(row, dict) and isinstance(row.get("result"), dict) else None

    def put(self, agent, input_hash, result):
        try:
            self.collection.update_one({"_id": f"{agent}:{input_hash}"}, {"$setOnInsert": {
                "agent": agent, "input_hash": input_hash, "result": result, "created_at": _now(),
                "source_run": self.source_run}}, upsert=True)
        except Exception:
            log.warning("Agent result for %s could not be stored.", agent)


def _plain(value):
    """BSON/JSON-safe copy (Decimal -> float/str) of an agent output."""
    return json.loads(json.dumps(value, default=lambda item: float(item) if hasattr(item, "is_finite") else str(item)))


def _timed(agent, input_hash, data, operation, store, trace, models_default=()):
    """Run (or reuse) one agent. Returns a result record with real wall-clock timestamps."""
    record = {"agent": agent, "label": AGENTS[agent]["label"], "version": AGENT_VERSION,
              "depends_on": AGENTS[agent]["depends_on"], "deferred_on": AGENTS[agent].get("deferred_on", []),
              "input_hash": input_hash, "context_version": data["context_version"],
              "quotation_id": data["quotation_id"], "revision": (data["revision"] or {}).get("number")
              if isinstance(data["revision"], dict) else data["revision"]}
    cached = store.get(agent, input_hash) if store is not None else None
    started_wall, started = _now(), perf_counter()
    if cached is not None:
        body = copy.deepcopy(cached["result"])
        for flag in body.get("flags") or []:
            flag["_order"] = tuple(flag["_order"])  # JSON stores the order key as a list
        record.update(body, reused=True, reused_from=cached.get("source_run"), reused_created_at=str(cached.get("created_at")))
    else:
        trace({"stage": f"{data['stage']} · {AGENTS[agent]['label']}", "provider": "BidTrust agents", "model": None,
               "status": "running", "agent": agent})
        body = operation()
        record.update(body, reused=False)
    record.update(started_at=started_wall, finished_at=_now(), duration_ms=round((perf_counter() - started) * 1000, 2),
                  _t0=started, _t1=perf_counter(), thread=threading.current_thread().name)
    record.setdefault("models", list(models_default))
    record["decision"] = _decision(record.get("flags") or [])
    record["status"] = "completed"
    if cached is None and store is not None and record["decision"] != "provider_pending" and agent != "financial":
        store.put(agent, input_hash, _plain({key: body[key] for key in body if not key.startswith("_")}))
    trace({"stage": f"{data['stage']} · {AGENTS[agent]['label']}", "provider": "BidTrust agents", "model": None,
           "status": "cached" if record["reused"] else "completed", "agent": agent,
           "duration_ms": round(record["duration_ms"]),
           "output": {"decision": record["decision"], "reused": record["reused"], "input_hash": input_hash[:16],
                      "flags": [flag["code"] for flag in record.get("flags") or []]}})
    return record


def _overlap(intervals):
    """Pairwise overlap (ms) and the peak number of agents running at once."""
    total = 0.0
    for position, (a0, a1) in enumerate(intervals):
        for b0, b1 in intervals[position + 1:]:
            total += max(0.0, min(a1, b1) - max(a0, b0))
    events = sorted([(start, 1) for start, _ in intervals] + [(end, -1) for _, end in intervals], key=lambda e: (e[0], e[1]))
    peak = current = 0
    for _, step in events:
        current += step
        peak = max(peak, current)
    return round(total * 1000, 2), peak


# ------------------------------------------------------------------ supervisor evaluation

def evaluate(context, models, get_catalogue):
    """Run the four agents with their dependencies and aggregate one quote result (same shape as before)."""
    data = context["data"]
    store = context["store"]
    trace = getattr(models, "trace", None) or (lambda entry: None)
    if not callable(trace):
        trace = lambda entry: None
    serial = data["evaluation_config"]["execution"] == "serial"
    started, started_wall = perf_counter(), _now()

    validation = _timed("supplier_validation", _digest(supplier_validation_inputs(data)), data,
                        lambda: run_supplier_validation(data), store, trace)
    if validation["reused"]:
        # A reused identity result keeps its decision; the evidence names the current submission.
        for flag in validation["flags"]:
            if flag["code"] == "supplier_identity" and data["submission"]:
                flag["evidence"] = {**flag["evidence"], "submission_id": data["submission"].get("bid_id")}
    rfi_hash = _digest(rfi_inputs(data, validation))
    tech_hash = _digest(technical_inputs(data, models))
    fin_hash = _digest({**financial_inputs(data), "technical": tech_hash})
    jobs = {
        "rfi": lambda: _timed("rfi", rfi_hash, data, lambda: run_rfi(data, validation, context["tender_review"]), store, trace),
        "technical": lambda: _timed("technical", tech_hash, data, lambda: run_technical(data, models, get_catalogue),
                                    store, trace),
        # Financial results are always recomputed: deterministic, milliseconds, and the agent most revisions change.
        "financial": lambda: _timed("financial", fin_hash, data, lambda: run_financial_independent(data), None, trace),
    }
    results = {}
    if serial:
        for name in ("rfi", "technical", "financial"):
            results[name] = jobs[name]()
    else:
        executor = _executor()
        futures = {name: executor.submit(job) for name, job in jobs.items()}
        errors = {}
        for name, future in futures.items():
            try:
                results[name] = future.result(timeout=agent_timeout())
            except FutureTimeout:
                future.cancel()
                errors[name] = ProviderFailure("BidTrust agents", "timeout",
                                               f"The {AGENTS[name]['label']} did not finish within {agent_timeout():g} s.")
            except BaseException as error:  # collected so every agent finishes before the first failure is raised
                errors[name] = error
        if errors:
            name, error = next(iter(errors.items()))
            trace({"stage": f"{data['stage']} · {AGENTS[name]['label']}", "provider": "BidTrust agents", "model": None,
                   "status": "error", "agent": name, "error": str(error)})
            raise error

    # Dependency resolution: walk each line in the original gate order using both agents' per-line results.
    technical, fin = results["technical"], results["financial"]
    tech_lines = technical["output"]["lines"]
    fin_lines = fin["output"]["lines"]
    flags = [*validation["flags"], *results["rfi"]["flags"], *technical["flags"], *fin["flags"]]
    before = len(flags)
    included = []
    matches = []
    for row, money_row in zip(tech_lines, fin_lines):
        index = row["index"]
        if row["product_missing"]:
            flags.append(_flag((70, index, 0), "product_description", "clarify", "Confirm the product description.",
                               {"line": index}))
            continue
        match = row["match"]
        matches.append(match)
        if row["alternative_spec"]:
            flags.append(_flag((70, index, 1), "product_ambiguity", "clarify",
                               "The quote offers alternative specifications. Confirm a single variant.",
                               {"line": index, "description": row["product"], "candidates": match["candidates"][:3]}))
            continue
        if row["selected"] is None:
            flags.append(_flag((70, index, 1), "product_ambiguity", "clarify", match["reason"],
                               {"line": index, "description": row["product"], "candidates": match["candidates"][:3]}))
            continue
        if row["substitution_violation"]:
            flags.append(_flag((70, index, 2), "incompatible_substitution", "hold", "The matched item is not an approved tender SKU.",
                               {"offered_sku": row["selected"], "approved_skus": list(technical["output"]["requirements"])}))
        if money_row["missing"]:
            flags.append(_flag((70, index, 3), "line_values", "clarify", "Confirm missing line item details.",
                               {"line": index, "missing": money_row["missing"]}))
            continue
        if money_row["zero_price"]:
            flags.append(_flag((70, index, 4), "zero_price", "clarify", "Confirm the unit price; a zero price cannot be evaluated.",
                               {"line": index, "unit_price_inr": data["extracted"]["lines"][index - 1]["unit_price_inr"]}))
            continue
        if row["unit_factor"] is None:
            flags.append(_flag((70, index, 5), "unit_mismatch", "hold", "The quoted unit cannot be converted to the catalogue unit.",
                               {"offered": data["extracted"]["lines"][index - 1]["unit"], "required": row["catalogue_unit"]}))
            continue
        if row["fractional"]:
            flags.append(_flag((70, index, 6), "fractional_quantity", "clarify", "Piece quantities must be whole numbers.",
                               {"line": index, "quantity": row["catalogue_quantity"], "unit": "pc"}))
            continue
        included.append((index, row["selected"]))
    # Per-line findings belong to the agent that owns the check, so each agent's decision reflects them.
    line_flags = flags[before:]
    technical.setdefault("deferred_flags", []).extend(
        flag for flag in line_flags if flag["code"] not in FINANCIAL_LINE_CODES)
    fin_line_flags = [flag for flag in line_flags if flag["code"] in FINANCIAL_LINE_CODES]

    # Financial phase B is the only deferred operation: it needs Technical's SKU and unit conversion.
    phase_b_start, phase_b_wall = perf_counter(), _now()
    dependent = run_financial_dependent(data, fin, included)
    phase_b = {"started_at": phase_b_wall, "finished_at": _now(),
               "duration_ms": round((perf_counter() - phase_b_start) * 1000, 2), "_t0": phase_b_start, "_t1": perf_counter()}
    flags += dependent["flags"]
    fin_out = dependent["output"]
    if fin_out["gross_paise"] is not None:
        dependent_quantity = quantity_findings(technical["output"]["requirements"],
                                               [(line["sku"], line["quantity"]) for line in fin_out["lines"]])
        flags += dependent_quantity
        technical["deferred_flags"].extend(dependent_quantity)
    fin["flags"] = fin["flags"] + fin_line_flags + dependent["flags"]
    fin["phase_b"] = phase_b
    fin["decision"] = _decision(fin["flags"])
    fin["output"] = {**fin["output"], **{key: value for key, value in fin_out.items() if key != "lines"},
                     "priced_lines": fin_out["lines"]}
    fin["findings"] = [flag["message"] for flag in fin["flags"]] + (
        [f"Computed net ₹{fin_out['net_paise'] / 100:,.2f}, GST ₹{fin_out['gst_paise'] / 100:,.2f}, gross "
         f"₹{fin_out['gross_paise'] / 100:,.2f} (financial.py, paise)."] if fin_out["gross_paise"] is not None else
        ["No authoritative total: a line or commercial term is unresolved."])
    fin["evidence"] = [{"kind": "computation", "net_paise": fin_out["net_paise"], "gst_paise": fin_out["gst_paise"],
                        "gross_paise": fin_out["gross_paise"], "stated_total_inr": data["extracted"].get("total_inr"),
                        "budget_check": fin_out["budget_check"]}]
    if technical["deferred_flags"]:
        technical["decision"] = _decision(technical["flags"] + technical["deferred_flags"])
        technical["findings"] = technical["findings"] + [flag["message"] for flag in technical["deferred_flags"]]
    finished = perf_counter()

    ordered = sorted(flags, key=lambda flag: flag["_order"])
    public_flags = [{key: value for key, value in flag.items() if key != "_order"} for flag in ordered]
    supplier = validation["output"]["supplier"]
    checks_by_rule = {row["rule"]: row for result in (validation, results["rfi"], technical, fin) for row in result["checks"]}
    checks = [checks_by_rule[rule] for rule in ("GST verification", "Company registration", "Supplier delivery history",
                                                "Delivery deadline", "Payment terms", "Quote document")]
    agents = [validation, results["rfi"], technical, fin]
    intervals = [(row["_t0"], row["_t1"]) for row in agents[1:]]
    overlap_ms, peak = _overlap(intervals)
    timeline = []
    for row in agents:
        timeline.append({"agent": row["agent"], "phase": "main", "start_ms": round((row["_t0"] - started) * 1000, 2),
                         "end_ms": round((row["_t1"] - started) * 1000, 2), "reused": row["reused"]})
    timeline.append({"agent": "financial", "phase": "dependent", "start_ms": round((phase_b["_t0"] - started) * 1000, 2),
                     "end_ms": round((phase_b["_t1"] - started) * 1000, 2), "reused": False})
    execution = {"mode": "serial" if serial else "parallel", "max_concurrency": data["evaluation_config"]["max_concurrency"],
                 "started_at": started_wall, "finished_at": _now(), "wall_ms": round((finished - started) * 1000, 2),
                 "sum_agent_ms": round(sum(row["duration_ms"] for row in agents) + phase_b["duration_ms"], 2),
                 "overlap_ms": overlap_ms, "peak_concurrency": peak, "timeline": timeline,
                 "context_version": data["context_version"], "policy_version": data["policy_version"],
                 "reused": [row["agent"] for row in agents if row["reused"]],
                 "executed": [row["agent"] for row in agents if not row["reused"]]}
    for row in agents:
        for key in ("_t0", "_t1"):
            row.pop(key, None)
        row["flags"] = [{key: value for key, value in flag.items() if key != "_order"} for flag in row.get("flags") or []]
        if row.get("deferred_flags"):
            row["deferred_flags"] = [{key: value for key, value in flag.items() if key != "_order"} for flag in row["deferred_flags"]]
    phase_b.pop("_t0", None)
    phase_b.pop("_t1", None)
    rfi = results["rfi"]
    quote = {"supplier": supplier, "extracted": data["extracted"], "matches": matches, "lines": fin_out["lines"],
             "flags": public_flags, "checks": checks, "identity": validation["output"]["identity"],
             "gross_paise": fin_out["gross_paise"], "net_paise": fin_out["net_paise"], "gst_paise": fin_out["gst_paise"],
             **({"commercial": fin_out["commercial"]} if fin_out["commercial"] else {}),
             "budget_check": fin_out["budget_check"]}
    return quote, {"agents": [_public(row) for row in agents], "execution": execution,
                   "tender_evidence": rfi["output"].get("tender_evidence"), "applies_identity": data["has_submission"]}


def _public(row):
    """Agent record for storage and display (no supplier register objects or raw catalogue vectors)."""
    output = copy.deepcopy(row.get("output") or {})
    if row["agent"] == "supplier_validation":
        output.pop("supplier", None)
    if row["agent"] == "rfi":
        evidence = output.pop("tender_evidence", None) or {}
        output["tender_review"] = {"coverage": evidence.get("coverage"), "needs_review": evidence.get("needs_review"),
                                   "findings": len(evidence.get("findings") or []),
                                   "provider_failure": bool(evidence.get("provider_failure"))} if evidence else None
    if row["agent"] == "technical":
        output["lines"] = [{key: line.get(key) for key in ("index", "product", "selected", "alternative_spec",
                                                           "substitution_violation", "unit_factor", "catalogue_unit",
                                                           "catalogue_quantity", "fractional", "product_missing")}
                           for line in output.get("lines") or []]
    return _plain({**{key: value for key, value in row.items() if key != "output"}, "output": output})


def summary_for_storage(agents_block):
    """Compact record stored on a submission's evaluation (`evaluation.agents`)."""
    if not agents_block:
        return None
    return {"agents": [{key: row.get(key) for key in (
        "agent", "label", "decision", "status", "reused", "reused_from", "started_at", "finished_at", "duration_ms",
        "input_hash", "context_version", "quotation_id", "revision", "depends_on", "deferred_on", "models", "thread",
        "phase_b")} | {"findings": (row.get("findings") or [])[:8], "evidence": (row.get("evidence") or [])[:6],
                      "flags": [{key: flag.get(key) for key in ("code", "level", "message")}
                                for flag in (row.get("flags") or []) + (row.get("deferred_flags") or [])],
                      "output": {key: value for key, value in (row.get("output") or {}).items()
                                 if key in ("identity_match", "supplier_id", "requires_clarification", "missing_documents",
                                            "on_time_pct", "tender_review", "lines", "net_paise", "gst_paise",
                                            "gross_paise", "budget_check", "complete", "score_meanings")}}
                       for row in agents_block.get("agents") or []],
            "execution": agents_block.get("execution")}
