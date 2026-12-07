"""Autonomous procurement agent (Agent Mode) and the shared procurement activity log.

A tender is in Agent Mode when `tender.procurement_mode == "agent"`. The agent runs in a backend supervisor thread,
never in the browser. For every active, fully evaluated quotation it checks the stored evaluation of the single
evaluation engine (`routes.demo.evaluate_run`, `negotiation.evaluate_revision`) against the tender's *current*
policy state and performs the same backend stage transitions a reviewer performs in Manual Mode:

    supplier validation -> RFI (stage 3) -> technical (stage 4) -> financial checks -> pricing (stage 5)
    -> final review -> recommendation -> "Awaiting Final Human Approval"

It never awards, never issues a simulated purchase order and never moves a quotation to stage 6. Those happen only
through the existing human approval (`POST /demo-api/runs/<id>/review`).

Reliability:
* every write is conditional on the state it was derived from (stage, evaluation ID, absence of an award);
* every activity event has an idempotency key with a unique index, so a repeated or concurrent tick adds nothing;
* a per-tender lease in MongoDB stops two processes from working on one tender at once;
* the tick derives everything from MongoDB, so a restart simply runs it again (resumable);
* a changed or superseded quotation invalidates the preparation that was based on it.
"""
import atexit
import hashlib
import json
import logging
import os
import sys
import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from demo_data import SUPPLIER_BY_ID

AGENT = "BidTrust Agent"
MODES = ("agent", "manual")
SWEEP_SECONDS = float(os.getenv("AGENT_SWEEP_SECONDS", "10"))
LEASE_SECONDS = 120
BLOCKING = ("hold", "clarify", "provider")
BUDGET_CODES = {"budget_ceiling", "budget_ceiling_unresolved"}
STAGE_LABEL = {0: "RFI", 1: "RFI", 2: "RFI", 3: "Technical", 4: "Financial", 5: "Final review", 6: "Awarded"}

log = logging.getLogger("bidtrust.agent")
_wake = threading.Event()
_stop = threading.Event()
_start_lock = threading.Lock()
_indexes = set()
_supervisor = {"thread": None}
_owner = f"{uuid4().hex[:12]}"


def now():
    return datetime.now(timezone.utc).isoformat()


def mode_of(tender):
    """Agent Mode only when explicitly stored. Tenders created before Agent Mode existed stay in Manual Mode."""
    value = tender.get("procurement_mode") if isinstance(tender, dict) else None
    return value if value in MODES else "manual"


def is_agent(tender):
    return mode_of(tender) == "agent"


def wake():
    """Ask the supervisor to run now (after an evaluation, a mode switch or a budget change)."""
    _wake.set()


# ------------------------------------------------------------------ activity log

def _ensure_indexes(db):
    key = id(db)
    if key in _indexes:
        return
    try:
        db.procurement_events.create_index("key", unique=True, sparse=True, name="event_idempotency")
        db.procurement_events.create_index([("tender_id", 1), ("at", 1)], name="tender_timeline")
        _indexes.add(key)
    except (PyMongoError, TypeError):
        pass


def record_event(db, tender_id, kind, summary, *, actor_type, actor, bid=None, result=None, reasons=None,
                 evidence=None, key=None, evaluation_id=None):
    """Append one activity event. With `key`, the event is written at most once. Never raises."""
    try:
        _ensure_indexes(db)
        supplier = SUPPLIER_BY_ID.get((bid or {}).get("supplier_id"))
        event = {"tender_id": tender_id, "type": kind, "summary": summary, "actor_type": actor_type, "actor": actor,
                 "at": now(), "result": result, "reasons": list(reasons or []), "evidence": evidence or {},
                 "bid_id": (bid or {}).get("bid_id"), "supplier_id": (bid or {}).get("supplier_id"),
                 "supplier_name": (supplier or {}).get("name") or (bid or {}).get("bidder_name"),
                 "evaluation_id": evaluation_id}
        if key:
            event["key"] = key
        db.procurement_events.insert_one(event)
        return True
    except DuplicateKeyError:
        return False
    except Exception:  # the activity log must never break a procurement action
        log.exception("Activity event could not be recorded.")
        return False


def timeline(db, tender_id, limit=500):
    rows = list(db.procurement_events.find({"tender_id": tender_id}, {"_id": 0}).sort([("at", 1)]).limit(limit))
    return rows


# ------------------------------------------------------------------ policy gates

