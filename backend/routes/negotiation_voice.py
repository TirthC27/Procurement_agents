"""Validated live negotiation: Deepgram streaming transcription and a pre-speech gate before any buyer speech.

Default path: the browser streams microphone PCM to `/<id>/stream` (WebSocket); the backend relays it to Deepgram Flux
(English) or Nova-3 (Hindi, Hinglish), which detects the supplier's turns. At each end of turn the backend keeps the
transcript and the turn's audio and gives the browser an opaque turn token; the browser submits that token to
`/<id>/turns`. Every reply passed the financial engine, the commercial/confidentiality/authority checks and SIE Qwen3Guard
before it is returned, and the browser plays only that approved text as Deepgram Aura-2 audio from `/<id>/speech/...`.
Fallback path: the browser uploads one VAD-endpointed utterance (Deepgram Nova-3 pre-recorded, then SIE Whisper).
A Guard failure or outage returns no dynamic speech (fail closed); a fixed message validated at session start is used.
"""
import copy
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import perf_counter
from uuid import uuid4

from flask import Blueprint, Response, jsonify, request, stream_with_context
from pymongo import ReturnDocument

import os

import agent
import deepgram_voice as dg
import elevenlabs_voice as el
import financial
import negotiation_intelligence as ni
import speech_text
import voice_agent as va
import voice_audio
import voice_negotiation as vn
from database import get_db
from demo_data import PRODUCT_BY_ID, SUPPLIER_BY_ID
from demo_models import DemoModels, ModelFailure
from negotiation import create_revision_from_terms, evaluated_quote, supplier_submission
from procurement import procurement_tender
from routes.demo import enqueue, worker_instance
from spend_guard import access_check, inference_guard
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


def guard_speech(models, text, speech, stage):
    """Guard the exact spoken form and, when normalization changed it, the validated display text as well. Both must be
    safe. The two calls run one after the other, spoken form first: SIE served two concurrent Guard calls in a median
    1,066 ms against 761 ms sequentially (evaluation/deepgram-voice/probe_guard.py), and an unsafe spoken form ends the
    check without the second call."""
    if speech == text:
        return guard_text(models, speech, stage)
    spoken_verdict, spoken_error = guard_text(models, speech, f"{stage} (spoken form)")
    if spoken_error:
        return None, spoken_error
    if not spoken_verdict["allowed"]:
        return {**spoken_verdict, "checked": "spoken form"}, None
    text_verdict, text_error = guard_text(models, text, f"{stage} (display text)")
    if text_error:
        return None, text_error
    if not text_verdict["allowed"]:
        return {**text_verdict, "checked": "display text"}, None
    return {**spoken_verdict, "checked": "spoken form and display text",
            "duration_ms": round((spoken_verdict.get("duration_ms") or 0) + (text_verdict.get("duration_ms") or 0), 1)}, None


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


def stt_provider():
    """Supplier-turn STT for uploaded utterances: 'deepgram' (Nova-3 pre-recorded, the default when DEEPGRAM_API_KEY is
    set), 'scribe' (ElevenLabs Scribe v3, explicit opt-in only) or 'sie' (SIE Whisper). NEGOTIATION_STT overrides. Unit
    tests default to SIE (their transcription is mocked on DemoModels)."""
    configured = (os.getenv("NEGOTIATION_STT") or "").strip().lower()
    if configured:
        if configured == "scribe" and el.configured():
            return "scribe"
        if configured == "deepgram" and dg.configured():
            return "deepgram"
        return "sie"
    import sys
    if any(word in " ".join(sys.argv).lower() for word in ("unittest", "pytest")):
        return "sie"
    return "deepgram" if dg.configured() else "sie"


def speaker():
    """The TTS provider module for approved replies: Deepgram by default, ElevenLabs only when NEGOTIATION_TTS=elevenlabs,
    else None (no server speech)."""
    if dg.tts_enabled():
        return dg
    if el.tts_enabled():
        return el
    return None


def speaker_config(language="en"):
    tts = speaker()
    return tts.public_config(language) if tts is not None else dg.public_config(language)


