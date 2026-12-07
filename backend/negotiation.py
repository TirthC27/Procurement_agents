"""Link Procure OS negotiations to tender submissions as revised quotations.

A negotiation with a registered supplier on a tender is attached to that supplier's active submission. When the
supplier establishes a revised or final price (never a tentative, conditional or buyer-proposed one), a new linked
submission version is created. Its commercial terms are re-evaluated with the existing policy engine; the original
quotation's identity, product and tender-clause evidence is reused when it is still valid. Nothing is awarded here:
the revised version competes in the normal comparison and uses the existing final award approval.
"""
import copy
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import financial
from demo_data import POLICY
from demo_messages import guarded_notice
from demo_models import DemoModels, ModelFailure
from demo_workflow import compare_quotes, evaluate_quote, money, round_paise
from procurement import active_versions, apply_identity, procurement_tender, record_submission_evaluation, tender_document_state
from tender_evidence import apply_tender_evaluation, policy_passages, tender_evaluation, tender_models


def supplier_submission(db, tender_id, supplier_id):
    """The supplier's active (latest validly evaluated) submission on the tender, or None."""
    if not tender_id or not supplier_id:
        return None
    submissions = list(db.submissions.find({"tender_id": tender_id}))
    versions = active_versions(submissions)
    return next((sub for sub in submissions if sub.get("supplier_id") == supplier_id
                 and (versions.get(sub["bid_id"]) or {}).get("active")), None)


def evaluated_quote(db, bid):
    """(run, quote) of a submission's current evaluation, or (run, None)."""
    run = db.demo_runs.find_one({"_id": bid.get("evaluation_run_id")}) if bid.get("evaluation_run_id") else None
    quotes = ((run or {}).get("decision") or {}).get("quotes") or []
    if not run or run.get("state") != "completed" or not quotes:
        return run, None
    recommended = ((run.get("decision") or {}).get("recommendation") or {}).get("input_id")
    return run, next((row for row in quotes if row["input_id"] == recommended), quotes[0])


def line_skus(quote):
    """SKU selected for each extracted line (None when unmatched), in line order."""
    matches = iter(quote.get("matches") or [])
    return [(next(matches, {}) or {}).get("selected") if line.get("product") else None
            for line in quote["extracted"]["lines"]]


def baseline_for(original, voice_quote):
    """Per voice price line: the submitted net unit price, quantity and GST of the same catalogue SKU."""
    if not original:
        return {}
    original_skus, voice_skus = line_skus(original), line_skus(voice_quote)
    normalized = {row["sku"]: row for row in original.get("lines") or []}
    baseline = {}
    for index, sku in enumerate(voice_skus):
        if sku is None and len(voice_skus) == 1 and len(normalized) == 1:
            sku = next(iter(normalized))
        if sku in normalized:
            position = original_skus.index(sku) if sku in original_skus else 0
            baseline[index] = {"net_unit_paise": normalized[sku]["net_unit_paise"], "quantity": normalized[sku]["quantity"],
                               "net_paise": normalized[sku].get("net_paise"), "gross_paise": normalized[sku].get("gross_paise"),
                               "unit": normalized[sku].get("unit"),
                               "gst_pct": original["extracted"]["lines"][position].get("gst_pct"),
                               "reference": original["extracted"].get("reference"), "sku": sku}
    return baseline


def revision_terms(original, voice_quote, prices, negotiation_id):
    """Supplier-established terms that change the original quotation, or None if no binding price was stated."""
    original_skus, voice_skus = line_skus(original), line_skus(voice_quote)
    lines = []
    for index, price in enumerate(prices):
        if price.get("negotiated_inr") is None:
            continue
        sku = voice_skus[index] if index < len(voice_skus) else None
        if sku is None and len(prices) == 1 and len(original_skus) == 1:
            sku = original_skus[0]
        if sku not in original_skus:
            continue
        spoken = voice_quote["extracted"]["lines"][index]
        lines.append({"line": original_skus.index(sku), "sku": sku, "unit_price_inr": price["negotiated_inr"],
                      "price_includes_gst": price.get("negotiated_tax_included"), "gst_pct": spoken.get("gst_pct"),
                      "quantity": spoken.get("quantity"), "unit": spoken.get("unit"),
                      "evidence": price.get("negotiated_evidence"), "offer_type": price.get("negotiated_offer_type")})
    if not lines:
        return None
    extracted = voice_quote["extracted"]
    return {"lines": lines, "delivery_days": extracted.get("delivery_days"), "payment_days": extracted.get("payment_days"),
            "commitments": list(extracted.get("evidence") or []), "negotiation_id": negotiation_id}


