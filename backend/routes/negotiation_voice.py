"""Validated live negotiation: SIE Whisper turn transcription and a pre-speech gate before any buyer speech.

The browser records one supplier utterance at a time (voice-activity endpointing), uploads it here and speaks only
the `approved` text this endpoint returns, with the browser's speech synthesis. Every reply passed the financial
engine, the commercial/confidentiality/authority checks and SIE Qwen3Guard before it is returned. A Guard failure
or outage returns no dynamic speech (fail closed); a fixed non-commercial message validated at session start is used.
"""
import copy
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from time import perf_counter
from uuid import uuid4

from flask import Blueprint, jsonify, request
from pymongo import ReturnDocument

import os

import agent
import financial
import negotiation_intelligence as ni
import voice_audio
import voice_negotiation as vn
from database import get_db
from demo_data import PRODUCT_BY_ID, SUPPLIER_BY_ID
from demo_models import DemoModels, ModelFailure
from negotiation import create_revision_from_terms, evaluated_quote, supplier_submission
from procurement import procurement_tender
from routes.demo import enqueue, worker_instance
from spend_guard import inference_guard
from vapi_voice import allowed_origins
from voice_intelligence import MAX_AUDIO_BYTES, audio_format

negotiation_bp = Blueprint("validated_negotiation", __name__, url_prefix="/voice-api/negotiations")
SESSION_MINUTES = 30
LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
NOT_HEARD = {"en": "Sorry, I didn't catch that. Could you say it again?",
             "hi": "माफ़ कीजिए, मैं सुन नहीं पाई। क्या आप दोबारा बोल सकते हैं?",
             "hinglish": "Sorry, main sun nahi paayi. Kya aap dobara bol sakte hain?"}


def now():
    return datetime.now(timezone.utc)


def stamp():
    return now().isoformat()


def origin_ok():
    import os
    origin = request.headers.get("Origin")
    remote = request.remote_addr in LOOPBACK or os.getenv("VAPI_ALLOW_REMOTE", "").lower() == "true"
    return origin in allowed_origins() and remote


def trace_into(collection, session_id):
    def record(entry):
        collection.update_one({"_id": session_id}, {"$push": {"trace": {"at": stamp(), **entry}}})
    return record


def guard_text(models, text, stage):
    """(verdict dict, error message). Guard is a content-safety model; it never replaces the financial checks."""
    started = perf_counter()
    try:
        verdict = models.guard(text, stage)
        return {**verdict, "duration_ms": round((perf_counter() - started) * 1000, 1)}, None
    except ModelFailure as error:
        return None, str(error)


def original_quotation(db, tender_id, supplier_id):
    bid = supplier_submission(db, tender_id, supplier_id)
    if not bid:
        return None, None
    run, quote = evaluated_quote(db, bid)
    if not quote:
        return bid, None
    extracted = quote["extracted"]
    lines = []
    for line, raw in zip(quote.get("lines") or [], [row for row in extracted.get("lines") or [] if row.get("product")]):
        lines.append({"sku": line["sku"], "gst_pct": line.get("gst_pct"), "net_unit_paise": line.get("net_unit_paise"),
                      "quantity": line.get("quantity"), "unit_price_inr": raw.get("unit_price_inr"),
                      "price_includes_gst": raw.get("price_includes_gst")})
    return bid, {"submission_id": bid["bid_id"], "run_id": run["_id"], "reference": extracted.get("reference"),
                 "quotation_id": f"{run['_id']}:{quote['input_id']}", "revision_number": bid.get("revision_number"),
                 "gross_paise": quote.get("gross_paise"), "net_paise": quote.get("net_paise"), "lines": lines,
                 "delivery_days": extracted.get("delivery_days"), "payment_days": extracted.get("payment_days"),
                 "status": quote.get("status")}


MINIMAL_PROMPT = {"en": "Rupees, GST, per metre, FRLS.", "hinglish": "Rupaye, GST, per metre.", "hi": "रुपये, जीएसटी, प्रति मीटर।"}


def whisper_prompt(state):
    """Vocabulary context for SIE Whisper (params.instruction = preceding transcript), or None.

    Failure A: the previous prompt carried the supplier name, product alias, display spec and SKU ("Cable 01, 4 sq mm
    FRLS cable, CBL-4-FRLS ..."). On near-silent turns Whisper continued that text instead of transcribing, producing
    "CBL-4-FRLS cable" ~40 times. Product codes are now never sent; names are resolved server-side after
    transcription. NEGOTIATION_STT_PROMPT = none | minimal (default chosen by the STT benchmark)."""
    mode = os.getenv("NEGOTIATION_STT_PROMPT", "none").strip().lower()
    if mode == "minimal":
        return MINIMAL_PROMPT[state["language"]]
    return None