def transcribe_turn(models, audio, kind, language, number, prompt):
    """(result, record). Deepgram Nova-3 (or Scribe when explicitly selected) first; on a provider failure SIE Whisper
    transcribes the same audio and the fallback is recorded (never silent)."""
    record = {"provider": None, "model": None, "fallback_from": None}
    if stt_provider() == "deepgram":
        started = perf_counter()
        try:
            result = dg.transcribe(audio, filename=f"turn.{kind}", language=language)
            record.update(provider="Deepgram", model=result["model"], request_id=result.get("request_id"),
                          language_code=result.get("language_code"), confidence=result.get("confidence"))
            models.trace({"stage": f"Deepgram {result['model']} · supplier turn {number}", "provider": "Deepgram",
                          "model": result["model"], "status": "completed", "duration_ms": round((perf_counter() - started) * 1000),
                          "request_id": result.get("request_id"), "output": {"text": result["text"][:200]}})
            if result["text"]:
                return {"text": result["text"]}, record
            raise ModelFailure("Deepgram did not return intelligible speech for this turn.")
        except dg.DeepgramError as error:
            record["fallback_from"] = error.to_dict()
            models.trace({"stage": f"Deepgram · supplier turn {number}", "provider": "Deepgram", "status": "error",
                          "error": str(error)})
    if stt_provider() == "scribe":
        started = perf_counter()
        try:
            result = el.transcribe(audio, filename=f"turn.{kind}", language=language, keyterms=False)
            record.update(provider="ElevenLabs", model=result["model"], request_id=result.get("request_id"),
                          language_code=result.get("language_code"), language_probability=result.get("language_probability"))
            models.trace({"stage": f"ElevenLabs Scribe · supplier turn {number}", "provider": "ElevenLabs",
                          "model": result["model"], "status": "completed", "duration_ms": round((perf_counter() - started) * 1000),
                          "request_id": result.get("request_id"), "output": {"text": result["text"][:200]}})
            return {"text": result["text"]}, record
        except el.ElevenLabsError as error:
            record["fallback_from"] = error.to_dict()
            models.trace({"stage": f"ElevenLabs Scribe · supplier turn {number}", "provider": "ElevenLabs",
                          "model": el.stt_model(), "status": "error", "error": str(error)})
    result = models.transcribe(audio, kind, f"SIE Whisper · supplier turn {number}", prompt=prompt, cached=False)
    record.update(provider="Superlinked SIE", model=models.whisper_model)
    return result, record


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


def spoken_form(text, state):
    """(speech text, normalization record). Pronunciation normalization runs before Guard; if the spoken form would
    not re-read to exactly the validated numbers, the validated text itself is spoken."""
    if (state.get("tts") or {}).get("provider") not in ("Deepgram", "ElevenLabs"):
        return text, {"applied": False, "reason": "browser speech reads the validated text"}
    speech = speech_text.for_speech(text, state["language"])
    preserved = speech_text.numbers_preserved(text, speech)
    if not preserved:
        speech = text
    return speech, {"applied": speech != text, "numbers_preserved": preserved}


def gate(models, action, text, meta, state, stage, validation=None):
    """Pre-speech gate. Returns the approved response record (or a fail-closed record).

    Order: grounding + financial + policy + authority (vn.validate, or the agent's conversation checks) ->
    pronunciation normalization (numbers preserved) -> SIE Qwen3Guard on the exact spoken text -> sha256 of that text.
    The spoken text is what the TTS provider receives; nothing rewrites it afterwards."""
    started = perf_counter()
    validation = validation or vn.validate(action, text, meta, state)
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
    speech, normalization = spoken_form(text, state)
    if speaker() is dg and prefetch_enabled():
        dg.warm_up_async()  # synthesis starts right after Guard; refresh the pooled TTS connection in parallel
    verdict, error = guard_speech(models, text, speech, f"{stage} · SIE Qwen3Guard")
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
        speech, normalization = spoken_form(text, state)
        verdict, error = guard_speech(models, text, speech, f"{stage} · SIE Qwen3Guard (replacement)")
    if error is not None or verdict is None or not verdict["allowed"]:
        fallback = (state.get("prevalidated") or {}).get("fallback")
        state["status"] = "paused_guard"
        if state["counteroffers"] and state["counteroffers"][-1].get("status") == "proposed":
            state["counteroffers"].pop()
        return {"response_id": uuid4().hex, "approved": bool(fallback), "fail_closed": True,
                "text": fallback["text"] if fallback else "", "sha256": fallback["sha256"] if fallback else None,
                "speech": (fallback.get("speech") or fallback["text"]) if fallback else "",
                "speech_sha256": fallback.get("speech_sha256") if fallback else None,
                "candidate": candidate, "action": {"kind": "fallback_unverified"},
                "validation": json.loads(json.dumps(validation, default=str)),
                "checks": check_summary(validation, verdict, error or "Guard did not approve the reply."),
                "guard": {"error": error, "verdict": verdict, "prevalidated_fallback": bool(fallback)},
                "financial_ms": financial_ms, "guard_ms": None, "state_version": state["version"] + 1, "at": stamp()}
    vn.mark_communicated(state, action)
    return {"response_id": uuid4().hex, "approved": True, "fail_closed": False, "text": text, "speech": speech,
            "sha256": vn.content_hash(text), "speech_sha256": vn.content_hash(speech), "normalization": normalization,
            "candidate": candidate, "action": json.loads(json.dumps(action, default=str)), "validation":
            json.loads(json.dumps(validation, default=str)), "checks": check_summary(validation, verdict, None),
            "guard": verdict, "financial_ms": financial_ms,
            "guard_ms": verdict.get("duration_ms"), "state_version": state["version"] + 1, "at": stamp(),
            "figures": [{**figure, "amount": str(figure["amount"])} for figure in meta["figures"]]}