def revised_extraction(original, terms, revision_number):
    extracted = copy.deepcopy(original["extracted"])
    for term in terms["lines"]:
        line = extracted["lines"][term["line"]]
        line["unit_price_inr"] = term["unit_price_inr"]
        line["price_includes_gst"] = term["price_includes_gst"]
        if term.get("gst_pct") is not None:
            line["gst_pct"] = term["gst_pct"]
        if term.get("quantity") is not None:
            line["quantity"], line["unit"] = term["quantity"], term.get("unit") or line["unit"]
    for field in ("delivery_days", "payment_days"):
        if terms.get(field) is not None:
            extracted[field] = terms[field]
    extracted["total_inr"] = None  # derived from the revised lines; no new printed total exists
    extracted["reference"] = f"{original['extracted'].get('reference') or 'QUOTE'}-NEG{revision_number}"
    extracted["evidence"] = list(dict.fromkeys([*(original["extracted"].get("evidence") or []),
                                                *(term["evidence"] for term in terms["lines"] if term.get("evidence")),
                                                *terms.get("commitments", [])]))[:24]
    return extracted


def _quantities(quote):
    totals = {}
    for line in quote.get("lines") or []:
        totals[line["sku"]] = totals.get(line["sku"], 0) + money(line["quantity"])
    return totals


def savings(original, revised):
    """Savings of a revised quotation against the original, from the shared financial engine.

    Only comparable when both quotations cover the same SKUs and quantities. A price increase is reported with
    direction "increase" and negative savings, never as a saving.
    """
    if original.get("gross_paise") is None or revised.get("gross_paise") is None:
        return {"original_gross_paise": original.get("gross_paise"), "revised_gross_paise": revised.get("gross_paise"),
                "savings_status": "not_comparable", "savings_reason": "One of the quotations has no computed total."}
    same_items = _quantities(original) == _quantities(revised)
    quantity = Decimal(1) if same_items else None
    result = financial.negotiation_savings(
        {"net_paise": original["net_paise"], "gross_paise": original["gross_paise"], "quantity": Decimal(1)},
        {"net_paise": revised["net_paise"], "gross_paise": revised["gross_paise"], "quantity": quantity})
    summary = {"original_gross_paise": original["gross_paise"], "original_net_paise": original["net_paise"],
               "revised_gross_paise": revised["gross_paise"], "revised_net_paise": revised["net_paise"]}
    if result["status"] != "computed":
        reason = ("The revised quotation covers different products or quantities."
                  if not same_items else result["reason"])
        return {**summary, "savings_status": "not_comparable", "savings_reason": reason}
    return {**summary, "savings_net_paise": result["savings_net_paise"], "savings_gross_paise": result["savings_gross_paise"],
            "reduction_pct": result["reduction_pct"], "direction": result["direction"], "savings_status": "computed"}


def create_revision(db, voice_run_id, voice_quote, prices):
    """Create the linked revised quotation for a negotiation and evaluate it in the current worker thread."""
    run = db.demo_runs.find_one({"_id": voice_run_id})
    voice = (run or {}).get("voice") or {}
    original_bid = db.submissions.find_one({"bid_id": voice.get("submission")}) if voice.get("submission") else None
    if not original_bid:
        return {"status": "not_linked", "reason": "The supplier has no submission on this tender."}
    if original_bid.get("award"):
        return {"status": "not_created", "reason": "The supplier's submission is already awarded."}
    tender = db.tenders.find_one({"tender_id": original_bid["tender_id"]}) or {}
    if tender.get("award") or tender.get("stage") == "awarded":
        return {"status": "not_created", "reason": "The tender is already awarded."}
    _, original = evaluated_quote(db, original_bid)
    if not original:
        return {"status": "not_created", "reason": "The original quotation has no completed evaluation to revise."}
    terms = revision_terms(original, voice_quote, prices, voice_run_id)
    if terms is None:
        return {"status": "not_created",
                "reason": "No supplier-established revised or final price was found; tentative, conditional and "
                          "buyer-proposed prices are not treated as commitments."}
    chain = original_bid.get("revision_root") or original_bid["bid_id"]
    number = db.submissions.count_documents({"revision_root": chain}) + 1
    bid_id = f"bid-{uuid4().hex}"
    record = {key: original_bid[key] for key in ("bidder_name", "bidder_contact", "bidder_phone", "bidder_email",
                                                   "company_name", "language") if key in original_bid}
    record.update(bid_id=bid_id, tender_id=original_bid["tender_id"], supplier_id=original_bid.get("supplier_id"),
                  bid_amount=0, submitted_at=datetime.utcnow(), current_stage=0, attachments=[], stage_history=[],
                  revision_of=original_bid["bid_id"], revision_root=chain, revision_number=number,
                  negotiation_id=voice_run_id, revision_terms=terms,
                  negotiation={"negotiation_id": voice_run_id, "original_submission": original_bid["bid_id"],
                               "original_reference": original["extracted"].get("reference"), "state": "evaluating"})
    db.submissions.insert_one(record)
    import agent
    agent.record_event(db, record["tender_id"], "revision_received",
                       f"Negotiated quotation revision {number} received from Procure OS; the original quotation is kept.",
                       actor_type="supplier", actor=f"{record.get('bidder_name') or 'Supplier'} (Procure OS negotiation)",
                       bid=record, result="received",
                       evidence={"original_submission": original_bid["bid_id"], "negotiation_id": voice_run_id,
                                 "original_reference": original["extracted"].get("reference"),
                                 "terms": [{k: line.get(k) for k in ("sku", "unit_price_inr", "price_includes_gst", "gst_pct",
                                                                    "quantity", "unit", "offer_type", "evidence")}
                                           for line in terms["lines"]],
                                 "delivery_days": terms.get("delivery_days"), "payment_days": terms.get("payment_days")},
                       key=f"{bid_id}:received")
    run_id = start_revision_evaluation(db, record, inline=True)
    revised = db.submissions.find_one({"bid_id": bid_id}) or {}
    return {"status": "created", "submission_id": bid_id, "run_id": run_id, "revision_number": number,
            "original_submission": original_bid["bid_id"], "evaluation_status": (revised.get("evaluation") or {}).get("status"),
            **(revised.get("negotiation") or {})}