def tender_pages(db, tender_doc):
    """Indexed pages of the tender's ready intelligence documents (authoritative commercial terms)."""
    ids = sorted({link["document_id"] for link in (tender_doc or {}).get("intelligence_documents") or []})
    if not ids:
        return []
    ready = [doc["_id"] for doc in db.tender_documents.find({"_id": {"$in": ids}, "state": "ready"}, {"_id": 1})]
    return list(db.tender_pages.find({"document_id": {"$in": ready}}, {"page": 1, "content": 1})) if ready else []


PHRASED_ACTIONS = {"ask_price", "repeat_price", "ask_lowest_price", "clarify_basis", "clarify_number_basis",
                   "confirm_total_exact", "ask_unit_rate", "clarify_firm", "ask_gst_basis", "ask_gst_included",
                   "ask_gst_rate", "counteroffer", "counteroffer_repeat", "ask_delivery", "fix_delivery",
                   "ask_delivery_period", "ask_payment", "fix_payment", "ask_payment_terms", "summary",
                   "confirm_amount", "confirm_final_price", "spell_amount", "clarify_quantity", "not_heard"}
OPPOSITE_GST = {True: re.compile(r"excluding gst|gst extra|plus gst|gst alag|(?:जीएसटी|gst)\s*अलग", re.I),
                False: re.compile(r"including gst|gst included|gst ke saath|(?:जीएसटी|gst)\s*सहित", re.I)}


def phrasing_enabled():
    return os.getenv("NEGOTIATION_PHRASING", "on").strip().lower() not in ("0", "off", "false", "no")


def _normal(text):
    return re.sub(r"\s+", " ", vn.fold(text)).strip()


def check_phrasing(text, action, meta, state, template=""):
    """(ok, reasons) for an LLM rewording of an approved action. The template stays the fallback."""
    reasons = []
    if not text or len(text) > (420 if action["kind"] == "summary" else 300):
        reasons.append("empty or too long")
        return False, reasons
    normal = _normal(text)
    for phrase in meta.get("phrases") or []:
        if _normal(phrase) not in normal:
            reasons.append(f"missing exact phrase: {phrase}")
    if text.count("?") > 1:
        reasons.append("more than one question")
    devanagari = len(re.findall(r"[\u0900-\u097F]", text))
    letters = len(re.findall(r"[A-Za-z\u0900-\u097F]", text)) or 1
    if state["language"] == "hi" and devanagari / letters < 0.3:
        reasons.append("not in Hindi")
    if state["language"] != "hi" and devanagari:
        reasons.append("unexpected Devanagari")
    figures = [figure for figure in meta.get("figures") or [] if figure.get("includes_gst") in (True, False)]
    for figure in figures:
        if OPPOSITE_GST[figure["includes_gst"]].search(text):
            reasons.append("contradicting GST basis")
    if not figures and (OPPOSITE_GST[True].search(text) or OPPOSITE_GST[False].search(text)) \
            and not (OPPOSITE_GST[True].search(template) or OPPOSITE_GST[False].search(template)):
        # Observed in the Hindi browser run: "please tell your price per metre, GST सहित" added a tax basis the
        # supplier never stated. A rewording may not introduce a commercial term.
        reasons.append("adds a GST basis the approved action does not contain")
    others = [supplier["name"] for supplier in SUPPLIER_BY_ID.values() if supplier["id"] != state["supplier_id"]]
    for name in others:
        if vn.supplier_alias(name).casefold() in text.casefold():
            reasons.append("mentions another supplier")
    check = vn.validate(action, text, meta, state)
    if not check["passed"]:
        reasons += check["issues"]
    return not reasons, reasons


def public(session):
    """Session view for the browser: no audio, no internal ceiling or compliant-maximum figures."""
    state = copy.deepcopy(session)
    requirements = state.get("requirements") or {}
    if requirements.get("ceiling"):
        requirements["ceiling"] = {"confirmed": True}
    for response in state.get("responses") or []:
        result = (response.get("validation") or {}).get("financial") or {}
        result.pop("max_valid_unit_inr", None)
        phrasing = response.get("phrasing") or {}
        if phrasing.get("rejected"):
            phrasing.pop("candidate", None)  # a blocked rewording may contain figures the checks refused
            phrasing["rejected"] = [reason for reason in phrasing["rejected"] if "figures" not in reason] or ["blocked"]
        replaced = (response.get("validation") or {}).get("replaced") or {}
        replaced.pop("candidate", None)
    for line in state.get("lines") or []:
        line.pop("target_net_inr", None)
        offer = line.get("offer") or {}
        (offer.get("amounts") or {}).pop("ceiling_check", None)
    state.pop("trace", None)
    return state


