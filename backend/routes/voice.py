"""Voice note and browser-call workflows over existing demo procurement approvals."""
import hashlib
from time import monotonic
from uuid import uuid4

from flask import Blueprint, jsonify, request, send_from_directory

from database import get_db
from demo_data import ASSETS, POLICY, PRODUCT_BY_ID, SUPPLIER_BY_ID, TENDER_BY_ID
from demo_messages import guarded_notice
from demo_models import DemoModels, ModelFailure
from demo_workflow import compare_quotes, evaluate_quote
from routes.demo import catalogue, enqueue, explain, now, trace_writer
from vapi_voice import LIVE_TRANSCRIBER, VAPI_MODEL, get_call, recording, start_web_call, vapi_key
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
DEMO_ORIGINS = {"http://127.0.0.1:5173", "http://localhost:5173"}


def validated_context(data):
    if not isinstance(data, dict):
        raise ValueError("Expected a voice demo request.")
    supplier, tender, language = (data.get(key) for key in ("supplier", "tender", "language"))
    if (any(not isinstance(value, str) for value in (supplier, tender, language))
            or supplier not in SUPPLIER_BY_ID or tender not in TENDER_BY_ID or language not in LANGUAGES):
        raise ValueError("Select a synthetic supplier, tender, and language.")
    if data.get("consent") not in (True, "true"):
        raise ValueError("Confirm that this audio is synthetic or that everyone consented to recording and analysis.")
    return supplier, tender, language


def local_browser_call():
    origin = request.headers.get("Origin")
    return request.remote_addr in LOOPBACK and (not origin or origin in DEMO_ORIGINS)


def create_record(collection, mode, supplier, tender, language, name, *, state="queued", linked=None, snapshot=()):
    identifier = uuid4().hex
    collection.insert_one({
        "_id": identifier, "scenario": mode, "state": state, "simulated": True, "created_at": now(),
        "trace": [], "outbox": [], "sources": [{"id": "Q1", "name": name, "format": "audio", "language": language}],
        "voice": {"mode": mode, "supplier": supplier, "tender": tender, "language": language},
        "linked_tender": linked, "tender_snapshot": list(snapshot),
    })
    return identifier


def download_track(models, identifier, speaker, stage):
    return models.record(stage, "Vapi", None, lambda: (recording(identifier, speaker), {}),
                         lambda result: {"format": result[1], "bytes": len(result[0])})


def evaluate_audio(collection, identifier, supplier_id, tender_id, language, supplier_audio=None, live_id=None, db=None, snapshot=()):
    trace = trace_writer(collection, identifier)
    models = DemoModels(trace)
    supplier, tender = SUPPLIER_BY_ID[supplier_id], TENDER_BY_ID[tender_id]
    collection.update_one({"_id": identifier}, {"$set": {"state": "running"}})
    started = monotonic()
    try:
        if live_id:
            supplier_audio = download_track(models, live_id, "customer", "Download supplier-only recording")
        audio, kind = supplier_audio
        transcript = models.transcribe(audio, kind, "SIE Whisper · supplier track")
        collection.update_one({"_id": identifier}, {"$set": {"voice.supplier_transcript": transcript}})
        if live_id:
            try:
                buyer_audio, buyer_type = download_track(models, live_id, "assistant", "Download buyer-only recording")
                buyer = models.transcribe(buyer_audio, buyer_type, "SIE Whisper · AI buyer track")
                collection.update_one({"_id": identifier}, {"$set": {"voice.buyer_transcript": buyer}})
            except ModelFailure as error:
                collection.update_one({"_id": identifier}, {"$set": {"voice.buyer_track_warning": str(error)}})
        # Only the supplier track can establish a commitment. The buyer's proposed price is not evidence.
        text = transcript["text"]
        if len(text) > 15000:
            raise ModelFailure("The voice transcript exceeds the 15,000-character analysis limit.")
        spoken = models.extract_quote(text, SpokenQuote, "SIE · extract supplier commitments", instructions=VOICE_INSTRUCTIONS)
        extracted, prices, commitments, unsupported_total = ground_voice_quote(spoken, supplier, f"VOICE-{identifier[:12].upper()}", text)
        quote = evaluate_quote(extracted, tender, models, lambda: catalogue(models), "Q1", derive_total=True)
        if unsupported_total:
            quote["flags"].append({"code": "spoken_total", "level": "clarify", "message": "Confirm the spoken quotation total.",
                                   "evidence": {"model_total": spoken.total_inr, "excerpt": spoken.total_evidence}})
        quote.update(input_id="Q1", language=language, format="audio", source_text=text, fingerprint=hashlib.sha256(audio).hexdigest())
        if snapshot:
            evidence_models = tender_models(trace)
            clauses = policy_passages(db, evidence_models, snapshot)
            apply_tender_evaluation(quote, tender_evaluation(evidence_models, clauses, text, extracted["delivery_days"]))
        decision = compare_quotes([quote], tender)
        decision["failed_inputs"] = []
        summary = voice_price_summary(prices, quote)
        trace({"stage": "Negotiation and procurement policy", "provider": "Deterministic", "model": POLICY["id"],
               "status": "completed", "output": {"decision": decision["status"], "flags": quote["flags"],
                                                 "checks": quote["checks"], "summary": summary}})
        decision["explanation"] = explain(models, decision)
        outbox = [guarded_notice(models, quote, quote["status"])]
        collection.update_one({"_id": identifier}, {"$set": {
            "state": "completed", "decision": decision, "outbox": outbox, "finished_at": now(),
            "voice.summary": summary, "voice.commitments": commitments,
            "voice.processing_ms": round((monotonic() - started) * 1000),
        }})
    except (ModelFailure, ValueError) as error:
        collection.update_one({"_id": identifier}, {"$set": {"state": "failed", "error": str(error), "finished_at": now(),
                              "voice.processing_ms": round((monotonic() - started) * 1000)}})
    except Exception:
        collection.update_one({"_id": identifier}, {"$set": {
            "state": "failed", "error": "Voice processing stopped before reaching a procurement decision.", "finished_at": now(),
        }})
        raise