def save(collection, session, expected_version):
    """Conditional write of the authoritative state (optimistic version check). Provider traces are kept."""
    session["version"] = expected_version + 1
    document = json.loads(json.dumps({key: value for key, value in session.items()
                                      if key not in ("_id", "trace", "speech_events", "ignored_segments", "tts_events",
                                                     "stream_events")}, default=str))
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
    agentic = va.enabled()
    reasoning = (va.configured() if agentic else ni.configured_models()) if ni.reasoning_enabled() else []
    provider = stt_provider()
    streaming = dg.streaming_enabled() and data.get("replay") is not True
    state.update(submission_id=(bid or {}).get("bid_id"), created_at=stamp(), worker_instance=worker_instance,
                 expires_at=(now() + timedelta(minutes=SESSION_MINUTES)).isoformat(), trace=[],
                 mode="live_audio" if data.get("replay") is not True else "transcript_replay",
                 stt={"provider": "Deepgram" if streaming or provider == "deepgram" else "ElevenLabs" if provider == "scribe"
                      else "Superlinked SIE", "model": None, "streaming": streaming,
                      "streaming_model": dg.stt_model(language) if streaming else None,
                      "streaming_language": dg.stt_language(language) if streaming else None,
                      "turn_detection": ("Deepgram Flux native end of turn (EagerEndOfTurn drafts)" if dg.stt_model(language).startswith("flux-")
                                         else "Deepgram Nova-3 endpointing + UtteranceEnd") if streaming else "browser VAD",
                      "level": "streaming turn" if streaming else "turn (VAD-endpointed utterance)",
                      "upload_fallback": {"deepgram": "Deepgram Nova-3 pre-recorded, then Superlinked SIE Whisper",
                                          "scribe": "ElevenLabs Scribe, then Superlinked SIE Whisper"}.get(provider, "Superlinked SIE Whisper"),
                      "fallback": "browser VAD upload (Deepgram Nova-3 pre-recorded, then SIE Whisper)" if streaming
                      else "Superlinked SIE Whisper" if provider in ("deepgram", "scribe") else None,
                      "prompt": os.getenv("NEGOTIATION_STT_PROMPT", "none") if provider == "sie" else "language hints only",
                      "independent_verification": "Superlinked SIE Whisper (separate provider)"},
                 reasoning={"primary": reasoning[0] if reasoning else None, "fallback": reasoning[1] if len(reasoning) > 1 else None,
                            "enabled": bool(reasoning), "architecture": "single conversational agent" if agentic and reasoning
                            else "interpretation + deterministic next action",
                            "phrasing": phrasing_enabled() and bool(reasoning) and not agentic,
                            "deterministic_fallback": True},
                 tts={**speaker_config(language), "text_source": "approved spoken text only",
                      "fallback": "none: a provider error is shown and the reply is not spoken by another voice"})
    collection = db.negotiation_sessions
    collection.insert_one(json.loads(json.dumps(state, default=str)))
    models = DemoModels(trace_into(collection, session_id))
    state["stt"]["model"] = (state["stt"]["streaming_model"] if streaming else dg.prerecorded_model() if provider == "deepgram"
                             else el.stt_model() if provider == "scribe" else models.whisper_model)
    if speaker() is dg:
        import threading
        threading.Thread(target=dg.warm_up, daemon=True).start()
    action, text, meta = (va.greeting if agentic and reasoning else vn.greeting)(state)
    fixed = {}
    for name, message in (("fallback", vn.FALLBACK[language]), ("not_heard", NOT_HEARD[language])):
        speech, _ = spoken_form(message, state)
        verdict, error = guard_text(models, speech, f"Pre-validate fixed message · {name}")
        if verdict and verdict["allowed"]:
            fixed[name] = {"text": message, "speech": speech, "sha256": vn.content_hash(message),
                           "speech_sha256": vn.content_hash(speech), "guard": verdict}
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
    start_prefetch(collection, session_id, response, language)
    return jsonify(session=public(saved), response=speakable(response)), 201


def speakable(response):
    out = {key: response.get(key) for key in ("response_id", "approved", "fail_closed", "text", "sha256", "state_version")}
    out["speech"] = response.get("speech") or response.get("text")
    out["speech_sha256"] = response.get("speech_sha256") or response.get("sha256")
    out["action"] = (response.get("action") or {}).get("kind")
    out["agent"] = {key: (response.get("agent") or {}).get(key) for key in ("model", "provider", "repair", "fallback")} \
        if response.get("agent") else None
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


def recent_buyer_texts(session, count=3):
    """The buyer's last replies, display text and spoken form, as echo references. The microphone picks up the spoken
    form ("one hundred and twelve", "Bid Trust"), which shares few words with the digits of the display text."""
    out = []
    for row in (session.get("responses") or [])[-count:]:
        out.append(row.get("text") or "")
        if row.get("speech") and row.get("speech") != row.get("text"):
            out.append(row["speech"])
    return out


def take_stream_turn(token, session_id):
    """The server-held streaming turn for this single-use token (see routes/negotiation_stream.py), or None."""
    from routes.negotiation_stream import take_stream_turn as take
    return take(token, session_id)