def create_revision_from_terms(db, negotiation_id, submission_id, terms, *, source="validated voice negotiation"):
    """Create the revised quotation from supplier-confirmed terms of a validated negotiation (idempotent).

    `terms` = {"lines": [{sku, unit_price_inr, price_includes_gst, gst_pct, quantity, unit, evidence, offer_type}],
    "delivery_days", "payment_days", "commitments", "negotiation_id"}. The original quotation is kept; the revision is
    evaluated by the same agents (unchanged results are reused) and competes in the normal ranking.
    """
    existing = db.submissions.find_one({"negotiation_id": negotiation_id})
    if existing:
        return {"status": "exists", "submission_id": existing["bid_id"], "run_id": existing.get("evaluation_run_id"),
                "revision_number": existing.get("revision_number"),
                "evaluation_status": (existing.get("evaluation") or {}).get("status")}
    original_bid = db.submissions.find_one({"bid_id": submission_id}) if submission_id else None
    if not original_bid:
        return {"status": "not_linked", "reason": "The supplier has no submission on this tender."}
    if original_bid.get("award"):
        return {"status": "not_created", "reason": "The supplier's submission is already awarded."}
    tender = db.tenders.find_one({"tender_id": original_bid["tender_id"]}) or {}
    if tender.get("award") or tender.get("stage") == "awarded":
        return {"status": "not_created", "reason": "The tender is already awarded."}
    _, original = evaluated_quote(db, original_bid)
    if not original:
        return {"status": "not_created", "reason": "The original quotation has no completed evaluation to revise."}
    skus = line_skus(original)
    lines = []
    from demo_data import PRODUCT_BY_ID
    from demo_workflow import unit_factor
    for term in terms["lines"]:
        if term["sku"] not in skus:
            return {"status": "not_created", "reason": f"{term['sku']} is not a line of the original quotation."}
        index = skus.index(term["sku"])
        quoted = original["extracted"]["lines"][index]
        same_quantity = (quoted.get("unit") and quoted.get("quantity") is not None and term.get("quantity") is not None
                         and unit_factor(quoted["unit"], PRODUCT_BY_ID[term["sku"]]["unit"]) == 1
                         and money(quoted["quantity"]) == money(term["quantity"]))
        if same_quantity:
            # Unchanged quantity in the same unit: keep the supplier's own wording, so only prices change and the
            # Technical Agent's result for this quotation stays valid.
            term = {**term, "quantity": None, "unit": None}
        lines.append({**term, "line": index})
    terms = {**terms, "lines": lines, "negotiation_id": negotiation_id}
    chain = original_bid.get("revision_root") or original_bid["bid_id"]
    number = db.submissions.count_documents({"revision_root": chain}) + 1
    bid_id = f"bid-{uuid4().hex}"
    record = {key: original_bid[key] for key in ("bidder_name", "bidder_contact", "bidder_phone", "bidder_email",
                                                   "company_name", "language") if key in original_bid}
    record.update(bid_id=bid_id, tender_id=original_bid["tender_id"], supplier_id=original_bid.get("supplier_id"),
                  bid_amount=0, submitted_at=datetime.utcnow(), current_stage=0, attachments=[], stage_history=[],
                  revision_of=original_bid["bid_id"], revision_root=chain, revision_number=number,
                  negotiation_id=negotiation_id, revision_terms=terms, revision_source=source,
                  negotiation={"negotiation_id": negotiation_id, "original_submission": original_bid["bid_id"],
                               "original_reference": original["extracted"].get("reference"), "state": "evaluating"})
    try:
        db.submissions.insert_one(record)
    except Exception as error:  # a concurrent duplicate completion event lost the race
        existing = db.submissions.find_one({"negotiation_id": negotiation_id})
        if existing:
            return {"status": "exists", "submission_id": existing["bid_id"], "revision_number": existing.get("revision_number")}
        raise error
    import agent
    agent.record_event(db, record["tender_id"], "revision_received",
                       f"Negotiated quotation revision {number} received from a {source}; the original quotation is kept.",
                       actor_type="supplier", actor=f"{record.get('bidder_name') or 'Supplier'} ({source})",
                       bid=record, result="received",
                       evidence={"original_submission": original_bid["bid_id"], "negotiation_id": negotiation_id,
                                 "original_reference": original["extracted"].get("reference"),
                                 "terms": [{k: line.get(k) for k in ("sku", "unit_price_inr", "price_includes_gst", "gst_pct",
                                                                    "quantity", "unit", "offer_type", "evidence")}
                                           for line in lines],
                                 "delivery_days": terms.get("delivery_days"), "payment_days": terms.get("payment_days")},
                       key=f"{bid_id}:received")
    run_id = start_revision_evaluation(db, record, inline=True)
    revised = db.submissions.find_one({"bid_id": bid_id}) or {}
    return {"status": "created", "submission_id": bid_id, "run_id": run_id, "revision_number": number,
            "original_submission": original_bid["bid_id"], "evaluation_status": (revised.get("evaluation") or {}).get("status"),
            **(revised.get("negotiation") or {})}


