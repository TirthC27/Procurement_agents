"""Voice note and browser-call workflows over existing demo procurement approvals."""
import hashlib
import hmac
import json
import os
from time import monotonic
from uuid import uuid4

from flask import Blueprint, jsonify, request, send_from_directory

from database import get_db
from demo_data import ASSETS, POLICY, PRODUCT_BY_ID, SUPPLIER_BY_ID, TENDER_BY_ID
from demo_messages import guarded_notice
from demo_models import DemoModels, ModelFailure
from demo_workflow import compare_quotes, evaluate_quote
from procurement import ensure_tender_items, procurement_tender, resolve_spec
from negotiation import baseline_for, create_revision, evaluated_quote, supplier_submission
from routes.demo import catalogue, enqueue, explain, now, stage_cache, trace_writer, worker_instance
from spend_guard import inference_guard
import financial
from vapi_voice import (CHECK_OFFER_TOOL, LIVE_TRANSCRIBER, VAPI_MODEL, allowed_origins, get_call, recording, start_web_call,
                        tool_server, vapi_key)
from voice_intelligence import MAX_AUDIO_BYTES, VOICE_INSTRUCTIONS, SpokenQuote, audio_format, ground_voice_quote, voice_price_summary
from tender_evidence import apply_tender_evaluation, policy_passages, tender_evaluation, tender_models, tender_snapshot

voice_bp = Blueprint("voice_demo", __name__, url_prefix="/voice-api")
SAMPLES = {
    "voice-en.wav": {"language": "en", "supplier": "SUP-01", "tender": "DEMO-RFQ-01"},
    "voice-hi.wav": {"language": "hi", "supplier": "SUP-03", "tender": "DEMO-RFQ-02"},
    "voice-hg.wav": {"language": "hinglish", "supplier": "SUP-02", "tender": "DEMO-RFQ-01"},
}
LANGUAGES = {"en", "hi", "hinglish"}
LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


def validated_context(data, linked=None):
    if not isinstance(data, dict):
        raise ValueError("Expected a voice demo request.")
    supplier, tender, language = (data.get(key) for key in ("supplier", "tender", "language"))
    if linked:
        tender = linked
    if (any(not isinstance(value, str) for value in (supplier, tender, language))
            or supplier not in SUPPLIER_BY_ID or (not linked and tender not in TENDER_BY_ID) or language not in LANGUAGES):
        raise ValueError("Select a synthetic supplier, tender, and language.")
    if data.get("consent") not in (True, "true"):
        raise ValueError("Confirm that this audio is synthetic or that everyone consented to recording and analysis.")
    return supplier, tender, language


def ungated_calls_allowed():
    return os.getenv("VAPI_ALLOW_UNGATED", "").strip().lower() == "true"


def call_origin():
    """Return the configured app origin making this paid call request, or None if it is not allowed."""
    origin = request.headers.get("Origin")
    if origin not in allowed_origins():
        return None
    remote_ok = request.remote_addr in LOOPBACK or os.getenv("VAPI_ALLOW_REMOTE", "").lower() == "true"
    return origin if remote_ok else None


def create_record(collection, mode, supplier, tender, language, name, *, state="queued", linked=None, snapshot=(), db=None):
    identifier = uuid4().hex
    voice = {"mode": mode, "supplier": supplier, "tender": tender, "language": language}
    if linked and db is not None:
        # Associate the negotiation with the supplier's active submission on this tender (if it has one).
        submission = supplier_submission(db, linked, supplier)
        voice["submission"] = submission["bid_id"] if submission else None
        voice["submission_reference"] = ((submission or {}).get("evaluation") or {}).get("quotation", {}).get("reference")
    collection.insert_one({
        "_id": identifier, "scenario": mode, "state": state, "simulated": True, "created_at": now(),
        "worker_instance": worker_instance,
        "trace": [], "outbox": [], "sources": [{"id": "Q1", "name": name, "format": "audio", "language": language}],
        "voice": voice, "linked_tender": linked, "tender_snapshot": list(snapshot),
    })
    return identifier


def download_track(models, identifier, speaker, stage):
    return models.record(stage, "Vapi", None, lambda: (recording(identifier, speaker), {}),
                         lambda result: {"format": result[1], "bytes": len(result[0])})