CLIENT_FIELDS = ("endpoint_ms", "speech_ms", "barge_in", "voiced_ms", "rms_dbfs", "during_buyer_speech", "context_rate",
                 "segment_ms", "client_turn_id", "capture_started_at", "capture_ended_at", "peak_dbfs", "clipped_pct",
                 "eot_ms", "stream_turn_index", "speech_end_at", "transport")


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
    token = form.get("stream_turn")
    source = "audio"
    stats, audio, prompt = {}, None, whisper_prompt(session)
    client = {key: str(form.get(key))[:64] for key in CLIENT_FIELDS if form.get(key) is not None}
    buyer_recent = recent_buyer_texts(session)
    stt_record, echo_removed, draft = None, [], None
    try:
        if token:
            # Streaming path: the transcript and audio were captured on the server from the Deepgram stream; the browser
            # only holds an opaque token, so it can never supply supplier words itself.
            held = take_stream_turn(str(token), session_id)
            if held is None:
                return jsonify(error="Unknown, expired or already used stream turn."), 404
            audio, stats, stt_record, draft = held.wav, held.stats, held.stt, held.draft
            source = "stream"
            timings["transcription_ms"] = 0.0  # the final transcript arrived with Deepgram's end of turn
            timings["eot_ms"] = held.eot_ms
            text, echo_removed = voice_audio.strip_buyer_echo(held.transcript, buyer_recent)
            audio_bytes, digest = (len(audio), hashlib.sha256(audio).hexdigest()) if audio else (0, None)
        elif upload:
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
            transcript, stt_record = transcribe_turn(models, audio, kind, session["language"], number, prompt)
            timings["transcription_ms"] = round((perf_counter() - started) * 1000, 1)
            text, echo_removed = voice_audio.strip_buyer_echo(transcript["text"], buyer_recent)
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
        if "did not return intelligible speech" in str(error):
            return ignored(collection, session, number, "no speech recognized", stats, client, "")
        return jsonify(error=f"Transcription failed: {error}", response={
            "response_id": uuid4().hex, "approved": bool(fixed), "fail_closed": True,
            "text": fixed["text"] if fixed else "", "speech": (fixed.get("speech") or fixed["text"]) if fixed else "",
            "sha256": fixed["sha256"] if fixed else None, "speech_sha256": (fixed or {}).get("speech_sha256"),
            "state_version": session["version"]}), 502
    check = voice_audio.transcript_check(text, stats, prompt, buyer_recent)
    if check["action"] == "ignore":
        # Buyer echo, empty text or a stock phrase on near-silent audio: never supplier speech, never a reply.
        if draft is not None:
            draft.discard("transcript ignored")
        return ignored(collection, session, number, check["reason"], stats, client, text)
    result = None
    if draft is not None:
        result = draft.result_for(session, text, check["valid"])
        timings["speculative"] = draft.report()
    if result is None:
        result = compute_turn(models, session, number, text, source, audio_bytes, digest, stats, client, stt_record,
                              echo_removed, check, f"Turn {number}")
    state, response = result["state"], result["response"]
    state["turns"][-1]["client"] = client
    if stt_record is not None:
        # A draft carries the eager-time record; the end-of-turn record (trigger, eot_ms) is the authoritative one.
        state["turns"][-1]["stt"] = stt_record
        response["stt"] = stt_record
    response["client_turn_id"] = client.get("client_turn_id")
    timings.update(result["timings"])
    timings["server_total_ms"] = round((perf_counter() - received) * 1000, 1)
    response["timings"] = timings
    saved = save(collection, state, expected)
    if saved is None:
        return jsonify(error="A concurrent turn changed the negotiation; this reply was discarded unspoken."), 409
    if audio is not None and check["valid"]:
        # Supplier-only audio of accepted turns, for the independent post-call verification.
        db.negotiation_audio.insert_one({"session_id": session_id, "turn": number, "sha256": digest, "wav": audio,
                                         "at": stamp(), "stats": stats})
    start_prefetch(collection, session_id, response, state["language"])
    return jsonify(transcript=text, source=source, response=speakable(response), timings=timings,
                   transcript_check=check, interpretation=response["reasoning"], stt=stt_record,
                   echo_removed=echo_removed, turn_id=response["turn_id"], session=public(saved)), 200