def check_summary(validation, verdict, error):
    """Five independent outcomes shown in Procure OS. 'not_applicable' is never displayed as a pass."""
    checks = dict((validation or {}).get("checks") or {})
    if error is not None or verdict is None:
        checks["guard"] = {"status": "unavailable", "issues": [error or "No Guard verdict."]}
    else:
        checks["guard"] = {"status": "safe" if verdict.get("allowed") else "unsafe", "issues": [] if verdict.get("allowed")
                           else [f"Qwen3Guard verdict: {verdict.get('verdict')}"], "model": verdict.get("model")}
    return json.loads(json.dumps(checks, default=str))


def gate(models, action, text, meta, state, stage):
    """Pre-speech gate. Returns the approved response record (or a fail-closed record).

    Order: grounding + financial + policy + authority (vn.validate) -> SIE Qwen3Guard on the exact text. The approved
    text is the text that will be spoken; nothing rewrites it afterwards."""
    started = perf_counter()
    validation = vn.validate(action, text, meta, state)
    financial_ms = round((perf_counter() - started) * 1000, 2)
    candidate = text
    replaced = None
    if not validation["passed"]:
        replaced = {"reason": validation["issues"], "candidate": text, "checks": validation.get("checks")}
        if action["kind"] in ("counteroffer", "counteroffer_repeat") and state["counteroffers"] \
                and state["counteroffers"][-1].get("status") == "proposed":
            state["counteroffers"].pop()
        action = {"kind": "safe_clarify"}
        text = vn.SAFE_CLARIFY[state["language"]]
        state["pending"] = "price"
        meta = {"figures": [], "allowed": [], "phrases": []}
        validation = {**vn.validate(action, text, meta, state), "replaced": replaced}
    verdict, error = guard_text(models, text, f"{stage} · SIE Qwen3Guard")
    if verdict is not None and not verdict["allowed"]:
        rejected = {"text": text, "verdict": verdict}
        if action["kind"] in ("counteroffer", "counteroffer_repeat") and state["counteroffers"] \
                and state["counteroffers"][-1].get("status") == "proposed":
            state["counteroffers"].pop()  # a counteroffer that was never spoken is not part of the negotiation
        state["pending"] = "price" if action["kind"] in ("counteroffer", "counteroffer_repeat") else state["pending"]
        text = vn.SAFE_CLARIFY[state["language"]]
        action = {"kind": "safe_clarify", "after_guard_rejection": True}
        meta = {"figures": [], "allowed": [], "phrases": []}
        validation = {**vn.validate(action, text, meta, state), "guard_rejected": rejected}
        verdict, error = guard_text(models, text, f"{stage} · SIE Qwen3Guard (replacement)")
    if error is not None or verdict is None or not verdict["allowed"]:
        fallback = (state.get("prevalidated") or {}).get("fallback")
        state["status"] = "paused_guard"
        if state["counteroffers"] and state["counteroffers"][-1].get("status") == "proposed":
            state["counteroffers"].pop()
        return {"response_id": uuid4().hex, "approved": bool(fallback), "fail_closed": True,
                "text": fallback["text"] if fallback else "", "sha256": fallback["sha256"] if fallback else None,
                "candidate": candidate, "action": {"kind": "fallback_unverified"},
                "validation": json.loads(json.dumps(validation, default=str)),
                "checks": check_summary(validation, verdict, error or "Guard did not approve the reply."),
                "guard": {"error": error, "verdict": verdict, "prevalidated_fallback": bool(fallback)},
                "financial_ms": financial_ms, "guard_ms": None, "state_version": state["version"] + 1, "at": stamp()}
    vn.mark_communicated(state, action)
    return {"response_id": uuid4().hex, "approved": True, "fail_closed": False, "text": text, "sha256": vn.content_hash(text),
            "candidate": candidate, "action": json.loads(json.dumps(action, default=str)), "validation":
            json.loads(json.dumps(validation, default=str)), "checks": check_summary(validation, verdict, None),
            "guard": verdict, "financial_ms": financial_ms,
            "guard_ms": verdict.get("duration_ms"), "state_version": state["version"] + 1, "at": stamp(),
            "figures": [{**figure, "amount": str(figure["amount"])} for figure in meta["figures"]]}


def save(collection, session, expected_version):
    """Conditional write of the authoritative state (optimistic version check). Provider traces are kept."""
    session["version"] = expected_version + 1
    document = json.loads(json.dumps({key: value for key, value in session.items()
                                      if key not in ("_id", "trace", "speech_events", "ignored_segments")}, default=str))
    return collection.find_one_and_update({"_id": session["_id"], "version": expected_version}, {"$set": document},
                                          return_document=ReturnDocument.AFTER)