@voice_bp.get("/config")
def config():
    return jsonify({
        "suppliers": [{"id": key, "name": item["name"]} for key, item in SUPPLIER_BY_ID.items()],
        "tenders": [{"id": key, "title": item["title"], "items": [
            {"quantity": line["quantity"], "name": PRODUCT_BY_ID[line["sku"]]["name"]} for line in item["items"]
        ]} for key, item in TENDER_BY_ID.items()],
        "samples": SAMPLES, "vapi_available": bool(vapi_key()) and local_browser_call(),
    })


@voice_bp.get("/samples/<name>")
def sample(name):
    if name not in SAMPLES:
        return jsonify(error="Voice sample not found."), 404
    return send_from_directory(ASSETS, name, mimetype="audio/wav")


@voice_bp.post("/notes")
def submit_note():
    request.max_content_length = MAX_AUDIO_BYTES + 256 * 1024
    try:
        supplier, tender, language = validated_context(request.form.to_dict())
        db = get_db()
        linked = request.form.get("linked_tender")
        snapshot = tender_snapshot(db, linked)
        upload, sample_name = request.files.get("audio"), request.form.get("sample")
        if upload:
            audio = upload.stream.read(MAX_AUDIO_BYTES + 1)
            name = (upload.filename or "Voice note")[-100:]
        elif sample_name in SAMPLES:
            defaults = SAMPLES[sample_name]
            supplier, tender, language = defaults["supplier"], defaults["tender"], defaults["language"]
            audio, name = (ASSETS / sample_name).read_bytes(), sample_name
        else:
            raise ValueError("Upload or record supplier audio, or select a synthetic sample.")
        kind = audio_format(audio)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    collection = db.demo_runs
    identifier = create_record(collection, "voice-note", supplier, tender, language, name, linked=linked, snapshot=snapshot)
    enqueue(evaluate_audio, collection, identifier, supplier, tender, language, (audio, kind), None, db, snapshot)
    return jsonify(run_id=identifier), 202


@voice_bp.post("/calls")
def create_call():
    if not local_browser_call():
        return jsonify(error="Paid Vapi demo calls can only be started from the local app."), 403
    try:
        data = request.get_json(silent=True)
        supplier, tender, language = validated_context(data)
        db = get_db()
        linked = data.get("linked_tender")
        snapshot = tender_snapshot(db, linked)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    if not vapi_key():
        return jsonify(error="Add VAPI_PRIVATE_API_KEY to backend/.env and restart Flask."), 503
    collection = db.demo_runs
    identifier = create_record(collection, "vapi-web-call", supplier, tender, language, "Browser call", state="creating",
                               linked=linked, snapshot=snapshot)
    started = monotonic()
    try:
        clauses = policy_passages(db, DemoModels(trace_writer(collection, identifier)), snapshot) if snapshot else []
        external_id, join_url = start_web_call(SUPPLIER_BY_ID[supplier], TENDER_BY_ID[tender], PRODUCT_BY_ID, language, clauses)
    except (ModelFailure, ValueError) as error:
        message = str(error) if isinstance(error, ModelFailure) else "Vapi returned invalid call data."
        collection.update_one({"_id": identifier}, {"$set": {"state": "failed", "error": message}})
        return jsonify(error=message), 502
    collection.update_one({"_id": identifier}, {"$set": {
        "state": "awaiting_call", "voice.call_id": external_id, "voice.live_model": VAPI_MODEL,
        "voice.live_transcriber": LIVE_TRANSCRIBER,
        "voice.pre_call_evidence": [{"document_id": row["document_id"], "page": row["page"], "section": row["section"]}
                                    for row in clauses],
    }})
    trace_writer(collection, identifier)({
        "stage": "Create browser call", "provider": "Vapi / Groq", "model": VAPI_MODEL, "status": "completed",
        "duration_ms": round((monotonic() - started) * 1000),
        "output": {"call_type": "webCall", "live_transcriber": LIVE_TRANSCRIBER},
    })
    return jsonify(run_id=identifier, join_url=join_url), 201


@voice_bp.post("/calls/<identifier>/process")
def process_call(identifier):
    if not local_browser_call():
        return jsonify(error="Processing Vapi recordings is restricted to the local app."), 403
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
        "$set": {"state": "queued", "voice.call": attributes}, "$unset": {"error": ""},
    })
    if result.modified_count:
        enqueue(evaluate_audio, collection, identifier, voice["supplier"], voice["tender"], voice["language"],
                None, voice["call_id"], db, run.get("tender_snapshot", []))
    return jsonify(run_id=identifier, state="queued"), 202