def _blocking_flags(evaluation):
    return [flag for flag in evaluation.get("flags") or [] if flag.get("level") in BLOCKING]


def _gate(name, label, passed, reasons, evidence):
    return {"stage": name, "label": label, "passed": bool(passed), "reasons": [r for r in reasons if r], "evidence": evidence}


def stage_gates(sub, budget, snapshot, version):
    """Ordered stage gates for one submission, derived only from its stored evaluation and the tender's current state.

    Uses the deterministic section results written by `procurement.evaluation_sections` and re-checks the current
    mandatory budget (`current_budget_block`), the active quotation version and the tender evidence snapshot.
    """
    from procurement import current_budget_block

    evaluation = sub.get("evaluation") or {}
    quotation = evaluation.get("quotation") or {}
    flags = _blocking_flags(evaluation)
    messages = lambda codes: [f["message"] for f in flags if f.get("code") in codes]

    verification = (evaluation.get("verification") or {}).get("items") or []
    failed = [row["check"] for row in verification if not row.get("passed")]
    validation_reasons = list(failed)
    if not version.get("active"):
        validation_reasons.append(f"This is not the supplier's active quotation version ({version.get('category')}).")
    if evaluation.get("status") == "awaiting_provider":
        validation_reasons.append("A model provider failed during evaluation; resume the evaluation to continue.")
    if sub.get("supplier_id") not in SUPPLIER_BY_ID:
        validation_reasons.append("The bidder is not in the supplier register.")
    gates = [_gate("validation", "Supplier validation", verification and not validation_reasons,
                   validation_reasons + messages({"supplier_reference", "supplier_eligibility", "supplier_identity",
                                                  "duplicate_quote"}),
                   {"checks": verification, "active_version": version.get("active"), "version": version.get("version"),
                    "versions": version.get("versions"), "supplier_id": sub.get("supplier_id")})]

    eligibility = (evaluation.get("eligibility") or {}).get("items") or []
    unmet = [row["requirement"] for row in eligibility if not row.get("met")]
    gates.append(_gate("rfi", "RFI evaluation", eligibility and not unmet,
                       unmet + messages({"historical_delivery", "mandatory_documents"}), {"requirements": eligibility}))

    technical = evaluation.get("technical") or {}
    specs = [spec for row in technical.get("skus") or [] for spec in row.get("specs") or []]
    checklist = technical.get("checklist") or []
    unmet = ([f"{spec['spec']}: required {spec.get('required')}" for spec in specs if not spec.get("met")]
             + [row["requirement"] for row in checklist if not row.get("met")])
    if technical.get("score") is None:
        unmet.append(technical.get("reasoning") or "The technical assessment is incomplete.")
    gates.append(_gate("technical", "Technical evaluation", technical.get("score") is not None and not unmet,
                       unmet + messages({"product_ambiguity", "incompatible_substitution", "required_quantity",
                                         "delivery_deadline", "unit_mismatch", "tender_items_missing"}),
                       {"skus": technical.get("skus"), "checklist": checklist, "score": technical.get("score"),
                        "delivery_days": quotation.get("delivery_days")}))

    financial = evaluation.get("financial") or {}
    checklist = financial.get("checklist") or []
    unmet = [row["requirement"] for row in checklist if not row.get("met")]
    block = current_budget_block(budget, sub)
    if block:
        unmet.append(block["message"])
    for field, text in (("gross_paise", "No computed GST-inclusive total."), ("delivery_days", "No stated delivery period."),
                        ("payment_days", "No stated payment terms.")):
        if quotation.get(field) is None:
            unmet.append(text)
    gates.append(_gate("financial", "Financial evaluation", financial.get("score") is not None and not unmet,
                       unmet + messages({"payment_terms", "quote_arithmetic", "historical_price", "line_values",
                                         "missing_total_inr", "commercial_terms"}),
                       {"checklist": checklist, "net_paise": quotation.get("net_paise"),
                        "gst_paise": quotation.get("gst_paise"), "gross_paise": quotation.get("gross_paise"),
                        "charges": quotation.get("charges") or [], "freight_included": quotation.get("freight_included"),
                        "payment_days": quotation.get("payment_days"), "budget_status": (budget or {}).get("status"),
                        "budget_ceiling": (budget or {}).get("ceiling"), "budget_block": block}))

    legal = (evaluation.get("legal") or {}).get("items") or []
    unmet = [row["requirement"] for row in legal if not row.get("met")]
    evidence = evaluation.get("tender_evidence") or {}
    if snapshot and evidence.get("document_ids") != snapshot:
        unmet.append("The tender document changed after this evaluation; it must be re-evaluated.")
    if evaluation.get("status") != "eligible":
        unmet.append(f"The evaluation status is {evaluation.get('status') or 'unknown'}, not eligible.")
    unmet += [f["message"] for f in flags]
    gates.append(_gate("final_review", "Final review", legal and not unmet, list(dict.fromkeys(unmet)),
                       {"requirements": legal, "status": evaluation.get("status"),
                        "tender_evidence_findings": len(evidence.get("findings") or []),
                        "explanation": evaluation.get("explanation")}))
    return _agent_gates(gates, evaluation)