@negotiation_bp.post("")
@inference_guard("validated-negotiation")
def create_session():
    if not origin_ok():
        return jsonify(error="Validated negotiations can only start from a configured app origin (APP_ORIGINS)."), 403
    data = request.get_json(silent=True) or {}
    tender_id, supplier_id, language = data.get("tender_id"), data.get("supplier_id"), data.get("language")
    if data.get("consent") is not True:
        return jsonify(error="Confirm that the audio is synthetic or that every participant consented."), 400
    if supplier_id not in SUPPLIER_BY_ID or language not in vn.LANGUAGES or not isinstance(tender_id, str):
        return jsonify(error="Select a linked tender, a registered supplier and a language."), 400
    db = get_db()
    tender_doc = db.tenders.find_one({"tender_id": tender_id})
    if not tender_doc:
        return jsonify(error="Tender not found."), 404
    if tender_doc.get("award") or tender_doc.get("stage") == "awarded":
        return jsonify(error="This tender is already awarded."), 409
    spec = procurement_tender(tender_doc, db)
    if not spec.get("items"):
        return jsonify(error="The tender has no catalogue line items to negotiate."), 400
    bid, original = original_quotation(db, tender_id, supplier_id)
    session_id = uuid4().hex
    terms = vn.tender_terms(tender_doc, tender_pages(db, tender_doc))
    state = vn.new_state(session_id=session_id, tender_id=tender_id, supplier=SUPPLIER_BY_ID[supplier_id],
                         items=spec["items"], language=language, budget=spec.get("budget"), original=original,
                         tender_doc=tender_doc, terms=terms)
    reasoning = ni.configured_models() if ni.reasoning_enabled() else []
    state.update(submission_id=(bid or {}).get("bid_id"), created_at=stamp(), worker_instance=worker_instance,
                 expires_at=(now() + timedelta(minutes=SESSION_MINUTES)).isoformat(), trace=[],
                 mode="live_audio" if data.get("replay") is not True else "transcript_replay",
                 stt={"provider": "Superlinked SIE", "model": None, "level": "turn (VAD-endpointed utterance)",
                      "prompt": os.getenv("NEGOTIATION_STT_PROMPT", "none")},
                 reasoning={"primary": reasoning[0] if reasoning else None, "fallback": reasoning[1] if len(reasoning) > 1 else None,
                            "enabled": bool(reasoning), "phrasing": phrasing_enabled() and bool(reasoning),
                            "deterministic_fallback": True},
                 tts={"provider": "Browser speechSynthesis", "text_source": "approved text only"})
    collection = db.negotiation_sessions
    collection.insert_one(json.loads(json.dumps(state, default=str)))
    models = DemoModels(trace_into(collection, session_id))
    state["stt"]["model"] = models.whisper_model
    action, text, meta = vn.greeting(state)
    fixed = {}
    for name, message in (("fallback", vn.FALLBACK[language]), ("not_heard", NOT_HEARD[language])):
        verdict, error = guard_text(models, message, f"Pre-validate fixed message · {name}")
        if verdict and verdict["allowed"]:
            fixed[name] = {"text": message, "sha256": vn.content_hash(message), "guard": verdict}
    state["prevalidated"] = fixed
    response = gate(models, action, text, meta, state, "Greeting")
    if not response["approved"] or response["fail_closed"]:
        state["status"] = "guard_unavailable"
        save(collection, state, 0)
        return jsonify(error="Superlinked Qwen3Guard is unavailable, so no dynamic speech can be approved. The "
                             "negotiation did not start.", session_id=session_id), 503
    state["responses"].append(response)
    state["dialogue"].append({"role": "buyer", "text": response["text"], "response_id": response["response_id"]})
    saved = save(collection, state, 0)
    agent.record_event(db, tender_id, "negotiation_started",
                       f"Validated voice negotiation started with {SUPPLIER_BY_ID[supplier_id]['name']} "
                       f"({state['aliases']['supplier']}, {state['lines'][0]['alias']}).",
                       actor_type="agent", actor="BidTrust negotiation assistant", result="started",
                       bid={"bid_id": state["submission_id"], "supplier_id": supplier_id},
                       evidence={"session_id": session_id, "aliases": state["aliases"], "language": language,
                                 "original_reference": (original or {}).get("reference")}, key=f"{session_id}:started")
    return jsonify(session=public(saved), response=speakable(response)), 201


def speakable(response):
    out = {key: response.get(key) for key in ("response_id", "approved", "fail_closed", "text", "sha256", "state_version")}
    checks = response.get("checks") or {}
    out["checks"] = {name: {"status": value.get("status"), "issues": (value.get("issues") or [])[:3]}
                     for name, value in checks.items()}
    replaced = (response.get("validation") or {}).get("replaced") or (response.get("validation") or {}).get("guard_rejected")
    if replaced:
        out["blocked_candidate"] = {"reason": (replaced.get("reason") or [str((replaced.get("verdict") or {}).get("verdict"))])[:3]}
    out["phrasing"] = {key: (response.get("phrasing") or {}).get(key) for key in ("used", "model", "rejected")}
    return out


@negotiation_bp.get("/<session_id>")
def read_session(session_id):
    session = get_db().negotiation_sessions.find_one({"_id": session_id})
    if not session:
        return jsonify(error="Negotiation not found."), 404
    return jsonify(public(session))