def linked_spec(db, linked, snapshot, models, trace):
    """Resolve a linked tender's spec, deriving catalogue items from its indexed document when needed."""
    tender, document = resolve_spec(db, None, linked)
    if not tender["items"] and snapshot:
        try:
            document = ensure_tender_items(db, document, snapshot, models, lambda: catalogue(models))
            tender = procurement_tender(document, db)
        except (ModelFailure, ValueError) as error:
            tender = {**tender, "items_reason": f"Tender line items could not be derived: {error}"}
            trace({"stage": "Derive tender line items", "provider": "Pipeline", "model": None, "status": "error",
                   "error": str(error)})
    return tender


def evaluate_audio(collection, identifier, supplier_id, tender_id, language, supplier_audio=None, live_id=None, db=None, snapshot=(), linked=None):
    trace = trace_writer(collection, identifier)
    cache = stage_cache(db)
    models = DemoModels(trace, cache=cache)
    supplier = SUPPLIER_BY_ID[supplier_id]
    collection.update_one({"_id": identifier}, {"$set": {"state": "running"}})
    started = monotonic()
    try:
        tender = linked_spec(db, linked, snapshot, tender_models(trace, cache=cache), trace) if linked else TENDER_BY_ID[tender_id]
        collection.update_one({"_id": identifier}, {"$set": {"tender_spec": tender}})
        if live_id:
            supplier_audio = download_track(models, live_id, "customer", "Download supplier-only recording")
        audio, kind = supplier_audio
        transcript = models.transcribe(audio, kind, "SIE Whisper · supplier track")
        collection.update_one({"_id": identifier}, {"$set": {"voice.supplier_transcript": transcript}})
        buyer_text = None
        if live_id:
            try:
                buyer_audio, buyer_type = download_track(models, live_id, "assistant", "Download buyer-only recording")
                buyer = models.transcribe(buyer_audio, buyer_type, "SIE Whisper · AI buyer track")
                buyer_text = buyer["text"]
                collection.update_one({"_id": identifier}, {"$set": {"voice.buyer_transcript": buyer}})
            except ModelFailure as error:
                collection.update_one({"_id": identifier}, {"$set": {"voice.buyer_track_warning": str(error)}})
        # Only the supplier track can establish a commitment. The buyer track is context: a price that appears only
        # there is recorded as a buyer proposal, never as a supplier offer.
        text = transcript["text"]
        if len(text) > 15000:
            raise ModelFailure("The voice transcript exceeds the 15,000-character analysis limit.")
        source = (f"SUPPLIER TRACK:\n{text}\n\nBUYER TRACK (context only, never a supplier commitment):\n{buyer_text[:6000]}"
                  if buyer_text else text)
        spoken = models.extract_quote(source, SpokenQuote, "SIE · extract supplier commitments", instructions=VOICE_INSTRUCTIONS)
        extracted, prices, commitments, unsupported_total = ground_voice_quote(
            spoken, supplier, f"VOICE-{identifier[:12].upper()}", text, buyer_text)
        review = None
        if snapshot:
            evidence_models = tender_models(trace, cache=cache)
            review = lambda: tender_evaluation(evidence_models, policy_passages(db, evidence_models, snapshot), text,
                                               extracted["delivery_days"])
        quote = evaluate_quote(extracted, tender, models, lambda: catalogue(models), "Q1", derive_total=True,
                               agent_context={"tender_review": review, "quotation_id": f"{identifier}:Q1",
                                              "review_key": {"snapshot": list(snapshot), "voice": identifier}
                                              if review else None})
        if unsupported_total:
            quote["flags"].append({"code": "spoken_total", "level": "clarify", "message": "Confirm the spoken quotation total.",
                                   "evidence": {"model_total": spoken.total_inr, "excerpt": spoken.total_evidence}})
        for index, price in enumerate(prices, 1):
            if price.get("negotiated_amount_inr") is not None and price.get("negotiated_inr") is None:
                # An amount without a confirmed per-unit or total basis is never used for pricing or savings.
                quote["flags"].append({"code": "price_basis", "level": "clarify",
                                       "message": "Confirm whether the spoken price is per unit or the total.",
                                       "evidence": {"line": index, "amount_inr": price["negotiated_amount_inr"],
                                                    "basis": price.get("negotiated_price_basis"),
                                                    "excerpt": price.get("negotiated_evidence"),
                                                    "reason": price.get("basis_issue")}})
        quote.update(input_id="Q1", language=language, format="audio", source_text=text, fingerprint=hashlib.sha256(audio).hexdigest())
        decision = compare_quotes([quote], tender)
        decision["failed_inputs"] = []
        record = collection.find_one({"_id": identifier}, {"voice.submission": 1}) or {}
        linked_bid = (record.get("voice") or {}).get("submission")
        original = evaluated_quote(db, db.submissions.find_one({"bid_id": linked_bid}) or {})[1] if linked_bid else None
        summary = voice_price_summary(prices, quote, baseline_for(original, quote))
        summary["budget_check"] = quote.get("budget_check")
        budget = (tender or {}).get("budget") or {}
        line = (extracted.get("lines") or [{}])[0] if len(extracted.get("lines") or []) == 1 else {}
        if budget.get("status") == "confirmed" and line.get("quantity") and line.get("gst_pct") is not None:
            limits = financial.budget_limits(budget["ceiling"]["amount_inr"], line["quantity"], line["gst_pct"],
                                             budget["ceiling"]["includes_gst"])
            summary["budget_limits"] = {"max_net_unit_inr": float(limits["max_net_unit_inr_2dp"]),
                                        "max_gross_unit_inr": float(limits["max_gross_unit_inr_2dp"]),
                                        "ceiling": budget["ceiling"]}
        trace({"stage": "Negotiation and procurement policy", "provider": "Deterministic", "model": POLICY["id"],
               "status": "completed", "output": {"decision": decision["status"], "flags": quote["flags"],
                                                 "checks": quote["checks"], "summary": summary}})
        decision["explanation"] = explain(models, decision)
        outbox = [guarded_notice(models, quote, quote["status"])] if quote["status"] != "awaiting_provider" else []
        update = {"state": "completed", "decision": decision, "outbox": outbox, "voice.summary": summary,
                  "voice.commitments": commitments}
        if linked and db is not None:
            try:
                revision = create_revision(db, identifier, quote, prices)
            except (ModelFailure, ValueError, KeyError, TypeError) as error:
                revision = {"status": "not_created", "reason": f"The revised quotation could not be created: {error}"}
            trace({"stage": "Link negotiation to tender submission", "provider": "Deterministic", "model": None,
                   "status": "completed", "output": revision})
            if revision.get("status") == "created":
                update["voice.revision"] = revision
                # Approval moves to the tender's existing final award step for the revised quotation.
                update["decision"] = {**decision, "approval_route": "tender_award"}
            else:
                update["voice.revision_note"] = revision
        collection.update_one({"_id": identifier}, {"$set": {
            **update, "finished_at": now(), "voice.processing_ms": round((monotonic() - started) * 1000)}})
    except (ModelFailure, ValueError) as error:
        collection.update_one({"_id": identifier}, {"$set": {"state": "failed", "error": str(error), "finished_at": now(),
                              "voice.processing_ms": round((monotonic() - started) * 1000)}})
    except Exception:
        collection.update_one({"_id": identifier}, {"$set": {
            "state": "failed", "error": "Voice processing stopped before reaching a procurement decision.", "finished_at": now(),
        }})
        raise