GATE_AGENT = {"validation": "supplier_validation", "rfi": "rfi", "technical": "technical", "financial": "financial"}


def _agent_gates(gates, evaluation):
    """Each stage also requires its specialized agent's result for exactly this quotation.

    Evaluations recorded before the multi-agent engine have no `agents` block and keep the section-based gates.
    A missing, failed, stale (other quotation) or non-passing agent result blocks its stage.
    """
    block = evaluation.get("agents") or {}
    if not block.get("agents"):
        return gates
    rows = {row.get("agent"): row for row in block["agents"]}
    quotation_id = (evaluation.get("quotation") or {}).get("quotation_id")
    for gate in gates:
        name = GATE_AGENT.get(gate["stage"])
        if not name:
            continue
        row = rows.get(name)
        reason = None
        if row is None or row.get("status") != "completed":
            reason = f"The {name.replace('_', ' ')} agent has no completed result for this quotation."
        elif quotation_id and row.get("quotation_id") and row["quotation_id"] != quotation_id:
            reason = f"The {row.get('label')} result belongs to another quotation version; it is stale."
        elif row.get("decision") != "passed":
            details = [flag["message"] for flag in row.get("flags") or [] if flag.get("level") in BLOCKING]
            reason = f"{row.get('label')} decision: {str(row.get('decision')).replace('_', ' ')}" + (
                f" ({'; '.join(details[:2])})" if details else "")
        if reason:
            gate["passed"] = False
            gate["reasons"] = list(dict.fromkeys([*gate["reasons"], reason]))
        if row:
            gate["evidence"]["agent"] = {key: row.get(key) for key in (
                "agent", "label", "decision", "reused", "reused_from", "started_at", "finished_at", "duration_ms",
                "models", "quotation_id", "findings")}
    return gates


# ------------------------------------------------------------------ transitions

def _stage(sub):
    stage = sub.get("current_stage", 0)
    return stage if type(stage) is int else 0


def _move(db, sub, to_stage, action, evaluation_id):
    """Conditional stage move by the agent. Returns the new submission or None when the stage changed meanwhile."""
    old = _stage(sub)
    entry = {"from": old, "to": to_stage, "by": AGENT, "actor_type": "agent", "at": now(), "action": action,
             "evaluation_id": evaluation_id}
    return db.submissions.find_one_and_update(
        {"_id": sub["_id"], "current_stage": sub.get("current_stage", {"$exists": False}), "award": {"$exists": False},
         "evaluation.evaluation_id": evaluation_id},
        {"$set": {"current_stage": to_stage}, "$push": {"stage_history": entry}}, return_document=ReturnDocument.AFTER)


def _invalidate(db, tender_id, sub, reason, key):
    """Archive pricing and return a prepared quotation to RFI. Records are kept in `pricing_history`/`stage_history`."""
    stage, pricing = _stage(sub), sub.get("pricing")
    if sub.get("award") or (stage <= 2 and not pricing):
        return sub
    update = {"$push": {}, "$set": {}}
    if pricing:
        update["$push"]["pricing_history"] = {**pricing, "invalidated_at": now(), "invalidated_by": AGENT,
                                              "invalidated_reason": reason}
        update["$unset"] = {"pricing": ""}
    if stage > 2:
        update["$set"]["current_stage"] = 2
        update["$push"]["stage_history"] = {"from": stage, "to": 2, "by": AGENT, "actor_type": "agent", "at": now(),
                                            "action": "preparation invalidated", "reason": reason}
    update = {op: value for op, value in update.items() if value}
    query = {"_id": sub["_id"], "award": {"$exists": False}, "current_stage": sub.get("current_stage", {"$exists": False})}
    updated = db.submissions.find_one_and_update(query, update, return_document=ReturnDocument.AFTER)
    if updated is not None:
        record_event(db, tender_id, "preparation_invalidated", f"Stale preparation invalidated: {reason}",
                     actor_type="agent", actor=AGENT, bid=sub, result="invalidated", reasons=[reason],
                     evidence={"from_stage": stage, "to_stage": min(stage, 2),
                               "archived_pricing": (pricing or {}).get("pricing_id")}, key=key)
    return updated or sub