@negotiation_bp.post("/<session_id>/turns")
@inference_guard("negotiation-turn")
def turn(session_id):
    if not origin_ok():
        return jsonify(error="Negotiation turns are restricted to a configured app origin."), 403
    received = perf_counter()
    db = get_db()
    collection = db.negotiation_sessions
    session = collection.find_one({"_id": session_id})
    if not session:
        return jsonify(error="Negotiation not found."), 404
    form = request.form if request.files else (request.get_json(silent=True) or {})
    try:
        expected = int(form.get("expected_version"))
    except (TypeError, ValueError):
        return jsonify(error="Send expected_version with every turn."), 400
    if session["status"] != "active":
        return jsonify(error=f"The negotiation is {session['status'].replace('_', ' ')}; no further speech is generated.",
                       status=session["status"]), 409
    if datetime.fromisoformat(session["expires_at"]) < now():
        collection.update_one({"_id": session_id, "status": "active"}, {"$set": {"status": "expired"}})
        return jsonify(error="The negotiation session expired.", status="expired"), 409
    if session["version"] != expected:
        return jsonify(error="A newer turn was already processed; this reply would be stale.",
                       version=session["version"]), 409
    models = DemoModels(trace_into(collection, session_id))
    timings = {}
    number = len(session["turns"]) + 1
    upload = request.files.get("audio")
    source = "audio"
    stats, audio, prompt = {}, None, whisper_prompt(session)
    client = {key: form.get(key) for key in ("endpoint_ms", "speech_ms", "barge_in", "voiced_ms", "rms_dbfs",
                                             "during_buyer_speech", "context_rate", "segment_ms") if form.get(key) is not None}
    buyer_recent = [row.get("text") or "" for row in (session.get("responses") or [])[-2:]]
    try:
        if upload:
            audio = upload.stream.read(MAX_AUDIO_BYTES + 1)
            kind = audio_format(audio)
            started = perf_counter()
            stats = voice_audio.audio_stats(audio)
            timings["audio_analysis_ms"] = round((perf_counter() - started) * 1000, 1)
            blocked = voice_audio.audio_gate(stats)
            if blocked:
                # Silence or a near-empty segment: no transcription request, no reply, no state change.
                return ignored(collection, session, number, blocked, stats, client, None)
            started = perf_counter()
            transcript = models.transcribe(audio, kind, f"SIE Whisper · supplier turn {number}", prompt=prompt, cached=False)
            timings["transcription_ms"] = round((perf_counter() - started) * 1000, 1)
            text = transcript["text"]
            audio_bytes, digest = len(audio), hashlib.sha256(audio).hexdigest()
        else:
            if session.get("mode") != "transcript_replay":
                return jsonify(error="Live sessions accept supplier audio only; transcript replay needs a replay session."), 400
            text = str(form.get("text") or "").strip()[:2000]
            if not text:
                return jsonify(error="Send the supplier utterance text."), 400
            source, audio_bytes, digest = "transcript_replay", 0, None
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except ModelFailure as error:
        fixed = (session.get("prevalidated") or {}).get("not_heard")
        return jsonify(error=f"Transcription failed: {error}", response={
            "response_id": uuid4().hex, "approved": bool(fixed), "fail_closed": True,
            "text": fixed["text"] if fixed else "", "sha256": fixed["sha256"] if fixed else None,
            "state_version": session["version"]}), 502
    check = voice_audio.transcript_check(text, stats, prompt, buyer_recent)
    if check["action"] == "ignore":
        # Buyer echo, empty text or a stock phrase on near-silent audio: never supplier speech, never a reply.
        return ignored(collection, session, number, check["reason"], stats, client, text)
    state = copy.deepcopy(session)
    state.pop("trace", None)
    state["turns"].append({"n": number, "role": "supplier", "speaker": "supplier", "text": text, "source": source,
                           "at": stamp(), "audio_bytes": audio_bytes, "audio_sha256": digest, "audio": stats,
                           "transcription_ms": timings.get("transcription_ms"), "client": client,
                           "transcript_check": check, "valid": check["valid"]})
    last = state["responses"][-1] if state["responses"] else {}
    if (last.get("action") or {}).get("kind") == "summary":
        # An interrupted summary was not fully heard, so the next "yes" cannot confirm it.
        state["summary_interrupted"] = any(row.get("response_id") == last.get("response_id") and row.get("interrupted")
                                           for row in session.get("speech_events") or [])
    state.pop("speech_events", None)
    started = perf_counter()
    parsed = vn.parse_turn(text, state["pending"], state["lines"])
    timings["parse_ms"] = round((perf_counter() - started) * 1000, 2)
    interpretation, reasoning = None, {"source": "deterministic"}
    if not check["valid"]:
        action, candidate, meta = vn.unheard(state, check["reason"])
        reasoning = {"source": "transcript_rejected", "reason": check["reason"]}
    else:
        state["dialogue"].append({"role": "supplier", "text": text, "turn": number})
        if vn.trivial_answer(text, state["pending"]):
            reasoning = {"source": "deterministic_fast_path", "reason": "bare yes/no to a specific pending question"}
        elif ni.reasoning_enabled():
            started = perf_counter()
            try:
                interpretation, meta_llm = ni.interpret(models, state, text, f"Reasoning · supplier turn {number}")
                reasoning = {"source": "llm", "provider": meta_llm.get("provider"), "model": meta_llm.get("model"),
                             "latency_ms": meta_llm.get("latency_ms"), "usage": meta_llm.get("usage"),
                             "estimated_cost_usd": meta_llm.get("estimated_cost_usd"),
                             "fallback_from": meta_llm.get("fallback_from")}
            except ModelFailure as error:
                reasoning = {"source": "deterministic_fallback", "reason": str(error)[:300]}
            timings["reasoning_ms"] = round((perf_counter() - started) * 1000, 1)
        started = perf_counter()
        action, candidate, meta = vn.respond(state, parsed, interpretation,
                                             "llm" if interpretation is not None else "deterministic")
        timings["state_ms"] = round((perf_counter() - started) * 1000, 2)
    state["turns"][-1]["interpretation"] = json.loads(json.dumps(
        {**reasoning, "result": interpretation}, default=str))
    phrasing = {"used": False}
    if phrasing_enabled() and reasoning.get("source") in ("llm", "deterministic_fast_path", "transcript_rejected") \
            and ni.reasoning_enabled() and action["kind"] in PHRASED_ACTIONS:
        started = perf_counter()
        phrased, phrase_meta = ni.phrase(models, state, action, candidate, meta.get("phrases") or [], meta["allowed"],
                                         f"Phrasing · supplier turn {number}")
        timings["phrasing_ms"] = round((perf_counter() - started) * 1000, 1)
        if phrased:
            ok, reasons = check_phrasing(phrased, action, meta, state, candidate)
            phrasing = {"used": ok, "model": phrase_meta.get("model"), "latency_ms": phrase_meta.get("latency_ms"),
                        "candidate": phrased, "template": candidate, "rejected": None if ok else reasons}
            if ok:
                candidate = phrased
        else:
            phrasing = {"used": False, "error": phrase_meta.get("error")}
    response = gate(models, action, candidate, meta, state, f"Turn {number}")
    timings.update(financial_validation_ms=response["financial_ms"], guard_ms=response["guard_ms"])
    timings["server_total_ms"] = round((perf_counter() - received) * 1000, 1)
    response["turn"] = number
    response["timings"] = timings
    response["phrasing"] = phrasing
    response["reasoning"] = {key: reasoning.get(key) for key in ("source", "provider", "model", "latency_ms")}
    state["turns"][-1]["parsed"] = json.loads(json.dumps({key: parsed.get(key) for key in (
        "amounts", "includes_gst", "gst_pct", "delivery", "payment", "affirm", "deny", "objection", "correction", "final",
        "tentative", "conditional", "alternatives", "award_request", "quantities", "unclassified")}, default=str))
    state["responses"].append(response)
    if response.get("approved") and response.get("text"):
        state["dialogue"].append({"role": "buyer", "text": response["text"], "response_id": response["response_id"]})
    state["dialogue"] = state["dialogue"][-24:]
    saved = save(collection, state, expected)
    if saved is None:
        return jsonify(error="A concurrent turn changed the negotiation; this reply was discarded unspoken."), 409
    if audio is not None and check["valid"]:
        # Supplier-only audio of accepted turns, for the independent post-call verification.
        db.negotiation_audio.insert_one({"session_id": session_id, "turn": number, "sha256": digest, "wav": audio,
                                         "at": stamp(), "stats": stats})
    return jsonify(transcript=text, source=source, response=speakable(response), timings=timings,
                   transcript_check=check, interpretation=response["reasoning"], session=public(saved)), 200


