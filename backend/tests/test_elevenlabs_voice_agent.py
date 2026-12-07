"""ElevenLabs voice agent: conversational agent safeguards, speech normalization, ElevenLabs streaming and security,
playback/turn synchronization, Scribe transcription with fallback, and the historical failure regressions.

All provider calls are mocked (the agent model returns scripted decisions, ElevenLabs and Guard return scripted
responses). These are unit and transcript-replay tests; live audio runs are reported separately.
"""
import io
import json
import os
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

import elevenlabs_voice as el
import speech_text
import voice_agent as va
import voice_audio
import voice_negotiation as vn
from demo_models import ProviderFailure
from server import app
from tests.test_agent import FakeDB
from tests.test_voice_intelligence import (DECCAN_ORIGINAL, DOC_ID, KONKAN_ORIGINAL, ORIGIN, PAGES, SAFE, interpretation,
                                           state, tone_wav)


def decision(reply, action="continue", asks="price", counter=None, **fields):
    return {"heard": "test", "supplier_statement": interpretation(**fields), "action": action, "counteroffer": counter,
            "asks_about": asks, "reply": reply}


def agent_state(supplier="SUP-01", original=DECCAN_ORIGINAL):
    current = state(supplier, original)
    current["responses"][0].update(response_id="r0", approved=True)
    return current


def run_turn(current, text, scripted):
    """One agent turn with a scripted model decision (or a list of decisions for a repair)."""
    current["turns"].append({"n": len(current["turns"]) + 1, "text": text, "valid": True})
    current["dialogue"].append({"role": "supplier", "text": text})
    parsed = vn.parse_turn(text, current["pending"], current["lines"])
    replies = list(scripted) if isinstance(scripted, list) else [scripted]
    calls = []

    def fake(models, state_, text_, stage, feedback=None, specs=None):
        calls.append(feedback)
        return replies.pop(0), {"provider": "Superlinked SIE", "model": "scripted", "latency_ms": 1}
    with patch("voice_agent.call_agent", side_effect=fake):
        action, reply, meta, validation, info = va.turn(None, current, text, parsed, "test")
    validation = validation or vn.validate(action, reply, meta, current)
    vn.mark_communicated(current, action)
    current["responses"].append({"response_id": f"r{len(current['responses'])}", "text": reply, "action": action, "approved": True,
                                 "turn": len(current["turns"])})
    return action, reply, validation, info, calls


class SpeechNormalizationTest(unittest.TestCase):
    def test_amounts_percentages_and_abbreviations_are_spoken_in_words(self):
        text = "To confirm: 108 rupees per metre, excluding GST, 18% GST, 100 metres, gross 12,744 rupees."
        spoken = speech_text.for_speech(text)
        self.assertIn("one hundred and eight rupees per metre", spoken)
        self.assertIn("eighteen percent G S T", spoken)
        self.assertIn("twelve thousand seven hundred and forty-four rupees", spoken)
        self.assertTrue(speech_text.numbers_preserved(text, spoken))

    def test_critical_pairs_keep_their_meaning(self):
        for value, words in ((15, "fifteen"), (150, "one hundred and fifty"), (108, "one hundred and eight"),
                             (180, "one hundred and eighty"), (125, "one hundred and twenty-five"), (127, "one hundred and twenty-seven"),
                             (1500, "one thousand five hundred"), (15000, "fifteen thousand"), (18000, "eighteen thousand"),
                             (1800, "one thousand eight hundred"), (150000, "one lakh fifty thousand")):
            self.assertEqual(speech_text.number_words(value), words)
            sentence = f"Could you consider {value:,} rupees per metre?"
            self.assertTrue(speech_text.numbers_preserved(sentence, speech_text.for_speech(sentence)), sentence)

    def test_rupee_sign_product_code_and_spec(self):
        spoken = speech_text.for_speech("₹127 for the 4 sq mm FRLS cable CBL-4-FRLS")
        self.assertTrue(spoken.startswith("one hundred and twenty-seven rupees"))
        self.assertIn("four square millimetre F R L S", spoken)
        self.assertNotIn("CBL", spoken)

    def test_a_spoken_form_that_changes_a_number_is_not_used(self):
        validated = "Could you do 127 rupees per metre?"
        self.assertFalse(speech_text.numbers_preserved(validated, "Could you do one hundred and twenty rupees per metre?"))
        session = {"tts": {"provider": "ElevenLabs"}, "language": "en"}
        from routes.negotiation_voice import spoken_form
        with patch("speech_text.for_speech", return_value="Could you do one hundred and twenty rupees per metre?"):
            speech, record = spoken_form(validated, session)
        self.assertEqual(speech, validated)
        self.assertFalse(record["numbers_preserved"])

    def test_hindi_keeps_digits(self):
        self.assertEqual(speech_text.for_speech("108 रुपये प्रति मीटर, GST अलग", "hi"), "108 रुपये प्रति मीटर, जीएसटी अलग")


class ElevenLabsClientTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"ELEVENLABS_API_KEY": "sk_test_" + "x" * 40, "ELEVENLABS_VOICE_ID": "LIBRARYVOICE0000000",
                                           "ELEVENLABS_MODEL_ID": "eleven_flash_v2_5", "NEGOTIATION_TTS": "elevenlabs"})
        self.env.start()
        el._VOICE_STATUS["configured_unusable"] = None

    def tearDown(self):
        self.env.stop()
        el._VOICE_STATUS["configured_unusable"] = None

    def test_public_config_never_contains_the_key(self):
        config = json.dumps(el.public_config())
        self.assertNotIn("sk_test_", config)
        self.assertEqual(el.public_config()["provider"], "ElevenLabs")
        response = app.test_client().get("/voice-api/negotiations/voice-config")
        self.assertNotIn("sk_test_", response.get_data(as_text=True))

    def test_provider_errors_are_sanitized(self):
        response = MagicMock(status_code=401)
        response.json.return_value = {"detail": {"status": "invalid_api_key", "message": "Key sk_test_" + "y" * 40 + " invalid"}}
        error = el._failure(response)
        self.assertEqual(error.kind, "auth")
        self.assertNotIn("y" * 40, str(error))
        # Observed on this account: an exhausted quota is HTTP 401 with status quota_exceeded.
        response.json.return_value = {"detail": {"status": "quota_exceeded", "message": "This request exceeds your quota of 10000."}}
        self.assertEqual(el._failure(response).kind, "quota_exhausted")

    def stream_response(self, status=200, chunks=(b"\x01\x02\x03", b"\x04\x05\x06\x07")):
        response = MagicMock(status_code=status, ok=status == 200, headers={"request-id": "req-1", "character-cost": "12"})
        response.iter_content.return_value = iter(chunks)
        response.json.return_value = {"detail": {"status": "payment_required", "message": "Free users cannot use library voices via the API."}}
        return response

    def test_stream_keeps_pcm_sample_alignment_and_sends_only_the_given_text(self):
        with patch("elevenlabs_voice.requests.post", return_value=self.stream_response()) as post:
            chunks, info = el.stream_speech("Hello there.", voice="VOICE")
            data = list(chunks)
        self.assertTrue(all(len(chunk) % 2 == 0 for chunk in data))
        self.assertEqual(b"".join(data), b"\x01\x02\x03\x04\x05\x06")
        body = json.loads(post.call_args.kwargs["data"])
        self.assertEqual(body["text"], "Hello there.")
        self.assertEqual(post.call_args.kwargs["params"], {"output_format": "pcm_24000"})
        self.assertEqual(post.call_args.kwargs["headers"]["xi-api-key"], os.environ["ELEVENLABS_API_KEY"])
        self.assertEqual(info["request_id"], "req-1")

    def test_a_refused_configured_voice_is_an_error_never_a_substitute_voice(self):
        with patch("elevenlabs_voice.requests.post", return_value=self.stream_response(402)) as post:
            with self.assertRaises(el.ElevenLabsError) as raised:
                el.stream_speech("Hello.")
        self.assertEqual(post.call_count, 1)
        self.assertIn("LIBRARYVOICE0000000", post.call_args.args[0])
        self.assertEqual(raised.exception.kind, "voice_not_allowed")
        self.assertIn("LIBRARYVOICE0000000", str(raised.exception))
        self.assertEqual(el.voice_id(), "LIBRARYVOICE0000000")
        self.assertIn("library voices", el.public_config()["configured_voice_status"])

    def test_too_long_or_empty_text_is_refused(self):
        with self.assertRaises(el.ElevenLabsError):
            el.stream_speech("x" * (el.MAX_TTS_CHARS + 1), voice="V")
        with self.assertRaises(el.ElevenLabsError):
            el.stream_speech("", voice="V")

    def test_scribe_request_uses_language_hints_and_digits(self):
        response = MagicMock(status_code=200, ok=True, headers={})
        response.json.return_value = {"text": "150 rupees per metre", "language_code": "eng"}
        with patch("elevenlabs_voice.requests.post", return_value=response) as post:
            result = el.transcribe(b"RIFF", language="hinglish", keyterms=False)
        fields = post.call_args.kwargs["data"]
        self.assertIn(("model_id", "scribe_v3"), fields)
        self.assertIn(("language_code", "hi"), fields)
        self.assertIn(("secondary_language_codes", "en"), fields)
        self.assertIn(("numbers_format", "digits"), fields)
        self.assertEqual(result["text"], "150 rupees per metre")