def _finalize_pricing(db, tender_id, sub, evaluation_id):
    from procurement import pricing_record

    pricing = pricing_record(sub, sub["evaluation"], AGENT, "agent")
    updated = db.submissions.find_one_and_update(
        {"_id": sub["_id"], "award": {"$exists": False}, "evaluation.evaluation_id": evaluation_id,
         "$or": [{"pricing": {"$exists": False}}, {"pricing.evaluation_id": {"$ne": evaluation_id}}]},
        {"$set": {"pricing": pricing}}, return_document=ReturnDocument.AFTER)
    return updated, pricing


def _internal_spend_check(db):
    """Background re-evaluation follows the administrator pause switch and the daily inference budget."""
    from spend_guard import limits, settings
    if settings(db).get("paused"):
        return "Hosted inference is paused by an administrator."
    since = datetime.now(timezone.utc) - timedelta(days=1)
    if db.inference_usage.count_documents({"at": {"$gte": since}}) >= limits()["daily_total"]:
        return "The daily inference budget is exhausted."
    db.inference_usage.insert_one({"client": "bidtrust-agent", "kind": "agent-reevaluation", "at": datetime.now(timezone.utc)})
    return None


def _reevaluate_for_budget(db, tender_id, sub, budget):
    """A stored evaluation held only by a budget state that has since been resolved is re-run once by the engine."""
    from procurement import current_budget_block
    from routes.demo import start_submission_evaluation

    evaluation = sub.get("evaluation") or {}
    flags = _blocking_flags(evaluation)
    if not flags or any(flag.get("code") not in BUDGET_CODES for flag in flags):
        return False
    if (budget or {}).get("status") not in ("confirmed", "none") or current_budget_block(budget, sub):
        return False
    key = f"{sub['bid_id']}:{evaluation.get('evaluation_id')}:reevaluate-budget"
    if db.procurement_events.find_one({"key": key}, {"_id": 1}):
        return False
    refused = _internal_spend_check(db)
    if refused:
        record_event(db, tender_id, "agent_paused", f"Re-evaluation after the budget change was not started: {refused}",
                     actor_type="agent", actor=AGENT, bid=sub, result="paused", reasons=[refused],
                     key=f"{key}:refused:{datetime.now(timezone.utc):%Y%m%d%H}")
        return False
    if not record_event(db, tender_id, "reevaluation_requested",
                        "The mandatory budget is now resolved; re-evaluating the quotation with the same engine.",
                        actor_type="agent", actor=AGENT, bid=sub, result="requested",
                        reasons=[flag["message"] for flag in flags],
                        evidence={"budget_status": budget.get("status"), "ceiling": budget.get("ceiling")},
                        key=key, evaluation_id=evaluation.get("evaluation_id")):
        return False
    try:
        start_submission_evaluation(db, sub["bid_id"])
        return True
    except ValueError as error:
        record_event(db, tender_id, "agent_error", f"Re-evaluation could not start: {error}", actor_type="agent",
                     actor=AGENT, bid=sub, result="error", key=f"{key}:error")
        return False


def _gate_summary(gates):
    return [{"stage": gate["stage"], "label": gate["label"], "passed": gate["passed"], "reasons": gate["reasons"][:6]}
            for gate in gates]