def compute_turn(models, session, number, text, source, audio_bytes, digest, stats, client, stt_record, echo_removed,
                 check, stage):
    """The reply to one supplier turn, computed on a copy of the session (nothing is saved here): undelivered-reply
    evidence -> parse -> conversational agent (or the deterministic engine) -> pre-speech gate. Used by the /turns
    request and by speculative drafts started at Deepgram's EagerEndOfTurn."""
    session_id = session["_id"]
    timings = {}
    if speaker() is dg and prefetch_enabled():
        dg.warm_up_async()  # the reply is synthesized ~2-4 s from now; keep the TTS connection open for it
    state = copy.deepcopy(session)
    state.pop("trace", None)
    apply_undelivered(state)
    state["turns"].append({"n": number, "role": "supplier", "speaker": "supplier", "text": text, "source": source,
                           "at": stamp(), "audio_bytes": audio_bytes, "audio_sha256": digest, "audio": stats,
                           "transcription_ms": 0.0 if source == "stream" else None, "client": client,
                           "turn_id": f"{session_id}:{number}", "stt": stt_record, "echo_removed": echo_removed,
                           "transcript_check": check, "valid": check["valid"]})
    last = state["responses"][-1] if state["responses"] else {}
    if (last.get("action") or {}).get("kind") == "summary":
        # An interrupted summary was not fully heard, so the next "yes" cannot confirm it.
        state["summary_interrupted"] = bool(state.get("summary_interrupted")) or any(
            row.get("response_id") == last.get("response_id") and (row.get("interrupted") or row.get("phase") == "cancelled")
            for row in session.get("speech_events") or [])
    state.pop("speech_events", None)
    started = perf_counter()
    parsed = vn.parse_turn(text, state["pending"], state["lines"])
    timings["parse_ms"] = round((perf_counter() - started) * 1000, 2)
    interpretation, reasoning = None, {"source": "deterministic"}
    agent_info, agent_validation = None, None
    if not check["valid"]:
        action, candidate, meta = vn.unheard(state, check["reason"])
        reasoning = {"source": "transcript_rejected", "reason": check["reason"]}
    elif va.enabled():
        # Single conversational agent: one model call understands the turn and writes the reply (see voice_agent).
        state["dialogue"].append({"role": "supplier", "text": text, "turn": number})
        started = perf_counter()
        try:
            action, candidate, meta, agent_validation, agent_info = va.turn(models, state, text, parsed,
                                                                            f"Agent · supplier turn {number}")
            calls = agent_info.get("calls") or []
            first = calls[0] if calls else {}
            reasoning = {"source": "agent" if not agent_info.get("fallback") else "agent_then_deterministic",
                         "provider": first.get("provider"), "model": first.get("model"),
                         "latency_ms": round(sum(call.get("latency_ms") or 0 for call in calls), 1), "calls": calls,
                         "fallback_from": first.get("fallback_from")}
            interpretation = (agent_info.get("decision") or {}) | {"repair": agent_info.get("repair")}
        except ModelFailure as error:
            # Every agent model failed: the deterministic engine answers (fully validated); nothing is invented.
            reasoning = {"source": "deterministic_fallback", "reason": str(error)[:300]}
            action, candidate, meta = vn.respond(state, parsed, None, "deterministic")
        timings["reasoning_ms"] = round((perf_counter() - started) * 1000, 1)
        state["last_delivery_note"] = None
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
    if phrasing_enabled() and not va.enabled() and reasoning.get("source") in ("llm", "deterministic_fast_path", "transcript_rejected") \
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
    response = gate(models, action, candidate, meta, state, stage, validation=agent_validation)
    timings.update(financial_validation_ms=response["financial_ms"], guard_ms=response["guard_ms"])
    response["turn"] = number
    response["turn_id"] = f"{session_id}:{number}"
    response["client_turn_id"] = client.get("client_turn_id")
    response["phrasing"] = phrasing
    response["reasoning"] = {key: reasoning.get(key) for key in ("source", "provider", "model", "latency_ms")}
    if agent_info:
        response["agent"] = {"model": reasoning.get("model"), "provider": reasoning.get("provider"),
                             "repair": (agent_info.get("repair") or {}).get("reason"), "fallback": agent_info.get("fallback"),
                             "heard": (agent_info.get("decision") or {}).get("heard"),
                             "request_ids": [call.get("request_id") for call in agent_info.get("calls") or []]}
    response["stt"] = stt_record
    state["turns"][-1]["parsed"] = json.loads(json.dumps({key: parsed.get(key) for key in (
        "amounts", "includes_gst", "gst_pct", "delivery", "payment", "affirm", "deny", "objection", "correction", "final",
        "tentative", "conditional", "alternatives", "award_request", "quantities", "unclassified")}, default=str))
    state["responses"].append(response)
    if response.get("approved") and response.get("text"):
        state["dialogue"].append({"role": "buyer", "text": response["text"], "response_id": response["response_id"]})
    state["dialogue"] = state["dialogue"][-24:]
    return {"state": state, "response": response, "timings": timings}


def apply_undelivered(state):
    """Apply playback evidence for replies that were not (fully) heard: an unheard counteroffer is not communicated, an
    interrupted summary cannot be confirmed, and the dialogue memory records what the supplier actually heard."""
    for entry in state.get("undelivered") or []:
        response = next((row for row in state.get("responses") or [] if row["response_id"] == entry["response_id"]), {})
        if entry.get("counteroffer_unheard"):
            for row in state.get("counteroffers") or []:
                if row.get("status") == "pending_response" and row.get("communicated_turn") == response.get("turn", entry.get("turn")):
                    row.update(status="not_communicated", outcome="not_communicated")
                    vn._transition(state, "counteroffer", row.get("id"), "pending_response", "not_communicated",  # noqa: SLF001
                                   entry.get("note"))
        if (response.get("action") or {}).get("kind") == "summary":
            state["summary_interrupted"] = True
        for row in state.get("dialogue") or []:
            if row.get("response_id") == entry["response_id"]:
                row["note"] = entry.get("note")
    state["undelivered"] = []


def ignored(collection, session, number, reason, stats, client, text):
    """Record a segment that is not supplier speech (silence, echo) without touching the negotiation state."""
    entry = {"at": stamp(), "after_turn": number - 1, "reason": reason, "audio": stats, "client": client,
             "text": (text or "")[:300]}
    collection.update_one({"_id": session["_id"]}, {"$push": {"ignored_segments": entry}})
    return jsonify(ignored=True, reason=reason, transcript=text, response=None, session=public(session),
                   timings={}), 200