class EchoAndTranscriptTest(unittest.TestCase):
    def test_buyer_sentences_inside_a_supplier_transcript_are_removed(self):
        buyer = ["Would you be able to meet 127 rupees per metre, including GST?", "Could you confirm if Deccan can deliver within 10 days?"]
        text, removed = voice_audio.strip_buyer_echo(
            "Would you be able to meet 127 rupees per meter, including GST? No, no. 127 meters is way less than my range.", buyer)
        self.assertEqual(text, "No, no. 127 meters is way less than my range.")
        self.assertEqual(len(removed), 1)
        text, removed = voice_audio.strip_buyer_echo(
            "No. 127 rupees per meter, including GST, is way lesser than my budget. Could you confirm if they can deliver within-", buyer)
        self.assertTrue(text.startswith("No. 127 rupees"))
        self.assertTrue(removed and removed[0].startswith("Could you confirm"))

    def test_echo_tail_is_removed_but_a_supplier_confirmation_is_kept(self):
        buyer = ["12 days works. Can you confirm payment 30 days after accepted delivery and invoice?"]
        text, removed = voice_audio.strip_buyer_echo("Invoice. Yes, 30 days after delivery and invoice is fine.", buyer)
        self.assertEqual(text, "Yes, 30 days after delivery and invoice is fine.")
        self.assertEqual(removed, ["Invoice."])

    def test_a_single_supplier_sentence_is_never_removed(self):
        text, removed = voice_audio.strip_buyer_echo("Yes, 127 rupees per metre including GST is fine.", ["Could you do 127 rupees per metre, including GST?"])
        self.assertEqual(removed, [])