def progress_submission(db, tender, sub, budget, snapshot, version):
    """Advance one active quotation through every stage it passes. Returns the (possibly updated) submission."""
    tender_id = tender["tender_id"]
    bid_id = sub["bid_id"]
    evaluation = sub.get("evaluation") or {}
    eid = evaluation.get("evaluation_id")
    if sub.get("award"):
        return sub
    state = sub.get("evaluation_state")
    if state in ("queued", "running"):
        return sub
    if state == "failed" or not eid:
        if _stage(sub) > 2 or sub.get("pricing"):
            sub = _invalidate(db, tender_id, sub, "The latest evaluation of this quotation failed.",
                              f"{bid_id}:{sub.get('evaluation_run_id')}:invalidate-failed")
        record_event(db, tender_id, "quotation_held", "Evaluation failed; the quotation cannot progress.",
                     actor_type="agent", actor=AGENT, bid=sub, result="failed",
                     reasons=[sub.get("evaluation_error") or "No completed evaluation."],
                     evidence={"provider_failures": evaluation.get("provider_failures") or [],
                               "resumable": evaluation.get("resumable")},
                     key=f"{bid_id}:{sub.get('evaluation_run_id')}:failed")
        return sub

    gates = stage_gates(sub, budget, snapshot, version)
    previous = sub.get("agent") or {}
    changed = bool(previous.get("evaluation_id")) and previous.get("evaluation_id") != eid
    if not all(gate["passed"] for gate in gates):
        first = next(gate for gate in gates if not gate["passed"])
        provider = evaluation.get("status") == "awaiting_provider"
        if _stage(sub) > 2 or sub.get("pricing"):
            sub = _invalidate(db, tender_id, sub, f"{first['label']} no longer passes: " + "; ".join(first["reasons"][:2]),
                              f"{bid_id}:{eid}:invalidate:{first['stage']}")
        if _reevaluate_for_budget(db, tender_id, sub, budget):
            return sub
        record_event(db, tender_id, "provider_pending" if provider else "quotation_held",
                     (f"Waiting for the model provider at {first['label'].lower()}; not progressed." if provider else
                      f"Held at {first['label'].lower()}; not progressed as an eligible supplier."),
                     actor_type="agent", actor=AGENT, bid=sub, result="provider_pending" if provider else "held",
                     reasons=first["reasons"], evidence={"gates": _gate_summary(gates),
                                                         "evaluation_status": evaluation.get("status"),
                                                         "quotation_total_paise": (evaluation.get("quotation") or {}).get("gross_paise")},
                     key=f"{bid_id}:{eid}:held:{first['stage']}", evaluation_id=eid)
        _set_progress(db, sub, eid, "provider_pending" if provider else "held", first["stage"], first["reasons"][:6])
        return sub

    if changed:
        record_event(db, tender_id, "evaluation_rechecked",
                     "The quotation's evaluation changed; every stage gate was re-checked on the new evaluation.",
                     actor_type="agent", actor=AGENT, bid=sub, result="passed",
                     evidence={"previous_evaluation_id": previous.get("evaluation_id"), "gates": _gate_summary(gates)},
                     key=f"{bid_id}:{eid}:rechecked", evaluation_id=eid)
    by_stage = {gate["stage"]: gate for gate in gates}

    def passed(kind, summary, gate, moved=None, extra=None):
        record_event(db, tender_id, kind, summary, actor_type="agent", actor=AGENT, bid=sub, result="passed",
                     reasons=[], evidence={**gate["evidence"], **({"stage_move": moved} if moved else {}), **(extra or {})},
                     key=f"{bid_id}:{eid}:{kind}", evaluation_id=eid)

    if _stage(sub) <= 2:
        passed("validation_completed", "Supplier validation passed (register, GST, company registration, identity, "
               "duplicate reference, active version).", by_stage["validation"])
        moved = _move(db, sub, 3, "agent: RFI completed", eid)
        if moved is None:
            return sub
        sub = moved
        passed("rfi_completed", "RFI evaluation passed; moved to Technical.", by_stage["rfi"], {"from": "RFI", "to": "Technical"})
    if _stage(sub) == 3:
        moved = _move(db, sub, 4, "agent: technical evaluation completed", eid)
        if moved is None:
            return sub
        sub = moved
        passed("technical_completed", "Technical evaluation passed (catalogue item, quantity, units, delivery limit); "
               "moved to Financial.", by_stage["technical"], {"from": "Technical", "to": "Financial"})
    if _stage(sub) in (4, 5) and (sub.get("pricing") or {}).get("evaluation_id") != eid:
        passed("financial_completed", "Financial evaluation passed (GST arithmetic, charges, payment terms, price "
               "history, mandatory budget).", by_stage["financial"])
        updated, pricing = _finalize_pricing(db, tender_id, sub, eid)
        if updated is None:
            return sub
        sub = updated
        record_event(db, tender_id, "pricing_finalized", "Internal pricing finalized from the evaluated quotation. "
                     "This is not an award and commits no funds.", actor_type="agent", actor=AGENT, bid=sub,
                     result="passed", evidence={key: pricing.get(key) for key in (
                         "pricing_id", "quotation_id", "quote_reference", "net_paise", "gst_paise", "total_paise",
                         "commits_funds", "simulated")}, key=f"{bid_id}:{eid}:pricing_finalized", evaluation_id=eid)
    if _stage(sub) == 4 and (sub.get("pricing") or {}).get("evaluation_id") == eid:
        moved = _move(db, sub, 5, "agent: financial proposal completed", eid)
        if moved is None:
            return sub
        sub = moved
    if _stage(sub) == 5 and (sub.get("pricing") or {}).get("evaluation_id") == eid:
        passed("final_review_completed", "Final review passed (tender clauses, no hold, no open clarification).",
               by_stage["final_review"])
        _set_progress(db, sub, eid, "final_review_complete", "final_review", [])
    return sub