def tender_context(key, item):
    return {"id": key, "title": item.get("title"), "items": [
        {"quantity": line["quantity"], "name": PRODUCT_BY_ID[line["sku"]]["name"]} for line in item.get("items", [])
    ]}


@voice_bp.get("/config")
def config():
    tenders = [tender_context(key, item) for key, item in TENDER_BY_ID.items()]
    linked = request.args.get("tender")
    linked_context = None
    if linked:
        document = get_db().tenders.find_one({"tender_id": linked}, {"tender_id": 1, "title": 1, "items": 1, "items_derivation": 1})
        if document:
            linked_context = {**tender_context(linked, document),
                              "items_reason": None if document.get("items") else procurement_tender(document)["items_reason"]}
            submissions = {}
            for supplier_id in SUPPLIER_BY_ID:
                active = supplier_submission(get_db(), linked, supplier_id)
                if active:
                    quotation = (active.get("evaluation") or {}).get("quotation") or {}
                    submissions[supplier_id] = {"submission_id": active["bid_id"], "reference": quotation.get("reference"),
                                                "gross_paise": quotation.get("gross_paise"),
                                                "status": (active.get("evaluation") or {}).get("status")}
            linked_context["submissions"] = submissions
    return jsonify({
        "suppliers": [{"id": key, "name": item["name"]} for key, item in SUPPLIER_BY_ID.items()],
        "tenders": tenders, "linked_tender": linked_context,
        "samples": SAMPLES, "vapi_available": bool(vapi_key()) and call_origin() is not None and ungated_calls_allowed(),
        "vapi_configured": bool(vapi_key()), "vapi_ungated_allowed": ungated_calls_allowed(),
        "validated_negotiation": {"stt": "Superlinked SIE Whisper (turn-level)", "tts": "Browser speechSynthesis",
                                  "gate": ["financial.py", "commercial and confidentiality rules", "SIE Qwen3Guard"]},
        "allowed_origins": sorted(allowed_origins()),
    })