class AgentSafeguardTest(unittest.TestCase):
    def offer_150(self):
        current = agent_state()
        run_turn(current, "Our price is 150 rupees per metre, including GST.",
                 decision("Thanks. Is there any flexibility on 150 rupees per metre, including GST?", asks="lowest_price",
                          intent="new_supplier_offer", supplier_price={"amount": 150, "basis": "per_unit", "includes_gst": True, "stance": "offer",
                                                                     "corrects_previous": False, "condition": None, "evidence": "150 rupees per metre"}))
        return current

    def test_vague_reply_is_not_acceptance_of_a_counteroffer(self):
        current = self.offer_150()
        action, reply, validation, _, _ = run_turn(current, "What's your target?", decision(
            "Could you consider 127 rupees per metre, including GST?", action="counteroffer", asks="counteroffer",
            counter={"unit_inr": 127, "includes_gst": True}))
        self.assertEqual(action["kind"], "counteroffer")
        self.assertTrue(validation["passed"], validation["issues"])
        self.assertEqual(current["counteroffers"][-1]["status"], "pending_response")
        # Deccan human session: Whisper's "I'll just do it." was recorded as acceptance of 127.
        run_turn(current, "I'll just do it.", decision("Sorry, was that a yes to 127 rupees per metre, including GST?", asks="counteroffer",
                                                         intent="accept_buyer_counteroffer", counteroffer_response="accepted"))
        self.assertNotEqual(current["counteroffers"][-1]["status"], "accepted")
        self.assertEqual(current["lines"][0]["offer"]["unit_price_inr"], "150")

    def test_rejection_of_127_keeps_the_supplier_offer_and_marks_the_counter_rejected(self):
        current = self.offer_150()
        run_turn(current, "What's your target?", decision("Could you consider 127 rupees per metre, including GST?", action="counteroffer",
                                                           asks="counteroffer", counter={"unit_inr": 127, "includes_gst": True}))
        action, reply, validation, _, _ = run_turn(current, "No no, 127 meters is way less than my range.", decision(
            "Understood. What is the closest you could get?", asks="lowest_price", intent="reject_buyer_counteroffer",
            counteroffer_response="rejected", referenced_offer={"amount": 127, "basis": "unknown", "origin": "buyer"}))
        self.assertEqual(current["counteroffers"][-1]["status"], "rejected")
        self.assertEqual(current["lines"][0]["offer"]["unit_price_inr"], "150")
        self.assertEqual(current["pending"], "lowest_price")
        self.assertTrue(validation["passed"])

    def test_an_apparent_acceptance_is_withdrawn_when_the_supplier_later_rejects_the_figure(self):
        current = self.offer_150()
        run_turn(current, "Hmm.", decision("Could you consider 127 rupees per metre, including GST?", action="counteroffer",
                                           asks="counteroffer", counter={"unit_inr": 127, "includes_gst": True}))
        run_turn(current, "Okay, fine.", decision("Thank you.", asks="delivery", intent="accept_buyer_counteroffer", counteroffer_response="accepted"))
        self.assertEqual(current["counteroffers"][-1]["status"], "accepted")
        run_turn(current, "No, 127 rupees per metre is way lesser than my budget.", decision(
            "Understood, so your price stays at 150 rupees per metre, including GST?", asks="final_price", intent="reject_buyer_counteroffer",
            counteroffer_response="rejected"))
        self.assertEqual(current["counteroffers"][-1]["status"], "rejected")
        self.assertTrue(current["counteroffers"][-1]["acceptance_retracted"])
        self.assertEqual(current["lines"][0]["offer"]["unit_price_inr"], "150")

    def test_counteroffer_outside_the_authorized_range_is_repaired(self):
        current = self.offer_150()
        action, reply, validation, info, calls = run_turn(current, "What can you pay?", [
            decision("Could you do 12 rupees per metre, including GST?", action="counteroffer", asks="counteroffer", counter={"unit_inr": 12, "includes_gst": True}),
            decision("Could you do 127 rupees per metre, including GST?", action="counteroffer", asks="counteroffer", counter={"unit_inr": 127, "includes_gst": True})])
        self.assertIn("outside the authorized range", info["repair"]["reason"])
        self.assertIn("outside the authorized range", calls[1]["refused"])
        self.assertEqual(current["counteroffers"][-1]["unit_inr"], "127")
        self.assertTrue(validation["passed"])

    def test_counteroffer_never_at_or_above_the_compliant_maximum(self):
        current = self.offer_150()
        band = va.counter_band(current)
        self.assertLess(band["max"], Decimal("150"))
        action, error = va.counteroffer_action(current, {"unit_inr": 150, "includes_gst": True})
        self.assertIsNone(action)
        self.assertIn("outside", error)
        action, error = va.counteroffer_action(current, {"unit_inr": 127, "includes_gst": False})
        self.assertIn("basis", error)

    def test_free_reply_cannot_present_a_buyer_figure_as_the_supplier_price_or_leak_the_budget(self):
        current = self.offer_150()
        current["counteroffers"].append({"id": "BC-1", "unit_inr": "127", "includes_gst": True, "round": 1, "status": "rejected", "outcome": "declined"})
        bad = va.validate_conversation("So your price is 127 rupees per metre, including GST?", current, "final_price")
        self.assertFalse(bad["passed"])
        leak = va.validate_conversation("Our budget is 15,000 rupees, can you match it?", current, "price")
        self.assertFalse(leak["passed"])
        award = va.validate_conversation("Great, you have won the order.", current, "none")
        self.assertFalse(award["passed"])
        good = va.validate_conversation("Understood, 150 rupees per metre, including GST. What is your delivery time?", current, "delivery")
        self.assertTrue(good["passed"], good["issues"])
        greeting_like = va.validate_conversation("Thanks for your time, Deccan.", current, "none")
        self.assertEqual(greeting_like["checks"]["financial"]["status"], "not_applicable")

    def test_summary_is_refused_until_terms_are_complete_and_rendered_from_state(self):
        current = self.offer_150()
        action, reply, validation, info, _ = run_turn(current, "Yes.", [
            decision("To confirm everything...", action="summarize", asks="summary_confirmation"),
            decision("What delivery period can you commit to?", asks="delivery")])
        self.assertIn("Negotiate first", info["repair"]["reason"])
        run_turn(current, "We deliver in 12 days.", decision("Thanks. Is 30 days after accepted delivery and invoice fine for payment?", asks="payment",
                                                             delivery={"count": 12, "unit": "day", "evidence": "12 days"}))
        current["flags"]["final_asked"] = True
        current["lines"][0]["offer"]["final"] = True
        action, reply, validation, info, _ = run_turn(current, "Yes, that's fine.", decision("Summary", action="summarize", asks="summary_confirmation",
                                                                                              pending_answer="yes"))
        self.assertEqual(action["kind"], "summary")
        self.assertTrue(reply.startswith("To confirm: 150 rupees per metre, including GST"))
        self.assertEqual(current["summary"]["unit_price_inr"], "150")
        action, reply, _, _, _ = run_turn(current, "Yes, that is our final offer.", decision("Bye", action="close", asks="none", pending_answer="yes",
                                                                                           intent="final_summary_confirmation"))
        self.assertEqual(action["kind"], "close_less_favourable")
        terms, _ = vn.revision_terms_from_state(current)
        self.assertEqual(terms["lines"][0]["unit_price_inr"], 150.0)

    def test_a_stalled_call_closes_instead_of_looping(self):
        current = self.offer_150()
        for _ in range(6):
            action, reply, _, _, _ = run_turn(current, "Hmm.", decision("Sorry, could you repeat that?", asks="repeat", intent="unclear_speech"))
        self.assertEqual(action["kind"], "close_unresolved")

    def test_agent_failure_falls_back_to_the_deterministic_engine_route(self):
        db = FakeDB()
        self._route(db)
        with patch.dict(os.environ, {"NEGOTIATION_AGENT": "on"}), patch("negotiation_intelligence.reasoning_enabled", return_value=True), \
                patch("voice_agent.call_agent", side_effect=ProviderFailure("reasoning", "unavailable", "down")):
            created = self.client.post("/voice-api/negotiations", headers=ORIGIN, json={
                "tender_id": "TND-T", "supplier_id": "SUP-01", "language": "en", "consent": True, "replay": True}).get_json()
            reply = self.client.post(f"/voice-api/negotiations/{created['session']['_id']}/turns", headers=ORIGIN,
                                     json={"text": "150 rupees per metre including GST.", "expected_version": created["session"]["version"]}).get_json()
        self.assertTrue(reply["response"]["approved"])
        self.assertEqual(reply["interpretation"]["source"], "deterministic_fallback")
        self.assertEqual(db.negotiation_sessions.find_one({"_id": created["session"]["_id"]})["lines"][0]["offer"]["unit_price_inr"], "150")

    def _route(self, db):
        db.tenders.insert_one({"tender_id": "TND-T", "title": "Wire", "description": "", "items": [{"sku": "CBL-4-FRLS", "quantity": 100}],
                               "intelligence_documents": [{"document_id": DOC_ID, "filename": "master.pdf"}]})
        db.tender_documents.insert_one({"_id": DOC_ID, "state": "ready"})
        for page in PAGES:
            db.tender_pages.insert_one({"document_id": DOC_ID, **page})
        for item in (patch("routes.negotiation_voice.get_db", return_value=db), patch("spend_guard.check", return_value=None),
                     patch("spend_guard.get_db", return_value=db),
                     patch("routes.negotiation_voice.original_quotation", side_effect=lambda *_: (None, DECCAN_ORIGINAL)),
                     patch("routes.negotiation_voice.enqueue", side_effect=lambda function, *args: function(*args)),
                     patch("procurement.tender_budget", return_value={"status": "confirmed", "ceiling": {"amount_inr": 15000, "includes_gst": True}}),
                     patch("demo_models.DemoModels.guard", return_value=SAFE)):
            item.start()
            self.addCleanup(item.stop)
        self.client = app.test_client()