def _set_progress(db, sub, evaluation_id, state, stage, reasons):
    """Persist the agent's per-quotation result; written only when it changes."""
    previous = sub.get("agent") or {}
    if (previous.get("evaluation_id"), previous.get("state"), previous.get("stage"), previous.get("reasons")) == \
            (evaluation_id, state, stage, reasons):
        return
    db.submissions.update_one({"_id": sub["_id"]}, {"$set": {"agent": {
        "evaluation_id": evaluation_id, "state": state, "stage": stage, "reasons": reasons, "at": now()}}})


# ------------------------------------------------------------------ tender tick

def _signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _set_agent_state(db, tender, state, reason=None, recommendation=None, ranking=None):
    current = tender.get("agent") or {}
    value = {"state": state, "reason": reason, "recommendation": recommendation, "ranking": ranking or []}
    if all(current.get(key) == value[key] for key in value):
        return
    db.tenders.update_one({"_id": tender["_id"]}, {"$set": {"agent": {**value, "updated_at": now()}}})


def _acquire(db, tender_id):
    moment = datetime.now(timezone.utc)
    return db.tenders.find_one_and_update(
        {"tender_id": tender_id, "$or": [{"agent_lease": {"$exists": False}}, {"agent_lease.until": {"$lt": moment}},
                                         {"agent_lease.owner": _owner}]},
        {"$set": {"agent_lease": {"owner": _owner, "until": moment + timedelta(seconds=LEASE_SECONDS)}}},
        return_document=ReturnDocument.AFTER)


def _release(db, tender_id):
    db.tenders.update_one({"tender_id": tender_id, "agent_lease.owner": _owner}, {"$unset": {"agent_lease": ""}})


def run_tender(db, tender_id):
    """One idempotent agent pass over a tender. Safe to call repeatedly and from several processes."""
    tender = _acquire(db, tender_id)
    if tender is None:
        return None  # another worker holds the lease; it will see the same state
    try:
        return _tick(db, tender)
    finally:
        _release(db, tender_id)