def start_revision_evaluation(db, bid, inline=False):
    """Queue (or run) a revised quotation's evaluation. Also used by "Re-run/Resume evaluation" on a revision."""
    from routes.demo import enqueue, now, worker_instance

    tender_doc = db.tenders.find_one({"tender_id": bid["tender_id"]})
    snapshot, _ = tender_document_state(db, tender_doc)
    run_id = uuid4().hex
    db.demo_runs.insert_one({
        "_id": run_id, "scenario": "negotiated-revision", "state": "queued", "simulated": True, "created_at": now(),
        "worker_instance": worker_instance, "trace": [], "outbox": [],
        "sources": [{"id": "Q1", "format": "negotiation", "language": bid.get("language") or "en",
                     "name": f"Negotiated revision {bid.get('revision_number')} of {bid['revision_of']}"}],
        "linked_tender": bid["tender_id"], "tender_snapshot": snapshot, "tender_spec": procurement_tender(tender_doc, db),
        "submission": bid["bid_id"], "supplier_id": bid.get("supplier_id"), "submission_attachments": [],
        "revision": {"original_submission": bid["revision_of"], "negotiation_id": bid.get("negotiation_id"),
                     "revision_number": bid.get("revision_number")},
    })
    db.submissions.update_one({"_id": bid["_id"]}, {"$set": {
        "evaluation_run_id": run_id, "evaluation_state": "queued", "evaluation": {"state": "queued", "run_id": run_id},
    }, "$unset": {"evaluation_error": "", "evaluation_score": "", **({} if bid.get("award") else {"pricing": ""})}})
    if inline:
        evaluate_revision(db, run_id)
    else:
        enqueue(evaluate_revision, db, run_id)
    return run_id