class SpeechRouteTest(unittest.TestCase):
    """Approved text -> spoken form -> Guard -> ElevenLabs stream; stale, tampered and unauthorized requests refused."""

    def setUp(self):
        self.db = FakeDB()
        AgentSafeguardTest._route(self, self.db)
        self.guard = self.db  # placeholder to keep attribute names short
        self.env = patch.dict(os.environ, {"NEGOTIATION_TTS": "elevenlabs", "NEGOTIATION_AGENT": "on",
                                           "ELEVENLABS_API_KEY": "sk_test_" + "z" * 40, "ELEVENLABS_VOICE_ID": "VOICE"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.reasoning = patch("negotiation_intelligence.reasoning_enabled", return_value=True)
        self.reasoning.start()
        self.addCleanup(self.reasoning.stop)

    def create(self):
        response = self.client.post("/voice-api/negotiations", headers=ORIGIN, json={
            "tender_id": "TND-T", "supplier_id": "SUP-01", "language": "en", "consent": True, "replay": True})
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()

    def turn(self, session_id, version, text, scripted):
        with patch("voice_agent.call_agent", return_value=(scripted, {"provider": "Superlinked SIE", "model": "scripted", "latency_ms": 1})):
            return self.client.post(f"/voice-api/negotiations/{session_id}/turns", headers=ORIGIN,
                                    json={"text": text, "expected_version": version}).get_json()

    def stream(self, *args, **kwargs):
        return iter([b"\x00\x01" * 10]), {"request_id": "tts-1", "first_byte_ms": 300, "voice_id": "VOICE", "model": "eleven_flash_v2_5"}

    def test_guard_checks_the_spoken_form_and_the_display_text(self):
        created = self.create()
        guard = __import__("demo_models").DemoModels.guard
        reply = self.turn(created["session"]["_id"], created["session"]["version"], "Our price is 150 rupees per metre, including GST.",
                          decision("Thanks. Is 150 rupees per metre, including GST, your best price?", asks="lowest_price", intent="new_supplier_offer",
                                   supplier_price={"amount": 150, "basis": "per_unit", "includes_gst": True, "stance": "offer",
                                                   "corrects_previous": False, "condition": None, "evidence": "150 rupees per metre"}))
        response = reply["response"]
        self.assertTrue(response["approved"])
        self.assertIn("one hundred and fifty rupees", response["speech"])
        self.assertEqual(response["sha256"], vn.content_hash(response["text"]))
        self.assertEqual(response["speech_sha256"], vn.content_hash(response["speech"]))
        checked = [call.args[0] for call in guard.call_args_list]
        self.assertIn(response["speech"], checked)
        self.assertIn(response["text"], checked)
        self.assertEqual(reply["interpretation"]["source"], "agent")

    def test_only_the_newest_approved_reply_is_synthesized(self):
        created = self.create()
        session_id, first = created["session"]["_id"], created["response"]
        url = f"/voice-api/negotiations/{session_id}/speech/{first['response_id']}?sha256={first['speech_sha256']}"
        with patch("elevenlabs_voice.stream_speech", side_effect=self.stream) as tts:
            ok = self.client.get(url, headers=ORIGIN)
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.data, b"\x00\x01" * 10)
            self.assertEqual(ok.headers["X-TTS-Provider"], "ElevenLabs")
            self.assertEqual(tts.call_args.args[0], first["speech"])  # exactly the approved spoken text
            tampered = self.client.get(f"/voice-api/negotiations/{session_id}/speech/{first['response_id']}?sha256=deadbeef", headers=ORIGIN)
            self.assertEqual(tampered.status_code, 409)
            self.turn(session_id, created["session"]["version"], "Hello?", decision("Hello, can you hear me?", asks="other"))
            stale = self.client.get(url, headers=ORIGIN)
            self.assertEqual(stale.status_code, 409)
            self.assertTrue(stale.get_json()["stale"])
            self.assertEqual(self.client.get(f"/voice-api/negotiations/{session_id}/speech/unknown?sha256=x", headers=ORIGIN).status_code, 404)
            self.assertEqual(self.client.get(url, headers={"Origin": "https://evil.example"}).status_code, 403)

    def test_synthesis_is_limited_per_reply_and_provider_errors_are_reported(self):
        created = self.create()
        session_id, first = created["session"]["_id"], created["response"]
        url = f"/voice-api/negotiations/{session_id}/speech/{first['response_id']}?sha256={first['speech_sha256']}"
        with patch("elevenlabs_voice.stream_speech", side_effect=el.ElevenLabsError("quota_exhausted", "ElevenLabs returned HTTP 402 (quota_exceeded)", 402)):
            failed = self.client.get(url, headers=ORIGIN)
        self.assertEqual(failed.status_code, 502)
        self.assertEqual(failed.get_json()["kind"], "quota_exhausted")
        with patch("elevenlabs_voice.stream_speech", side_effect=self.stream):
            self.assertEqual(self.client.get(url, headers=ORIGIN).status_code, 200)
            self.assertEqual(self.client.get(url, headers=ORIGIN).status_code, 200)
            self.assertEqual(self.client.get(url, headers=ORIGIN).status_code, 429)
        events = self.db.negotiation_sessions.find_one({"_id": session_id})["tts_events"]
        self.assertTrue(any(row["phase"] == "error" for row in events))

    def test_prefetched_synthesis_streams_the_same_approved_audio(self):
        with patch.dict(os.environ, {"NEGOTIATION_TTS_PREFETCH": "on"}), \
                patch("elevenlabs_voice.stream_speech", side_effect=self.stream) as tts:
            created = self.create()
            session_id, first = created["session"]["_id"], created["response"]
            response = self.client.get(f"/voice-api/negotiations/{session_id}/speech/{first['response_id']}?sha256={first['speech_sha256']}",
                                       headers=ORIGIN)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers.get("X-TTS-Prefetched"), "1")
            self.assertEqual(response.data, b"\x00\x01" * 10)
        self.assertEqual(tts.call_count, 1)
        self.assertEqual(tts.call_args.args[0], first["speech"])

    def test_an_unheard_counteroffer_is_not_communicated(self):
        created = self.create()
        session_id, version = created["session"]["_id"], created["session"]["version"]
        reply = self.turn(session_id, version, "Our price is 150 rupees per metre, including GST.", decision(
            "Could you consider 127 rupees per metre, including GST?", action="counteroffer", asks="counteroffer",
            counter={"unit_inr": 127, "includes_gst": True}, intent="new_supplier_offer",
            supplier_price={"amount": 150, "basis": "per_unit", "includes_gst": True, "stance": "offer", "corrects_previous": False,
                            "condition": None, "evidence": "150 rupees per metre"}))
        response = reply["response"]
        self.assertEqual(response["action"], "counteroffer")
        spoken = self.client.post(f"/voice-api/negotiations/{session_id}/spoken", json={
            "response_id": response["response_id"], "sha256": response["sha256"], "text": response["text"], "speech": response["speech"],
            "speech_sha256": response["speech_sha256"], "phase": "ended", "interrupted": True, "started_at": "t", "played_ms": 700,
            "audio_ms": 4000}).get_json()
        self.assertTrue(spoken["hash_matches"])
        self.assertEqual(spoken["delivered"], "partial")
        after = self.turn(session_id, reply["session"]["version"], "Yes.", decision("Sorry, I was cut off. Could you consider 127 rupees per metre, including GST?",
                                                                                    asks="counteroffer", pending_answer="yes"))
        stored = self.db.negotiation_sessions.find_one({"_id": session_id})
        self.assertEqual(stored["counteroffers"][0]["status"], "not_communicated")
        self.assertFalse(any(row.get("status") == "accepted" for row in stored["counteroffers"]))
        self.assertTrue(after["response"]["approved"])

    def test_stale_turns_are_refused(self):
        created = self.create()
        session_id, version = created["session"]["_id"], created["session"]["version"]
        self.turn(session_id, version, "Hello?", decision("Hello, Deccan, can you hear me?", asks="other"))
        stale = self.client.post(f"/voice-api/negotiations/{session_id}/turns", headers=ORIGIN, json={"text": "Yes.", "expected_version": version})
        self.assertEqual(stale.status_code, 409)