def _tick(db, tender):
    from procurement import active_versions, current_budget_block, rank_submissions, tender_budget, tender_document_state

    tender_id = tender["tender_id"]
    if not is_agent(tender):
        _set_agent_state(db, tender, "manual")
        return "manual"
    if tender.get("award") or tender.get("stage") == "awarded":
        _set_agent_state(db, tender, "awarded", "The final award was approved by a human reviewer.")
        return "awarded"
    budget = tender_budget(db, tender)
    if budget.get("status") in ("unresolved", "conflict"):
        record_event(db, tender_id, "budget_paused", "Autonomous progression paused: the mandatory budget needs "
                     "confirmation before any quotation can progress.", actor_type="agent", actor=AGENT, result="paused",
                     reasons=[budget.get("reason")], evidence={"status": budget["status"], "entered": budget.get("entered"),
                                                               "extracted": budget.get("extracted")},
                     key=f"{tender_id}:budget-paused:{_signature([budget.get('status'), budget.get('entered'), budget.get('extracted')])}")
        _set_agent_state(db, tender, "paused_budget", budget.get("reason"))
        return "paused_budget"

    snapshot, _ = tender_document_state(db, tender)
    submissions = list(db.submissions.find({"tender_id": tender_id}))
    versions = active_versions(submissions)
    for sub in submissions:
        version = versions.get(sub["bid_id"]) or {}
        if version.get("category") == "superseded" and (_stage(sub) > 2 or sub.get("pricing")):
            _invalidate(db, tender_id, sub, f"Superseded by the newer quotation version {version.get('superseded_by')}.",
                        f"{sub['bid_id']}:superseded-by:{version.get('superseded_by')}")
    for sub in submissions:
        version = versions.get(sub["bid_id"]) or {}
        # Active versions are progressed; a failed version is only reported (it never displaces an active one).
        if version.get("active") or version.get("category") == "failed":
            current = db.tenders.find_one({"_id": tender["_id"]}, {"procurement_mode": 1, "award": 1})
            if not is_agent(current) or current.get("award"):
                return "stopped"
            fresh = db.submissions.find_one({"_id": sub["_id"]}) or sub
            progress_submission(db, tender, fresh, budget, snapshot, version)

    submissions = list(db.submissions.find({"tender_id": tender_id}))
    versions = active_versions(submissions)
    pending = [sub for sub in submissions if sub.get("evaluation_state") in ("queued", "running")]
    ranking = rank_submissions(submissions, budget)
    rows = []
    for sub in submissions:
        if sub["bid_id"] not in ranking:
            continue
        quotation = (sub.get("evaluation") or {}).get("quotation") or {}
        ready = (_stage(sub) == 5 and (sub.get("pricing") or {}).get("evaluation_id")
                 == (sub.get("evaluation") or {}).get("evaluation_id"))
        rows.append({"submission_id": sub["bid_id"], "supplier_id": sub.get("supplier_id"),
                     "supplier_name": SUPPLIER_BY_ID[sub["supplier_id"]]["name"], "reference": quotation.get("reference"),
                     "run_id": sub.get("evaluation_run_id"), "total_paise": quotation.get("gross_paise"),
                     "net_paise": quotation.get("net_paise"), "gst_paise": quotation.get("gst_paise"),
                     "policy_score": ranking[sub["bid_id"]]["policy_score"], "rank": ranking[sub["bid_id"]]["rank"],
                     "components": ranking[sub["bid_id"]]["components"], "prepared": ready,
                     "revision": bool(sub.get("revision_of"))})
    rows.sort(key=lambda row: row["rank"])
    excluded = []
    for sub in submissions:
        version = versions.get(sub["bid_id"]) or {}
        if sub["bid_id"] in ranking:
            continue
        block = current_budget_block(budget, sub)
        excluded.append({"submission_id": sub["bid_id"], "supplier_name": (SUPPLIER_BY_ID.get(sub.get("supplier_id")) or {}).get("name")
                         or sub.get("bidder_name"), "category": version.get("category"),
                         "reasons": ((sub.get("agent") or {}).get("reasons") or ([block["message"]] if block else []))[:3]})
    leader = rows[0] if rows and rows[0]["prepared"] else None
    if rows:
        signature = _signature([[row["submission_id"], row["run_id"], row["total_paise"], row["policy_score"], row["rank"]]
                                for row in rows])
        record_event(db, tender_id, "recommendation_updated",
                     f"Supplier ranking recalculated: {rows[0]['supplier_name']} ranks first with policy score "
                     f"{rows[0]['policy_score']}.", actor_type="agent", actor=AGENT, result="ranked",
                     evidence={"ranking": rows, "excluded": excluded, "budget_status": budget.get("status")},
                     key=f"{tender_id}:ranking:{signature}")
    if pending:
        _set_agent_state(db, tender, "evaluating", f"{len(pending)} quotation evaluation(s) still running.",
                         leader, rows)
        return "evaluating"
    if leader is None:
        state = "preparing" if rows else "no_eligible_quotation"
        _set_agent_state(db, tender, state, "The top-ranked quotation has not completed final review." if rows
                         else "No active quotation passes every stage gate.", None, rows)
        return state
    record_event(db, tender_id, "awaiting_final_approval",
                 f"Awaiting final human approval: {leader['supplier_name']} ({leader['reference']}) is recommended. "
                 "No award, purchase order or payment has been made.", actor_type="agent", actor=AGENT,
                 bid={"bid_id": leader["submission_id"], "supplier_id": leader["supplier_id"]}, result="awaiting_human",
                 evidence={"recommendation": leader, "ranking": rows, "approval_run_id": leader["run_id"]},
                 key=f"{tender_id}:awaiting:{_signature([leader['submission_id'], leader['run_id'], leader['total_paise'], leader['policy_score']])}")
    _set_agent_state(db, tender, "awaiting_final_approval", "Every eligible quotation has completed final review.",
                     leader, rows)
    return "awaiting_final_approval"