def delivered_portion(response, data):
    """(delivery, heard prefix) of a buyer reply from browser playback evidence: 'full', 'partial' or 'none'."""
    speech = response.get("speech") or response.get("text") or ""
    phase = data.get("phase")
    started = bool(data.get("started_at")) or phase == "ended"
    if phase == "cancelled" and not data.get("started_at"):
        return "none", ""
    if not data.get("interrupted"):
        return "full", speech
    try:
        played, total = float(data.get("played_ms") or 0), float(data.get("audio_ms") or 0)
    except (TypeError, ValueError):
        played, total = 0.0, 0.0
    if not started or played <= 0:
        return "none", ""
    if total <= 0 or played >= total * 0.97:
        return "full", speech
    cut = int(len(speech) * played / total)
    prefix = speech[:cut].rsplit(" ", 1)[0] if " " in speech[:cut] else speech[:cut]
    return "partial", prefix


def counteroffer_heard(response, prefix):
    """True when the counteroffer figure's spoken words lie inside the delivered prefix."""
    figures = response.get("figures") or []
    counter = next((row for row in figures if row.get("counteroffer")), None)
    if counter is None:
        return True
    amount = Decimal(str(counter["amount"]))
    words = speech_text.number_words(amount)
    folded = prefix.casefold()
    return words in folded or str(amount.normalize()) in re.sub(r"(?<=\d),(?=\d)", "", folded)


@negotiation_bp.post("/<session_id>/spoken")
def spoken(session_id):
    """Speech evidence from the browser. The spoken text must be the approved spoken text (same hash).

    Phases: 'started', 'ended' (played to the end, or interrupted: played_ms of audio_ms) and 'cancelled' (never
    played, or stopped by a newer supplier utterance). An unheard or cut-off counteroffer is not communicated: it is
    marked 'not_communicated' so that a later "yes" can never accept it, and the agent is told what was heard."""
    data = request.get_json(silent=True) or {}
    collection = get_db().negotiation_sessions
    session = collection.find_one({"_id": session_id})
    if not session:
        return jsonify(error="Negotiation not found."), 404
    response = next((row for row in session["responses"] if row["response_id"] == data.get("response_id")), None)
    if response is None:
        return jsonify(error="Unknown response."), 404
    phase = data.get("phase") if data.get("phase") in ("started", "ended", "cancelled") else "ended"
    events = session.get("speech_events") or []
    speech_hash = response.get("speech_sha256") or response.get("sha256")
    text_ok = data.get("sha256") == response.get("sha256") and vn.content_hash(str(data.get("text") or "")) == response.get("sha256")
    speech_ok = data.get("speech") is None or (data.get("speech_sha256") == speech_hash
                                               and vn.content_hash(str(data.get("speech"))) == speech_hash)
    checks = {"hash_matches": text_ok and speech_ok,
              "current": response.get("state_version") == session["version"],
              "approved": bool(response.get("approved")),
              "duplicate": any(row["response_id"] == response["response_id"] and row.get("phase") == phase for row in events)}
    record = {"at": stamp(), "response_id": response["response_id"], "turn_id": response.get("turn_id"), "phase": phase,
              "interrupted": bool(data.get("interrupted")), "action": (response.get("action") or {}).get("kind"), **checks,
              **{key: data.get(key) for key in ("started_at", "ended_at", "tts_start_ms", "voice", "speech_api", "provider",
                                                "model", "tts_request_id", "first_audio_ms", "played_ms", "audio_ms",
                                                "cancel_reason", "playback_start_ms", "response_latency_ms", "eot_ms",
                                                "speech_end_at", "transport", "barge_in_source")}}
    update = {"$push": {"speech_events": record}}
    if phase in ("ended", "cancelled") and not checks["duplicate"] and checks["approved"]:
        delivery, prefix = delivered_portion(response, data)
        record["delivered"] = delivery
        if delivery != "full":
            note = ("not played (a newer supplier utterance arrived first)" if delivery == "none"
                    else f"interrupted; the supplier heard only: \"{prefix}\"")
            update["$set"] = {"last_delivery_note": f"Your last reply was {note}"}
            unheard_counter = (response.get("action") or {}).get("kind") in ("counteroffer", "counteroffer_repeat") and \
                (delivery == "none" or not counteroffer_heard(response, prefix))
            if unheard_counter:
                record["counteroffer_not_communicated"] = True
            # Applied to the authoritative state by the next turn (inside its optimistic version check).
            update["$push"]["undelivered"] = {"response_id": response["response_id"], "turn": response.get("turn"),
                                              "delivered": delivery, "note": note, "counteroffer_unheard": unheard_counter}
    if phase in ("ended", "cancelled") and response["response_id"] in PREFETCH:
        PREFETCH[response["response_id"]].cancelled = True  # stop reading a stream nobody will play
    # Pushed to its own array: a turn saved concurrently never overwrites speech evidence.
    collection.update_one({"_id": session_id}, update)
    return jsonify(recorded=True, **checks, delivered=record.get("delivered"))


TTS_CACHE = {}  # (model, voice, sha256) -> PCM bytes, for the fixed pre-validated messages only
PREFETCH = {}   # response_id -> Prefetch (ElevenLabs synthesis started as soon as a reply is approved)