@voice_bp.get("/samples/<name>")
def sample(name):
    if name not in SAMPLES:
        return jsonify(error="Voice sample not found."), 404
    return send_from_directory(ASSETS, name, mimetype="audio/wav")


@voice_bp.post("/notes")
@inference_guard("voice-note")
def submit_note():
    request.max_content_length = MAX_AUDIO_BYTES + 256 * 1024
    try:
        linked = request.form.get("linked_tender") or None
        supplier, tender, language = validated_context(request.form.to_dict(), linked)
        db = get_db()
        snapshot = tender_snapshot(db, linked)
        upload, sample_name = request.files.get("audio"), request.form.get("sample")
        if upload:
            audio = upload.stream.read(MAX_AUDIO_BYTES + 1)
            name = (upload.filename or "Voice note")[-100:]
        elif sample_name in SAMPLES:
            defaults = SAMPLES[sample_name]
            supplier, language = defaults["supplier"], defaults["language"]
            tender = linked or defaults["tender"]
            audio, name = (ASSETS / sample_name).read_bytes(), sample_name
        else:
            raise ValueError("Upload or record supplier audio, or select a synthetic sample.")
        kind = audio_format(audio)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    collection = db.demo_runs
    identifier = create_record(collection, "voice-note", supplier, tender, language, name, linked=linked, snapshot=snapshot,
                               db=db)
    enqueue(evaluate_audio, collection, identifier, supplier, tender, language, (audio, kind), None, db, snapshot, linked)
    return jsonify(run_id=identifier), 202


@voice_bp.post("/calls")
@inference_guard("browser-call")
def create_call():
    origin = call_origin()
    if origin is None:
        return jsonify(error="Paid Vapi calls can only start from a configured app origin (APP_ORIGINS)."), 403
    try:
        data = request.get_json(silent=True)
        linked = data.get("linked_tender") if isinstance(data, dict) else None
        supplier, tender, language = validated_context(data, linked or None)
        db = get_db()
        snapshot = tender_snapshot(db, linked)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    if not vapi_key():
        return jsonify(error="Add VAPI_PRIVATE_API_KEY to backend/.env and restart Flask."), 503
    if not ungated_calls_allowed():
        # In this Vapi configuration the hosted model speaks before any backend check (tools and transcript
        # corrections arrive after speech). Autonomous negotiation therefore requires the validated path.
        return jsonify(error="Live Vapi calls are disabled because the hosted model can speak before BidTrust validates "
                             "a price. Use Validated Live Negotiation, or set VAPI_ALLOW_UNGATED=true for the legacy "
                             "role-play path."), 409
    collection = db.demo_runs
    identifier = create_record(collection, "vapi-web-call", supplier, tender, language, "Browser call", state="creating",
                               linked=linked, snapshot=snapshot, db=db)
    started = monotonic()
    trace = trace_writer(collection, identifier)
    try:
        models = DemoModels(trace)
        spec = linked_spec(db, linked, snapshot, tender_models(trace), trace) if linked else TENDER_BY_ID[tender]
        clauses = policy_passages(db, models, snapshot) if snapshot else []
        external_id, join_url = start_web_call(SUPPLIER_BY_ID[supplier], spec, PRODUCT_BY_ID, language, clauses, origin=origin)
    except (ModelFailure, ValueError) as error:
        message = str(error) if isinstance(error, ModelFailure) else "Vapi returned invalid call data."
        collection.update_one({"_id": identifier}, {"$set": {"state": "failed", "error": message}})
        return jsonify(error=message), 502
    collection.update_one({"_id": identifier}, {"$set": {
        "voice.negotiation_state": negotiation_state(spec, PRODUCT_BY_ID),
        "voice.tool_mode": "server" if tool_server() else "browser relay",
        "state": "awaiting_call", "voice.call_id": external_id, "voice.live_model": VAPI_MODEL,
        "voice.live_transcriber": LIVE_TRANSCRIBER, "tender_spec": spec,
        "voice.pre_call_evidence": [{"document_id": row["document_id"], "page": row["page"], "section": row["section"]}
                                    for row in clauses],
    }})
    trace({
        "stage": "Create browser call", "provider": "Vapi / Groq", "model": VAPI_MODEL, "status": "completed",
        "duration_ms": round((monotonic() - started) * 1000),
        "output": {"call_type": "webCall", "live_transcriber": LIVE_TRANSCRIBER, "origin": origin},
    })
    return jsonify(run_id=identifier, join_url=join_url), 201