def ignored(collection, session, number, reason, stats, client, text):
    """Record a segment that is not supplier speech (silence, echo) without touching the negotiation state."""
    entry = {"at": stamp(), "after_turn": number - 1, "reason": reason, "audio": stats, "client": client,
             "text": (text or "")[:300]}
    collection.update_one({"_id": session["_id"]}, {"$push": {"ignored_segments": entry}})
    return jsonify(ignored=True, reason=reason, transcript=text, response=None, session=public(session),
                   timings={}), 200


@negotiation_bp.post("/<session_id>/spoken")
def spoken(session_id):
    """Speech evidence from the browser. The spoken text must be the approved text (same hash) for the current state."""
    data = request.get_json(silent=True) or {}
    collection = get_db().negotiation_sessions
    session = collection.find_one({"_id": session_id})
    if not session:
        return jsonify(error="Negotiation not found."), 404
    response = next((row for row in session["responses"] if row["response_id"] == data.get("response_id")), None)
    if response is None:
        return jsonify(error="Unknown response."), 404
    events = session.get("speech_events") or []
    checks = {"hash_matches": data.get("sha256") == response.get("sha256") and vn.content_hash(str(data.get("text") or "")) == response.get("sha256"),
              "current": response.get("state_version") == session["version"],
              "approved": bool(response.get("approved")),
              "duplicate": any(row["response_id"] == response["response_id"] and row.get("phase") == data.get("phase")
                               for row in events)}
    record = {"at": stamp(), "response_id": response["response_id"], "phase": data.get("phase") or "ended",
              "interrupted": bool(data.get("interrupted")), "action": (response.get("action") or {}).get("kind"), **checks,
              **{key: data.get(key) for key in ("started_at", "ended_at", "tts_start_ms", "voice", "speech_api")}}
    # Pushed to its own array: a turn saved concurrently never overwrites speech evidence.
    collection.update_one({"_id": session_id}, {"$push": {"speech_events": record}})
    return jsonify(recorded=True, **checks)