class Prefetch:
    """Server-side head start: synthesis of an approved reply begins right after approval, while the turn response
    travels to the browser; the browser's speech request then streams from this buffer. Only approved spoken text."""

    def __init__(self, response_id, text, language):
        import threading
        self.response_id, self.text, self.language = response_id, text, language
        self.chunks, self.done, self.error, self.info = [], False, None, None
        self.cancelled = self.consumed = False
        self.created = perf_counter()
        self.cond = threading.Condition()

    def run(self, collection, session_id, tts):
        base = {"response_id": self.response_id, "chars": len(self.text), "prefetched": True, "provider": tts.PROVIDER}
        rate = tts.PCM_RATE
        try:
            chunks, info = tts.stream_speech(self.text, language=self.language)
            with self.cond:
                self.info = info
                self.cond.notify_all()
            for chunk in chunks:
                with self.cond:
                    self.chunks.append(chunk)
                    self.cond.notify_all()
                if self.cancelled:
                    break
        except tts.ProviderError as error:
            self.error = error
        finally:
            with self.cond:
                self.done = True
                self.cond.notify_all()
            info = self.info or {}
            total = sum(len(chunk) for chunk in self.chunks)
            event = ({**base, "phase": "error", "error": self.error.to_dict()} if self.error else
                     {**base, "phase": "aborted" if self.cancelled else "completed", "bytes": total,
                      "audio_ms": round(total / 2 / rate * 1000), "first_byte_ms": info.get("first_byte_ms"),
                      "total_ms": info.get("total_ms"), "request_id": info.get("request_id"), "model": info.get("model"),
                      "voice_id": info.get("voice_id")})
            collection.update_one({"_id": session_id}, {"$push": {"tts_events": {**event, "at": stamp()}}})


def prefetch_enabled():
    default = "off" if el._under_tests() else "on"  # noqa: SLF001
    return speaker() is not None and os.getenv("NEGOTIATION_TTS_PREFETCH", default).strip().lower() == "on"


def start_prefetch(collection, session_id, response, language):
    if not prefetch_enabled() or not response.get("approved") or not response.get("speech"):
        return
    import threading
    tts = speaker()
    for key, item in list(PREFETCH.items()):
        if perf_counter() - item.created > 180:
            PREFETCH.pop(key, None)
    item = Prefetch(response["response_id"], response["speech"], language)
    PREFETCH[response["response_id"]] = item
    collection.update_one({"_id": session_id}, {"$push": {"tts_events": {
        "response_id": response["response_id"], "phase": "requested", "prefetched": True, "chars": len(response["speech"]),
        "provider": tts.PROVIDER, "model": tts.tts_model(language), "at": stamp()}}})
    threading.Thread(target=item.run, args=(collection, session_id, tts), daemon=True).start()