def evaluate_revision(db, run_id):
    from routes.demo import catalogue, explain, now, stage_cache, trace_writer

    collection = db.demo_runs
    run = collection.find_one({"_id": run_id})
    trace = trace_writer(collection, run_id)
    cache = stage_cache(db)
    models = DemoModels(trace, cache=cache)
    collection.update_one({"_id": run_id}, {"$set": {"state": "running"}})
    bid = db.submissions.find_one({"bid_id": run["submission"]})
    try:
        original_bid = db.submissions.find_one({"bid_id": bid["revision_of"]})
        original_run, original = evaluated_quote(db, original_bid or {})
        if not original:
            raise ModelFailure("The original quotation no longer has a completed evaluation to revise.")
        terms = bid["revision_terms"]
        extracted = revised_extraction(original, terms, bid.get("revision_number") or 1)
        trace({"stage": "Q1 · apply negotiated terms", "provider": "Deterministic", "model": None, "status": "completed",
               "output": {"original_submission": original_bid["bid_id"], "original_run": original_run["_id"],
                          "negotiation_id": terms.get("negotiation_id"), "terms": terms["lines"],
                          "delivery_days": extracted["delivery_days"], "payment_days": extracted["payment_days"]}})
        tender = run["tender_spec"]
        vectors = {}

        def get_catalogue():
            if "value" not in vectors:
                vectors["value"] = catalogue(models)
            return vectors["value"]

        snapshot = run.get("tender_snapshot") or []
        evidence_models = tender_models(trace, cache=cache) if snapshot else None

        def review():
            prior = original.get("tender_evidence")
            reusable = (prior is not None and not prior.get("provider_failure")
                        and original_run.get("tender_snapshot") == snapshot
                        and extracted["delivery_days"] == original["extracted"].get("delivery_days"))
            if reusable:
                evidence = copy.deepcopy(prior)
                trace({"stage": "Reuse tender evidence", "provider": "Deterministic", "model": None, "status": "completed",
                       "output": {"from_run": original_run["_id"], "findings": len(evidence.get("findings", [])),
                                  "reason": "Only prices changed; identity, product and clause evidence still apply."}})
                return evidence
            clauses = policy_passages(db, evidence_models, snapshot)
            bid_text = (original.get("source_text") or "") + "\n\nNegotiated supplier commitments:\n" + "\n".join(
                terms.get("commitments") or [])
            return tender_evaluation(evidence_models, clauses, bid_text, extracted["delivery_days"])

        # The revision reuses the original quotation's source fingerprint for the RFI Agent's clause review: with
        # the same tender snapshot and delivery period, the RFI input is unchanged and its stored result is reused.
        from procurement_agents import AgentResultStore
        results = getattr(db, "agent_results", None)
        agent_context = {
            "submission": bid, "tender_review": review if snapshot else None,
            "review_key": {"snapshot": list(snapshot), "fingerprint": original.get("fingerprint"),
                           "delivery_days": extracted["delivery_days"],
                           "reasoning": [getattr(evidence_models, "groq_model", None),
                                         getattr(evidence_models, "reasoning_model", None)],
                           "supplied": False} if snapshot else None,
            "quotation_id": f"{run_id}:Q1", "store": AgentResultStore(results, run_id) if results is not None else None,
            "revision": {"number": bid.get("revision_number"), "of": original_bid["bid_id"],
                         "negotiation": terms.get("negotiation_id")},
        }
        quote = evaluate_quote(extracted, tender, models, get_catalogue, "Q1", derive_total=True,
                               agent_context=agent_context)
        quote.update(input_id="Q1", language=bid.get("language") or "en", format="negotiation",
                     ungrounded_fields=[], source_text=original.get("source_text"), document=original.get("document"),
                     page_refs=original.get("page_refs"), fingerprint=f"negotiation:{terms.get('negotiation_id')}",
                     revision_of=original_bid["bid_id"])
        trace({"stage": "Q1 · apply policy", "provider": "Deterministic", "model": POLICY["id"], "status": "completed",
               "output": {"flags": quote["flags"], "checks": quote["checks"], "gross_paise": quote["gross_paise"]}})
        decision = compare_quotes([quote], tender)
        decision["failed_inputs"] = []
        decision["explanation"] = explain(models, decision)
        outbox = [guarded_notice(models, quote, quote["status"])] if quote["status"] != "awaiting_provider" else []
        summary = {**savings(original, quote), "negotiation_id": terms.get("negotiation_id"),
                   "original_submission": original_bid["bid_id"],
                   "original_reference": original["extracted"].get("reference"),
                   "revised_reference": extracted["reference"], "evaluation_status": quote["status"],
                   "run_id": run_id, "state": "evaluated"}
        collection.update_one({"_id": run_id}, {"$set": {"state": "completed", "decision": decision, "outbox": outbox,
                                                         "finished_at": now(), "revision.summary": summary}})
        db.submissions.update_one({"bid_id": bid["bid_id"]}, {"$set": {"negotiation": summary}})
    except (ModelFailure, ValueError, KeyError, TypeError) as error:
        collection.update_one({"_id": run_id}, {"$set": {"state": "failed", "finished_at": now(),
                                                         "error": str(error) if isinstance(error, (ModelFailure, ValueError))
                                                         else "The revised quotation could not be evaluated."}})
    finally:
        record_submission_evaluation(db, collection.find_one({"_id": run_id}))