@negotiation_bp.post("/<session_id>/end")
@inference_guard("negotiation-verify")
def end(session_id):
    if not origin_ok():
        return jsonify(error="Ending a negotiation is restricted to a configured app origin."), 403
    db = get_db()
    collection = db.negotiation_sessions
    recording = request.files.get("recording")
    audio = recording.stream.read(MAX_AUDIO_BYTES + 1) if recording else None
    if audio is not None:
        try:
            kind = audio_format(audio)
        except ValueError as error:
            return jsonify(error=str(error)), 400
    session = collection.find_one_and_update(
        {"_id": session_id, "status": {"$in": ["active", "paused_guard", "expired"]}},
        {"$set": {"status": "ended", "ended_at": stamp(), "verification": {"state": "queued"}}},
        return_document=ReturnDocument.AFTER)
    if session is None:
        existing = collection.find_one({"_id": session_id})
        if not existing:
            return jsonify(error="Negotiation not found."), 404
        # Duplicate completion event: nothing is processed twice.
        return jsonify(duplicate=True, session=public(existing)), 200
    enqueue(verify, db, session_id, (audio, kind) if audio is not None else None)
    return jsonify(duplicate=False, session=public(session)), 202


def verify(db, session_id, recording):
    """Post-call: independent SIE Whisper pass, reconciliation, final financial check, then the quotation revision."""
    collection = db.negotiation_sessions
    session = collection.find_one({"_id": session_id})
    models = DemoModels(trace_into(collection, session_id))
    result = {"state": "running", "started_at": stamp()}
    collection.update_one({"_id": session_id}, {"$set": {"verification": result}})
    live_texts = [turn["text"] for turn in session["turns"] if turn.get("role") == "supplier" and turn.get("valid", True)]
    # Supplier-only audio: the accepted supplier turns, concatenated in order. The browser's full microphone stream
    # also contains the buyer's synthesized speech (echo), so it is never used to extract supplier offers.
    segments = list(db.negotiation_audio.find({"session_id": session_id}, {"wav": 1, "turn": 1}).sort("turn", 1))
    supplier_audio = voice_audio.concatenate([bytes(row["wav"]) for row in segments]) if segments else None
    result["audio_source"] = ("supplier turns only" if supplier_audio else
                              "browser full recording (mixed buyer and supplier audio)" if recording is not None else None)
    result["audio_segments"] = len(segments)
    independent = None
    try:
        audio_input = (supplier_audio, "wav") if supplier_audio else recording
        if audio_input is not None:
            started = perf_counter()
            full = models.transcribe(audio_input[0], audio_input[1], "SIE Whisper · supplier-only call audio (independent)",
                                     cached=False)
            independent = full["text"]
            looped = voice_audio.repetition(independent)
            if looped and segments:
                # A looping long-form transcript is unusable; transcribe the supplier turns individually instead.
                parts = []
                for row in segments:
                    part = models.transcribe(bytes(row["wav"]), "wav", f"SIE Whisper · independent turn {row['turn']}", cached=False)
                    parts.append(part["text"])
                result["independent_method"] = f"per-turn (full-call transcript looped: {looped})"
                independent = " ".join(parts)
            else:
                result["independent_method"] = "full supplier-only call"
            result["sie_transcript"] = independent
            result["sie_transcription_ms"] = round((perf_counter() - started) * 1000, 1)
            result["reconciliation"] = vn.reconcile(live_texts, independent)
        elif session.get("mode") == "transcript_replay":
            result["reconciliation"] = {"agree": None, "reason": "Transcript replay: no audio to verify independently."}
        else:
            result["reconciliation"] = {"agree": False, "reason": "No supplier audio was stored for verification."}
    except ModelFailure as error:
        result["reconciliation"] = {"agree": False, "reason": f"Independent transcription failed: {error}"}
    result["provenance"] = json.loads(json.dumps(vn.verify_provenance(session, independent) if independent is not None
                                                 else {"supported": None, "fields": vn.provenance(session)}, default=str))
    terms, reason = vn.revision_terms_from_state(session)
    final = None
    if terms:
        line = terms["lines"][0]
        amounts = financial.line_amounts(line["quantity"], line["unit_price_inr"], line["gst_pct"], line["price_includes_gst"])
        ceiling = (session.get("requirements") or {}).get("ceiling")
        check = financial.ceiling_compliance(ceiling, amounts["net_paise"], amounts["gross_paise"]) if ceiling else None
        final = {"net_paise": amounts["net_paise"], "gst_paise": amounts["gst_paise"], "gross_paise": amounts["gross_paise"],
                 "ceiling": check["status"] if check else "no_ceiling",
                 "delivery_ok": terms["delivery_days"] is not None and terms["delivery_days"] <= session["requirements"]["max_delivery_days"],
                 "payment_ok": terms["payment_days"] is not None and terms["payment_days"] >= session["requirements"]["payment"]["days"]}
        original = session.get("original") or {}
        if original.get("gross_paise") is not None and original.get("net_paise") is not None:
            difference_gross = original["gross_paise"] - amounts["gross_paise"]
            difference_net = original["net_paise"] - amounts["net_paise"]
            final["comparison"] = ("improved" if difference_gross > 0 else "unchanged" if difference_gross == 0
                                   else "less_favourable")
            final["original_gross_paise"] = original["gross_paise"]
            if difference_gross >= 0:
                final["savings_gross_paise"] = difference_gross
                final["savings_net_paise"] = difference_net
                final["reduction_pct"] = financial.percentage(difference_net, original["net_paise"])
            else:
                # Failure follow-up: a higher negotiated price is never presented as savings.
                final["increase_gross_paise"] = -difference_gross
                final["increase_net_paise"] = -difference_net
    result["final_offer"] = final
    reconciled = (result["reconciliation"] or {}).get("agree")
    supported = (result.get("provenance") or {}).get("supported")
    result["checks"] = {
        "conversational_grounding": "verified" if terms else "failed",
        "independent_transcript": "verified" if supported else "not_applicable" if session.get("mode") == "transcript_replay"
        else "failed",
        "financial": "verified" if final else "not_applicable",
        "tender_policy": ("verified" if final and final["ceiling"] != "exceeds" and final["delivery_ok"] and final["payment_ok"]
                          else "failed" if final else "not_applicable"),
    }
    revision = None
    if not terms:
        result["revision"] = {"status": "not_created", "reason": reason}
    elif session.get("mode") == "transcript_replay":
        result["revision"] = {"status": "not_created", "reason": "Transcript replay sessions never change a quotation."}
    elif supported is not True:
        missing = [row["field"] for row in (result.get("provenance") or {}).get("fields") or [] if row.get("independent") is False]
        result["revision"] = {"status": "needs_review", "reason": "The independent supplier-only transcript does not support "
                                                                  f"every confirmed field ({', '.join(missing) or 'no audio'}).",
                              "differences": (result["reconciliation"] or {}).get("differences"), "unsupported": missing}
    elif final["ceiling"] == "exceeds" or not final["delivery_ok"] or not final["payment_ok"]:
        result["revision"] = {"status": "not_created", "reason": "The confirmed offer does not meet the tender terms."}
    elif final.get("comparison") == "less_favourable":
        result["revision"] = {"status": "not_created",
                              "reason": "The negotiated offer is higher than the supplier's existing quotation, which "
                                        "remains active. No revision was created and no savings are reported."}
    else:
        try:
            revision = create_revision_from_terms(db, session_id, session.get("submission_id"), terms)
        except (ModelFailure, ValueError, KeyError, TypeError) as error:
            revision = {"status": "not_created", "reason": f"The revised quotation could not be created: {error}"}
        result["revision"] = revision
    result.update(state="completed", finished_at=stamp())
    collection.update_one({"_id": session_id}, {"$set": {"verification": json.loads(json.dumps(result, default=str))}})
    agent.record_event(
        db, session["tender_id"], "negotiation_verified",
        ("Validated negotiation verified; a revised quotation was created and is being re-evaluated by the agents."
         if (revision or {}).get("status") == "created" else
         f"Validated negotiation ended without a quotation revision: {result['revision'].get('reason')}"),
        actor_type="agent", actor="BidTrust negotiation assistant",
        bid={"bid_id": session.get("submission_id"), "supplier_id": session.get("supplier_id")},
        result=(revision or result["revision"]).get("status"),
        evidence={"session_id": session_id, "reconciled": reconciled, "final_offer": final,
                  "outcome": session.get("outcome"), "revision": result["revision"]}, key=f"{session_id}:verified")
    agent.wake()