def negotiation_state(spec, products):
    """Authoritative structured state for a live negotiation, fixed when the call starts."""
    items = (spec or {}).get("items") or []
    line = items[0] if len(items) == 1 else None
    budget = (spec or {}).get("budget") or {}
    return {"quantity": line["quantity"] if line else None,
            "unit": products[line["sku"]]["unit"] if line else None, "sku": line["sku"] if line else None,
            "gst_pct": None, "ceiling": budget.get("ceiling") if budget.get("status") == "confirmed" else None,
            "budget_status": budget.get("status") or "none", "max_delivery_days": POLICY["max_delivery_days"],
            "lines": len(items)}


def authorised_figures(state, checks):
    figures = [state.get("quantity"), state.get("gst_pct"), state.get("max_delivery_days"),
               (state.get("ceiling") or {}).get("amount_inr")]
    for check in checks:
        args, result = check.get("arguments") or {}, check.get("result") or {}
        figures += [args.get("amount_inr"), args.get("quantity"), args.get("gst_pct"), args.get("delivery_count"),
                    result.get("counteroffer_unit_inr"), result.get("max_unit_inr"),
                    result.get("supplier_unit_net_inr"), result.get("supplier_unit_gross_inr")]
        for key in ("supplier_net_paise", "supplier_gross_paise"):
            if result.get(key) is not None:
                figures.append(result[key] / 100)
    return [value for value in figures if value is not None]


def offer_check(run, arguments):
    """Validate one live supplier offer with the financial engine and record it on the run."""
    state = (run.get("voice") or {}).get("negotiation_state") or {}
    args = {key: arguments.get(key) for key in ("amount_inr", "amount_basis", "includes_gst", "gst_pct", "quantity",
                                               "delivery_count", "delivery_unit")}
    for key in ("amount_inr", "gst_pct", "quantity", "delivery_count"):
        value = args[key]
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or value > 10 ** 9):
            args[key] = None
    if args["includes_gst"] not in (True, False):
        args["includes_gst"] = None
    if state.get("lines", 0) != 1:
        result = {"status": "clarify", "say": "Please quote each product separately with its price per unit."}
    else:
        result = financial.negotiation_position(
            state, args["amount_inr"], args["amount_basis"], args["includes_gst"], args["quantity"],
            gst_pct=args["gst_pct"], delivery_count=args["delivery_count"], delivery_unit=args["delivery_unit"])
    if state.get("budget_status") in ("unresolved", "conflict"):
        result["say"] = ((result.get("say") or "") + " The tender budget is still being confirmed, so no price can be "
                                                      "agreed on this call.").strip()
    record = {"at": now(), "arguments": args, "result": json.loads(json.dumps(result, default=float))}
    return record


@voice_bp.post("/calls/<identifier>/check-offer")
def check_offer(identifier):
    """Browser relay for Vapi client-side tool calls: returns the backend-computed reply that the client speaks."""
    if call_origin() is None:
        return jsonify(error="Live negotiation checks are restricted to a configured app origin."), 403
    collection = get_db().demo_runs
    run = collection.find_one({"_id": identifier, "voice.mode": "vapi-web-call"})
    if not run:
        return jsonify(error="Browser call not found."), 404
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Send the tool-call arguments."), 400
    record = offer_check(run, data.get("arguments") if isinstance(data.get("arguments"), dict) else data)
    record["tool_call_id"] = str(data.get("tool_call_id") or "")[:80]
    collection.update_one({"_id": identifier}, {"$push": {"voice.offer_checks": record}})
    checks = [*((run.get("voice") or {}).get("offer_checks") or []), record]
    return jsonify(say=record["result"].get("say"), status=record["result"].get("status"),
                   authorised=authorised_figures(run["voice"].get("negotiation_state") or {}, checks))