@negotiation_bp.get("/<session_id>/speech/<response_id>")
def speech(session_id, response_id):
    """Stream TTS audio (Deepgram by default; raw PCM16, mono, 24 kHz) for one approved reply of this session.

    Only the newest approved reply of an active session can be synthesized, at most twice; the text comes from the
    stored record (the browser cannot supply text), and its hash must match the approved hash. The access token and
    pause switch apply; the hourly usage count does not, because each reply came from an already counted turn."""
    refused = access_check()
    if refused is not None:
        return refused
    if not origin_ok():
        return jsonify(error="Speech is restricted to a configured app origin."), 403
    collection = get_db().negotiation_sessions
    session = collection.find_one({"_id": session_id}, {"responses": 1, "status": 1, "language": 1, "tts_events": 1,
                                                        "prevalidated": 1, "expires_at": 1})
    if not session:
        return jsonify(error="Negotiation not found."), 404
    responses = session.get("responses") or []
    response = next((row for row in responses if row["response_id"] == response_id), None)
    if response is None or not response.get("approved") or not (response.get("speech") or response.get("text")):
        return jsonify(error="No approved reply with this ID."), 404
    text = response.get("speech") or response["text"]
    approved_hash = response.get("speech_sha256") or response.get("sha256")
    if vn.content_hash(text) != approved_hash or request.args.get("sha256") != approved_hash:
        return jsonify(error="The reply text does not match its approved hash; it is not spoken."), 409
    latest = next((row for row in reversed(responses) if row.get("approved")), None)
    if latest is None or latest["response_id"] != response_id:
        return jsonify(error="A newer reply exists; this stale reply is never spoken.", stale=True), 409
    if session.get("status") not in ("active", "paused_guard"):
        return jsonify(error=f"The negotiation is {session.get('status')}; no speech is generated."), 409
    events = session.get("tts_events") or []
    if sum(1 for row in events if row.get("response_id") == response_id and row.get("phase") == "requested") >= 2:
        return jsonify(error="This reply was already synthesized twice."), 429
    tts = speaker()
    if tts is None:
        return jsonify(error="Server speech is not configured (DEEPGRAM_API_KEY in backend/.env).", fallback="browser"), 503
    language = session.get("language", "en")
    model, voice = tts.tts_model(language), tts.voice_id(language)
    fixed = {row.get("speech_sha256") or row.get("sha256") for row in (session.get("prevalidated") or {}).values()}
    key = (tts.PROVIDER, model, voice, approved_hash)
    base = {"response_id": response_id, "turn_id": response.get("turn_id"), "provider": tts.PROVIDER, "model": model,
            "voice_id": voice, "chars": len(text)}
    headers = {"X-TTS-Provider": tts.PROVIDER, "X-TTS-Model": model, "X-TTS-Voice": voice, "X-Sample-Rate": str(tts.PCM_RATE),
               "Cache-Control": "no-store",
               "Access-Control-Expose-Headers": "X-TTS-Provider, X-TTS-Model, X-TTS-Voice, X-Sample-Rate, X-TTS-Request-Id, X-TTS-Cached"}
    if key in TTS_CACHE:
        collection.update_one({"_id": session_id}, {"$push": {"tts_events": {**base, "at": stamp(), "phase": "requested",
                                                                               "cached": True}}})
        return Response(TTS_CACHE[key], mimetype="application/octet-stream", headers={**headers, "X-TTS-Cached": "1"})
    item = PREFETCH.get(response_id)
    if item is not None and not item.consumed and item.text == text:
        item.consumed = True
        with item.cond:
            item.cond.wait_for(lambda: item.info is not None or item.error is not None or item.done, timeout=20)
        if item.error is not None or item.info is None:
            error = item.error or tts.ProviderError("unavailable", f"{tts.PROVIDER} did not start the audio stream in time.")
            return jsonify(error=str(error), kind=error.kind, provider=tts.PROVIDER, fallback="browser"), 502
        headers.update({"X-TTS-Voice": item.info.get("voice_id") or voice, "X-TTS-Request-Id": str(item.info.get("request_id") or ""),
                        "X-TTS-Prefetched": "1"})

        def relay():
            index = 0
            while True:
                with item.cond:
                    item.cond.wait_for(lambda: index < len(item.chunks) or item.done, timeout=15)
                    ready, finished = item.chunks[index:], item.done
                index += len(ready)
                for chunk in ready:
                    yield chunk
                if finished and index >= len(item.chunks):
                    return
        return Response(stream_with_context(relay()), mimetype="application/octet-stream", headers=headers)
    try:
        chunks, info = tts.stream_speech(text, language=language, model=model, voice=voice)
    except tts.ProviderError as error:
        collection.update_one({"_id": session_id}, {"$push": {"tts_events": {**base, "at": stamp(), "phase": "error",
                                                                               "error": error.to_dict()}}})
        return jsonify(error=str(error), kind=error.kind, provider=tts.PROVIDER, fallback="browser"), 502
    voice = info.get("voice_id") or voice
    base["voice_id"] = voice
    headers["X-TTS-Voice"] = voice
    collection.update_one({"_id": session_id}, {"$push": {"tts_events": {**base, "at": stamp(), "phase": "requested",
                                                                           "request_id": info.get("request_id"),
                                                                           "headers_ms": info.get("headers_ms"),
                                                                           "character_cost": info.get("character_cost")}}})

    def generate():
        total, parts, completed = 0, [], False
        try:
            for chunk in chunks:
                total += len(chunk)
                if approved_hash in fixed:
                    parts.append(chunk)
                yield chunk
            completed = True
        finally:
            if completed and parts:
                TTS_CACHE[key] = b"".join(parts)
            collection.update_one({"_id": session_id}, {"$push": {"tts_events": {
                **base, "at": stamp(), "phase": "completed" if completed else "aborted", "bytes": total,
                "audio_ms": round(total / 2 / tts.PCM_RATE * 1000), "first_byte_ms": info.get("first_byte_ms"),
                "total_ms": info.get("total_ms"), "request_id": info.get("request_id")}}})

    headers["X-TTS-Request-Id"] = str(info.get("request_id") or "")
    return Response(stream_with_context(generate()), mimetype="application/octet-stream", headers=headers)


@negotiation_bp.get("/voice-config")
def voice_config():
    """Active voice providers for Procure OS (no secrets): STT, conversational model, TTS model and voice."""
    agentic = va.enabled() or not ni.reasoning_enabled()
    models_ = va.configured() if va.enabled() else ni.configured_models()
    provider = stt_provider()
    language = request.args.get("language") if request.args.get("language") in vn.LANGUAGES else "en"
    streaming = dg.streaming_enabled()
    sie_model = os.getenv("SIE_WHISPER_MODEL") or "openai/whisper-large-v3-turbo"
    return jsonify(stt={"provider": "Deepgram" if streaming or provider == "deepgram" else "ElevenLabs" if provider == "scribe"
                        else "Superlinked SIE",
                        "model": dg.stt_model(language) if streaming else dg.prerecorded_model() if provider == "deepgram"
                        else el.stt_model() if provider == "scribe" else sie_model,
                        "streaming": streaming, "models": {lang: dg.stt_model(lang) for lang in ("en", "hi", "hinglish")} if streaming else None,
                        "fallback": "browser VAD upload (Deepgram Nova-3, then SIE Whisper)" if streaming
                        else "Superlinked SIE Whisper" if provider in ("deepgram", "scribe") else None},
                   agent={"architecture": "single conversational agent" if va.enabled() else "interpretation + templates",
                          "primary": models_[0] if models_ else None, "fallback": models_[1] if len(models_) > 1 else None,
                          "enabled": bool(agentic)},
                   guard={"provider": "Superlinked SIE", "model": os.getenv("SIE_GUARD_MODEL") or "Qwen/Qwen3Guard-Gen-4B"},
                   tts=speaker_config(language))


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