# ------------------------------------------------------------------ supervisor

def sweep(db):
    for tender in db.tenders.find({"procurement_mode": "agent", "award": {"$exists": False}}, {"tender_id": 1}):
        try:
            run_tender(db, tender["tender_id"])
        except Exception:
            log.exception("Agent pass failed for %s.", tender.get("tender_id"))


SUPERVISOR_LEASE = "agent-supervisor"


def heartbeat(db, instance):
    """Record that this backend process is alive (used to tell interrupted work from work still running elsewhere)."""
    moment = datetime.now(timezone.utc)
    db.worker_heartbeats.update_one({"_id": instance}, {"$set": {
        "ts": moment.timestamp(), "at": moment, "pid": os.getpid(), "host": os.getenv("HOSTNAME") or os.getenv("RENDER_INSTANCE_ID"),
    }}, upsert=True)


def acquire_supervisor(db, seconds=None):
    """Only one backend process sweeps at a time. The lease expires if its holder stops renewing it."""
    seconds = seconds or max(30.0, SWEEP_SECONDS * 3)
    moment = datetime.now(timezone.utc)
    try:
        return db.runtime_leases.find_one_and_update(
            {"_id": SUPERVISOR_LEASE, "$or": [{"until": {"$lt": moment}}, {"owner": _owner}]},
            {"$set": {"owner": _owner, "until": moment + timedelta(seconds=seconds), "pid": os.getpid()}},
            upsert=True, return_document=ReturnDocument.AFTER) is not None
    except DuplicateKeyError:
        return False  # another process holds an unexpired lease (the upsert raced with its document)


def release_supervisor(db):
    try:
        db.runtime_leases.delete_one({"_id": SUPERVISOR_LEASE, "owner": _owner})
    except PyMongoError:
        pass


def _loop(app):
    from database import get_db
    from routes.demo import reconcile_interrupted, worker_instance

    with app.app_context():
        _supervisor["state"] = "running"
        while not _stop.is_set():
            try:
                db = get_db()
                heartbeat(db, worker_instance)
                if acquire_supervisor(db):
                    _supervisor["leader"] = True
                    # Work left behind by a process that is no longer running is marked failed and interrupted
                    # submission evaluations are started again, before the agent continues every Agent Mode tender.
                    resumed = reconcile_interrupted(db, resume=True)
                    if resumed:
                        log.info("Resumed %d interrupted evaluation(s) after a restart.", len(resumed))
                    sweep(db)
                else:
                    _supervisor["leader"] = False
                _supervisor["last_sweep"] = now()
            except Exception:
                log.exception("Agent sweep failed.")
            _wake.wait(SWEEP_SECONDS)
            _wake.clear()


def stop_supervisor(app=None):
    """Stop the loop and give up the supervisor lease so a replacement process takes over at once."""
    if _supervisor["thread"] is None:
        return
    _stop.set()
    _wake.set()
    try:
        from database import get_db
        from routes.demo import worker_instance
        db = get_db()
        release_supervisor(db)
        db.worker_heartbeats.delete_one({"_id": worker_instance})
    except Exception:  # noqa: BLE001 - best effort during shutdown
        pass


def supervisor_status():
    return {"enabled": supervisor_enabled(), "running": bool(_supervisor["thread"] and _supervisor["thread"].is_alive()),
            "leader": _supervisor.get("leader"), "last_sweep": _supervisor.get("last_sweep"), "owner": _owner}


def supervisor_enabled():
    flag = os.getenv("BIDTRUST_AGENT_SUPERVISOR")
    if flag is not None:
        return flag.strip() not in ("0", "false", "no")
    entry = (sys.argv[0] if sys.argv else "") or ""
    return not any(word in entry for word in ("unittest", "pytest"))


def start_supervisor(app):
    """Start the supervisor thread once per process. A process-wide lock guards against a second start (for example
    the module imported twice); the MongoDB lease (`acquire_supervisor`) guards against a second process."""
    with _start_lock:
        if _supervisor["thread"] is not None or not supervisor_enabled():
            return False
        thread = threading.Thread(target=_loop, args=(app,), daemon=True, name="bidtrust-agent")
        _supervisor["thread"] = thread
        thread.start()
    atexit.register(stop_supervisor)
    return True