class TranscriptionProviderTest(unittest.TestCase):
    def test_scribe_failure_falls_back_to_sie_whisper_and_is_recorded(self):
        from routes import negotiation_voice as route
        models = MagicMock()
        models.whisper_model = "openai/whisper-large-v3-turbo"
        models.transcribe.return_value = {"text": "150 rupees per metre"}
        with patch.dict(os.environ, {"NEGOTIATION_STT": "scribe", "ELEVENLABS_API_KEY": "k" * 40}), \
                patch("elevenlabs_voice.transcribe", side_effect=el.ElevenLabsError("unavailable", "ElevenLabs could not be reached.")):
            result, record = route.transcribe_turn(models, b"RIFF", "wav", "en", 1, None)
        self.assertEqual(result["text"], "150 rupees per metre")
        self.assertEqual(record["provider"], "Superlinked SIE")
        self.assertEqual(record["fallback_from"]["provider"], "ElevenLabs")

    def test_scribe_is_used_when_selected(self):
        from routes import negotiation_voice as route
        models = MagicMock()
        with patch.dict(os.environ, {"NEGOTIATION_STT": "scribe", "ELEVENLABS_API_KEY": "k" * 40}), \
                patch("elevenlabs_voice.transcribe", return_value={"text": "It is including GST.", "model": "scribe_v3", "request_id": "r"}):
            result, record = route.transcribe_turn(models, b"RIFF", "wav", "en", 1, None)
        self.assertEqual(record["provider"], "ElevenLabs")
        models.transcribe.assert_not_called()