@voice_bp.post("/calls/<identifier>/buyer-utterance")
def buyer_utterance(identifier):
    """Check a final AI-buyer transcript turn against the figures the backend authorised. Returns a correction to speak
    when the buyer said an unauthorised rupee figure. The utterance itself cannot be un-spoken; it is recorded and,
    like every buyer statement, never becomes a supplier commitment."""
    if call_origin() is None:
        return jsonify(error="Live negotiation checks are restricted to a configured app origin."), 403
    collection = get_db().demo_runs
    run = collection.find_one({"_id": identifier, "voice.mode": "vapi-web-call"})
    if not run:
        return jsonify(error="Browser call not found."), 404
    data = request.get_json(silent=True) or {}
    text = data.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        return jsonify(error="Send the buyer's transcript text."), 400
    voice = run.get("voice") or {}
    check = financial.check_buyer_utterance(text, authorised_figures(voice.get("negotiation_state") or {},
                                                                     voice.get("offer_checks") or []))
    correction = None
    if not check["valid"]:
        figures = ", ".join(f"₹{value:,.2f}" for value in check["unauthorised"])
        correction = (f"Correction: please disregard the figure {figures}. It was not checked against the tender. "
                      "Please tell me your current price per unit and whether it includes GST.")
    collection.update_one({"_id": identifier}, {"$push": {"voice.buyer_checks": {
        "at": now(), "text": text[:2000], **check, "correction": correction}}})
    return jsonify(**check, correction=correction)


@voice_bp.post("/vapi/tool")
def vapi_tool_webhook():
    """Server-mode Vapi function tool (needs VAPI_TOOL_SERVER_URL to be a public HTTPS URL for this route)."""
    server = tool_server()
    if not server or not hmac.compare_digest(request.headers.get("X-Vapi-Secret", ""), server["secret"]):
        return jsonify(error="Unauthorized tool call."), 401
    message = (request.get_json(silent=True) or {}).get("message") or {}
    call = (message.get("call") or {}).get("id")
    collection = get_db().demo_runs
    run = collection.find_one({"voice.call_id": call, "voice.mode": "vapi-web-call"}) if call else None
    results = []
    for tool_call in message.get("toolCallList") or []:
        function = tool_call.get("function") or {}
        if function.get("name") != CHECK_OFFER_TOOL or not run:
            results.append({"toolCallId": tool_call.get("id"), "error": "Unknown call or function."})
            continue
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = {}
        record = offer_check(run, arguments if isinstance(arguments, dict) else {})
        record["tool_call_id"] = str(tool_call.get("id") or "")[:80]
        collection.update_one({"_id": run["_id"]}, {"$push": {"voice.offer_checks": record}})
        results.append({"toolCallId": tool_call.get("id"),
                        "result": "Say exactly, without changing any figure: " + (record["result"].get("say") or "")})
    return jsonify(results=results), 200


@voice_bp.post("/calls/<identifier>/process")
@inference_guard("call-processing")
def process_call(identifier):
    if call_origin() is None:
        return jsonify(error="Processing Vapi recordings is restricted to a configured app origin."), 403
    db = get_db()
    collection = db.demo_runs
    run = collection.find_one({"_id": identifier, "voice.mode": "vapi-web-call", "voice.call_id": {"$exists": True}})
    if not run:
        return jsonify(error="Browser call not found."), 404
    if run["state"] in ("queued", "running", "completed"):
        return jsonify(run_id=identifier, state=run["state"])
    voice = run["voice"]
    try:
        attributes = get_call(voice["call_id"])
    except (ModelFailure, ValueError) as error:
        message = str(error) if isinstance(error, ModelFailure) else "Vapi returned invalid call details."
        return jsonify(error=message), 502
    if attributes["status"] != "ended":
        return jsonify(run_id=identifier, state="awaiting_call", call_status=attributes["status"]), 202
    if attributes.get("ended_reason") == "call.in-progress.error-assistant-did-not-receive-customer-audio":
        message = "Vapi received no supplier audio. Check microphone access and start a new browser call."
        collection.update_one({"_id": identifier, "state": "awaiting_call"}, {"$set": {
            "state": "failed", "voice.call": attributes, "error": message, "finished_at": now(),
        }})
        return jsonify(error=message), 422
    result = collection.update_one({"_id": identifier, "state": {"$in": ["awaiting_call", "failed"]}}, {
        "$set": {"state": "queued", "voice.call": attributes, "worker_instance": worker_instance}, "$unset": {"error": ""},
    })
    if result.modified_count:
        enqueue(evaluate_audio, collection, identifier, voice["supplier"], voice["tender"], voice["language"],
                None, voice["call_id"], db, run.get("tender_snapshot", []), run.get("linked_tender"))
    return jsonify(run_id=identifier, state="queued"), 202