class HistoricalFailureRegressionTest(unittest.TestCase):
    """Transcript replays of the documented failures through the agent safeguards (scripted model decisions)."""

    def test_fifteen_corrected_to_one_fifty(self):
        current = agent_state()
        run_turn(current, "It's 15 rupees per metre.", decision("Did you say 15 rupees per metre?", asks="final_price", intent="new_supplier_offer",
                                                                 supplier_price={"amount": 15, "basis": "per_unit", "includes_gst": None, "stance": "offer",
                                                                                 "corrects_previous": False, "condition": None, "evidence": "15 rupees"}))
        run_turn(current, "Sorry, I want to correct it. It's 150 rupees per metre.", decision(
            "Thanks for correcting that. Is 150 rupees per metre including GST?", asks="gst", intent="price_correction",
            supplier_price={"amount": 150, "basis": "per_unit", "includes_gst": None, "stance": "offer", "corrects_previous": True,
                            "condition": None, "evidence": "150 rupees per metre"}))
        self.assertEqual(current["lines"][0]["offer"]["unit_price_inr"], "150")
        self.assertTrue(any(row["field"] == "price" and row["from"] == "15" for row in current["corrections"]))

    def test_payment_term_stays_the_tender_thirty_days(self):
        current = agent_state()
        self.assertEqual(current["requirements"]["payment"]["days"], 30)
        bad = va.validate_conversation("Can you accept payment in 15 days after delivery?", current, "payment")
        self.assertFalse(bad["passed"])

    def test_looping_catalogue_transcript_never_reaches_the_model(self):
        current = agent_state()
        current["turns"].append({"n": 1, "text": "x"})
        parsed = vn.parse_turn("CBL-4-FRLS cable, " * 12, current["pending"], current["lines"])
        with patch("voice_agent.call_agent", side_effect=AssertionError("no model call for a looping transcript")):
            action, _, _, _, info = va.turn(None, current, "CBL-4-FRLS cable, " * 12, parsed, "t")
        self.assertEqual(action["kind"], "not_heard")


if __name__ == "__main__":
    unittest.main()
