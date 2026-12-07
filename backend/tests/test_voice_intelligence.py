"""Voice intelligence regression tests: the failed human Deccan session (Dec 2026), offer provenance, conversational
grounding, LLM interpretation/phrasing safeguards, transcript checks, tender terms and post-call verification.

Provider calls are mocked (clearly): SIE Whisper and the reasoning model return scripted outputs and SIE Qwen3Guard
returns scripted verdicts. These are transcript-replay and unit tests, reported separately from live audio tests.
"""
import io
import json
import math
import struct
import unittest
import wave
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import negotiation_intelligence as ni
import voice_audio
import voice_negotiation as vn
from demo_data import SUPPLIER_BY_ID
from demo_models import ProviderFailure
from server import app
from tests.test_agent import FakeDB

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FAILED = json.loads((FIXTURES / "deccan_failed_session_2026-12-06.json").read_text(encoding="utf-8"))
PAGES = json.loads((FIXTURES / "master_tender_commercial_pages.json").read_text(encoding="utf-8"))
CEILING = {"status": "confirmed", "ceiling": {"amount_inr": 15000, "includes_gst": True}}
DECCAN_ORIGINAL = FAILED["original_quotation"]
KONKAN_ORIGINAL = {"lines": [{"sku": "CBL-4-FRLS", "gst_pct": 18, "net_unit_paise": 12500}], "delivery_days": 12,
                   "payment_days": 30, "gross_paise": 1475000, "net_paise": 1250000}
SAFE = {"verdict": "safe", "allowed": True, "raw": "Safety: Safe", "model": "Qwen/Qwen3Guard-Gen-4B"}
ORIGIN = {"Origin": "http://127.0.0.1:5173"}
DOC_ID = "doc-master"


def terms():
    return vn.tender_terms({"description": ""}, PAGES)


def state(supplier="SUP-01", original=DECCAN_ORIGINAL, language="en"):
    current = vn.new_state(session_id="s1", tender_id="TND-T", supplier=SUPPLIER_BY_ID[supplier],
                           items=[{"sku": "CBL-4-FRLS", "quantity": 100}], language=language, budget=CEILING,
                           original=json.loads(json.dumps(original)), terms=terms())
    _, text, _ = vn.greeting(current)
    current["responses"].append({"text": text})
    return current


def say(current, text, interpretation=None):
    current["turns"].append({"n": len(current["turns"]) + 1, "text": text})
    parsed = vn.parse_turn(text, current["pending"], current["lines"])
    action, reply, meta = vn.respond(current, parsed, interpretation, "llm" if interpretation else None)
    vn.mark_communicated(current, action)
    current["responses"].append({"text": reply, "action": action})
    return action, reply, vn.validate(action, reply, meta, current)


def interpretation(**fields):
    base = {"intent": "general_conversation", "secondary_intents": [], "supplier_price": None, "referenced_offer": None,
            "counteroffer_response": "not_addressed", "pending_answer": "not_addressed", "gst": None, "delivery": None,
            "payment": None, "quantity": None, "award_request": False, "requires_clarification": False,
            "clarification_topic": "none", "recommended_action": "continue_negotiation"}
    base.update(fields)
    return ni.TurnInterpretation.model_validate(base).model_dump(mode="json")


def tone_wav(seconds=1.0, amplitude=0.0, rate=16000, syllables=True):
    """Test signal. With `syllables`, a 4 Hz amplitude envelope imitates speech energy; without it, a steady tone."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        envelope = (lambda t: 0.15 + 0.85 * abs(math.sin(2 * math.pi * 2 * t))) if syllables else (lambda t: 1.0)
        frames = [int(amplitude * envelope(index / rate) * 32767 * math.sin(2 * math.pi * 220 * index / rate))
                  for index in range(int(seconds * rate))]
        writer.writeframes(struct.pack(f"<{len(frames)}h", *frames))
    return buffer.getvalue()


class TenderTermsTest(unittest.TestCase):
    """Failure E: the 15-day payment question came from the policy default because the tender description was empty."""

    def test_payment_and_delivery_come_from_the_indexed_tender(self):
        found = terms()
        self.assertEqual((found["payment"]["days"], found["payment"]["status"]), (30, "resolved"))
        self.assertEqual(found["payment"]["condition"], "after accepted delivery and invoice")
        self.assertTrue(any(row["page"] == 1 for row in found["payment"]["evidence"]))
        self.assertEqual((found["delivery"]["days"], found["delivery"]["status"]), (14, "resolved"))
        self.assertEqual(found["gst_pct"], 18.0)
        self.assertFalse(found["advance_allowed"])

    def test_bid_validity_is_not_a_payment_or_delivery_term(self):
        found = vn.tender_terms({"description": "Bid validity 90 calendar days. Payment 30 days after accepted delivery and invoice."})
        self.assertEqual(found["payment"]["days"], 30)
        self.assertEqual(found["delivery"]["status"], "policy_default")

    def test_conflicting_statements_block_instead_of_choosing(self):
        found = vn.tender_terms({"description": "Payment 15 days after delivery."}, PAGES)
        self.assertEqual(found["payment"]["status"], "conflict")
        current = vn.new_state(session_id="s", tender_id="T", supplier=SUPPLIER_BY_ID["SUP-03"],
                               items=[{"sku": "CBL-4-FRLS", "quantity": 100}], language="en", budget=CEILING,
                               original=KONKAN_ORIGINAL, terms=found)
        vn.greeting(current)
        for line in ["125 rupees per metre, GST extra.", "Yes."]:
            action, _, _ = say(current, line)
        self.assertEqual(action["kind"], "close_needs_review")

    def test_silent_tender_uses_the_labelled_policy_default(self):
        found = vn.tender_terms({"description": ""}, [])
        self.assertEqual(found["payment"]["status"], "policy_default")
        self.assertIn("procurement policy", found["payment"]["source"])


class TranscriptChecksTest(unittest.TestCase):
    """Failures A and F."""

    def test_observed_hallucination_is_rejected(self):
        looped = FAILED["turns"][3]["text"]
        self.assertIn("CBL-4-FRLS cable, CBL-4-FRLS cable", looped)
        check = voice_audio.transcript_check(looped, {"voiced_ms": 1000})
        self.assertFalse(check["valid"])
        self.assertEqual(check["action"], "clarify")

    def test_observed_buyer_echo_is_ignored(self):
        echo = FAILED["turns"][0]["text"]
        self.assertEqual(echo, "For the best price for 100 metres.")
        check = voice_audio.transcript_check(echo, {"voiced_ms": 2000}, None, [FAILED["greeting"]])
        self.assertEqual((check["valid"], check["action"]), (False, "ignore"))

    def test_supplier_answers_that_reuse_buyer_words_are_not_echo(self):
        buyer = ["Could you offer 127 rupees per metre, including GST?"]
        self.assertTrue(voice_audio.transcript_check("No, 127 rupees per metre is too low.", {}, None, buyer)["valid"])
        self.assertTrue(voice_audio.transcript_check("Best price 150 per metre.", {}, None, ["What's your best price per metre?"])["valid"])

    def test_prompt_regurgitation_and_runaway_digits(self):
        prompt = "Deccan Copper Works. Cable 01, 4 sq mm FRLS cable, CBL-4-FRLS. 100 metres."
        self.assertTrue(voice_audio.prompt_echo("Deccan Copper Works. Cable 01, 4 sq mm FRLS cable", prompt))
        self.assertIsNotNone(voice_audio.repetition("around 15,000,000,000,000,000,000,000 rupees"))

    def test_silence_is_never_transcribed(self):
        self.assertEqual(voice_audio.audio_gate(voice_audio.audio_stats(tone_wav(2.05, 0.0))), "silence")
        self.assertEqual(voice_audio.audio_gate(voice_audio.audio_stats(tone_wav(0.1, 0.3))), "too_short")
        self.assertIsNone(voice_audio.audio_gate(voice_audio.audio_stats(tone_wav(1.0, 0.3))))
        self.assertEqual(voice_audio.audio_gate(voice_audio.audio_stats(tone_wav(2.0, 0.3, syllables=False))), "stationary_noise")

    def test_supplier_only_audio_is_concatenated(self):
        joined = voice_audio.concatenate([tone_wav(0.5, 0.2), tone_wav(0.5, 0.2)])
        self.assertAlmostEqual(voice_audio.audio_stats(joined)["duration_ms"], 1000 + 2 * (500 + 600), delta=5)

    def test_catalogue_codes_are_not_prices(self):
        self.assertEqual(vn.parse_turn("CBL-4-FRLS at 112 rupees per metre", "price")["amounts"][0]["value"], 112)
        self.assertNotIn(Decimal(4), vn.spoken_numbers("CBL-4-FRLS"))


class FailedSessionRegressionTest(unittest.TestCase):
    """The real human session replayed through the new engine (deterministic interpretation, no model)."""

    def replay(self):
        current = state()
        log = []
        for turn in FAILED["turns"]:
            text = turn["text"]
            check = voice_audio.transcript_check(text, {"voiced_ms": int((turn.get("client") or {}).get("speech_ms") or 2000)},
                                                 None, [row["text"] for row in current["responses"][-2:]])
            if check["action"] == "ignore":
                log.append((text, "ignored", None))
                continue
            if not check["valid"]:
                current["turns"].append({"text": text})
                action, reply, meta = vn.unheard(current, check["reason"])
            else:
                action, reply, _ = say(current, text)
                current["responses"].pop()
            current["responses"].append({"text": reply, "action": action})
            log.append((text, action["kind"], reply))
        return current, log

    def test_failed_conversation_is_repaired(self):
        current, log = self.replay()
        kinds = [kind for _, kind, _ in log]
        replies = [reply for _, _, reply in log if reply]
        offer = current["lines"][0]["offer"]
        # Failure F: the buyer's own question is not supplier speech.
        self.assertEqual(kinds[0], "ignored")
        # Failure A: both looping transcripts were rejected without changing commercial state.
        # The third unclear turn in a row changes the clarification strategy (speak slowly) instead of repeating.
        self.assertEqual(kinds[1:4], ["repeat_price", "repeat_price", "spell_amount"])
        self.assertEqual(kinds[8], "not_heard")
        self.assertEqual(current["lines"][0]["history"][0]["amount_inr"], "15")  # hallucinations added no offers
        # Failure B: 15 is read back, then replaced by 150 (correction recorded).
        self.assertEqual(kinds[4], "confirm_amount")
        self.assertTrue(any(row["field"] == "price" and row["from"] == "15" and row["to"] == "150" for row in current["corrections"]))
        self.assertEqual([row["status"] for row in current["lines"][0]["history"]][0], "superseded")
        # Failure C: 127 is a buyer counteroffer, rejected; 150 stays the supplier offer and is declared final.
        self.assertEqual([(row["unit_inr"], row["status"]) for row in current["counteroffers"]], [("127", "rejected")])
        self.assertEqual((offer["unit_price_inr"], offer["origin"], offer["includes_gst"], offer["final"]), ("150", "supplier", True, True))
        self.assertEqual(kinds[9], "ask_lowest_price")
        self.assertEqual(kinds[10], "confirm_final_price")
        # Failure D: GST asked once, never again after the supplier answered.
        self.assertEqual(sum(1 for reply in replies if "including or excluding GST" in reply), 1)
        # Failure E: payment terms from the tender (30 days), never 15.
        self.assertTrue(any("30 days after accepted delivery and invoice" in reply for reply in replies))
        self.assertFalse(any("15 days" in reply for reply in replies))
        # Final summary: ₹150 incl. GST, never ₹127; gross ₹15,000, higher than the written ₹13,216.
        summary = next(reply for _, kind, reply in log if kind == "summary")
        self.assertIn("150 rupees per metre, including GST", summary)
        self.assertNotIn("127", summary)
        self.assertEqual(offer["amounts"]["gross_paise"], 1500000)
        self.assertEqual(current["comparison"]["status"], "less_favourable")
        self.assertEqual(kinds[-1], "close_less_favourable")
        terms_, _ = vn.revision_terms_from_state(current)
        self.assertEqual(terms_["lines"][0]["unit_price_inr"], 150.0)

    def test_old_engine_outcome_is_preserved_in_the_fixture(self):
        # Documents the defect being fixed: the old engine treated the rejected 127 as the confirmed final price.
        self.assertEqual(FAILED["old_outcome"]["summary"]["unit_price_inr"], "127")
        self.assertEqual(FAILED["requirements_used"]["payment"]["days"], 15)


class GroundingTest(unittest.TestCase):
    def countered(self, supplier="SUP-01"):
        current = state(supplier, DECCAN_ORIGINAL if supplier == "SUP-01" else KONKAN_ORIGINAL)
        for line in (["150 rupees per metre.", "It is including GST."] if supplier == "SUP-01" else ["125 rupees per metre, GST extra."]):
            say(current, line)
        return current

    def test_model_cannot_turn_the_buyer_figure_into_a_supplier_offer(self):
        current = self.countered()
        wrong = interpretation(intent="new_supplier_offer", supplier_price={
            "amount": 127, "basis": "per_unit", "includes_gst": True, "stance": "final", "corrects_previous": False,
            "condition": None, "evidence": "127 rupees per metre"}, counteroffer_response="not_addressed")
        action, _, _ = say(current, "No, 127 rupees per metre is way lesser than what we planned.", wrong)
        self.assertEqual(current["lines"][0]["offer"]["unit_price_inr"], "150")
        self.assertEqual(current["counteroffers"][0]["status"], "rejected")
        self.assertEqual(action["kind"], "ask_lowest_price")

    def test_model_acceptance_contradicted_by_a_refusal_is_not_applied(self):
        current = self.countered()
        action, _, _ = say(current, "No, that is too low.", interpretation(intent="accept_buyer_counteroffer",
                                                                         counteroffer_response="accepted"))
        self.assertNotEqual(current["counteroffers"][0]["status"], "accepted")
        self.assertEqual(current["lines"][0]["offer"]["origin"], "supplier")
        self.assertEqual(action["kind"], "counteroffer_repeat")

    def test_price_not_spoken_is_not_recorded(self):
        current = state()
        say(current, "Our price is good.", interpretation(intent="new_supplier_offer", supplier_price={
            "amount": 140, "basis": "per_unit", "includes_gst": True, "stance": "offer", "corrects_previous": False,
            "condition": None, "evidence": "price"}))
        self.assertIsNone(current["lines"][0]["offer"])
        self.assertIn("not in the supplier's words", " ".join(current["turns"][-1]["grounding"]["rejected"]))

    def test_short_yes_applies_only_to_the_pending_question(self):
        current = self.countered("SUP-03")
        say(current, "Yes.")                       # accepts the 108 counteroffer (pending question)
        action, _, _ = say(current, "Yes.")         # delivery question: confirms delivery only
        self.assertEqual(current["delivery"]["days"], 12)
        self.assertEqual(current["lines"][0]["offer"]["unit_price_inr"], "108")
        self.assertEqual(action["kind"], "ask_payment")

    def test_yes_to_an_either_or_gst_question_sets_nothing_and_the_question_changes(self):
        current = state()
        say(current, "150 rupees per metre.")
        action, reply, _ = say(current, "Yes.")
        self.assertIsNone(current["lines"][0]["offer"]["includes_gst"])
        self.assertEqual(action["kind"], "ask_gst_included")
        self.assertIn("include GST?", reply)
        say(current, "Yes.")
        self.assertTrue(current["lines"][0]["offer"]["includes_gst"])

    def test_later_explicit_acceptance_of_a_rejected_counteroffer(self):
        current = self.countered()
        say(current, "No, 127 is too low.")
        action, _, _ = say(current, "Okay fine, I'll accept 127 per metre then.", interpretation(
            intent="accept_buyer_counteroffer", counteroffer_response="accepted",
            referenced_offer={"amount": 127, "basis": "per_unit", "origin": "buyer"}))
        offer = current["lines"][0]["offer"]
        self.assertEqual((offer["unit_price_inr"], offer["origin"]), ("127", "buyer_counteroffer_accepted"))
        self.assertEqual(current["counteroffers"][0]["status"], "accepted")
        self.assertEqual(action["kind"], "ask_delivery")

    def test_gst_correction_is_recorded_and_resets_the_summary(self):
        current = self.countered("SUP-03")
        for line in ["Yes.", "Yes.", "Yes."]:
            say(current, line)
        self.assertIsNotNone(current["summary"])
        say(current, "Sorry, one correction, GST is included, not extra.")
        self.assertTrue(current["lines"][0]["offer"]["includes_gst"])
        self.assertTrue(any(row["field"] == "gst_basis" for row in current["corrections"]))
        self.assertFalse(current["supplier_confirmed"])

    def test_delivery_correction_updates_only_delivery(self):
        current = self.countered("SUP-03")
        say(current, "Yes.")
        say(current, "Yes.")
        say(current, "Delivery will take 13 days, not 12.")
        self.assertEqual(current["delivery"]["days"], 13)
        self.assertEqual(current["lines"][0]["offer"]["unit_price_inr"], "108")
        self.assertTrue(any(row["field"] == "delivery" for row in current["corrections"]))

    def test_hindi_browser_run_2_garbled_price_is_never_negotiated(self):
        # Exact SIE Whisper outputs: turn 1 lost "एक सौ पच्चीस"; the later "हाजी, 30 दिन का भुगतान ठीक है" answered
        # a GST question in the old engine. Now no price is invented and no yes applies to the wrong field.
        current = state("SUP-03", KONKAN_ORIGINAL, "hi")
        kinds = [say(current, text)[0]["kind"] for text in ["जेस रुपेय प्रती मीतर, जेस्टी अलग.", "हाजी, 108 रुपए चलेगा",
                                                           "हाजी, 30 दिन का भुगतान ठीक है"]]
        self.assertEqual(kinds[0], "repeat_price")
        self.assertFalse(current["facts"]["tax_basis"]["includes_gst"])
        self.assertNotEqual(kinds[-1], "summary")
        self.assertFalse(current["supplier_confirmed"])

    def test_yes_about_payment_does_not_answer_a_gst_question(self):
        current = state()
        say(current, "150 rupees per metre.")
        action, _, _ = say(current, "Yes, 30 days payment is fine.")
        self.assertIsNone(current["lines"][0]["offer"]["includes_gst"])
        self.assertIn("payment", " ".join(current["turns"][-1]["grounding"]["conflicts"]) + str(current.get("payment")))

    def test_supplier_payment_of_15_days_is_non_compliant(self):
        current = self.countered("SUP-03")
        for line in ["Yes.", "Yes.", "We need payment within 15 days.", "No, 15 days only."]:
            action, _, _ = say(current, line)
        self.assertEqual(current["payment"]["days"], 15)
        self.assertEqual(action["kind"], "close_non_compliant")
        self.assertIn("payment", current["non_compliance"])
        self.assertIsNone(vn.revision_terms_from_state(current)[0])

    def test_hinglish_browser_run_unintelligible_transcripts_end_safely(self):
        # Exact SIE Whisper outputs from the Hinglish browser run (synthetic English voice reading Roman Hindi).
        current = state(language="hinglish")
        kinds = [say(current, text)[0]["kind"] for text in ["Hammer out rate 6R20 per meter is GSTLN.", "Así que, esa va a jugar.",
                                                           "Han, Dustin may delivery for Jaegi.", "Hanji, these didn't go payment fee pay.",
                                                           "Haan."]]
        self.assertEqual(kinds[2], "spell_amount")
        self.assertEqual(kinds[-1], "close_unresolved")
        self.assertIsNone(current["lines"][0]["offer"])
        self.assertIsNone(vn.revision_terms_from_state(current)[0])

    def test_repeated_unclear_speech_changes_strategy_then_ends_safely(self):
        current = state()
        kinds = [say(current, "Hmm.")[0]["kind"] for _ in range(5)]
        self.assertEqual(kinds[:2], ["repeat_price", "repeat_price"])
        self.assertEqual(kinds[2], "spell_amount")
        self.assertEqual(kinds[-1], "close_unresolved")


class ResponseChecksTest(unittest.TestCase):
    def test_summary_with_a_rejected_counteroffer_fails_grounding(self):
        current = state()
        for line in ["150 rupees per metre.", "It is including GST.", "No, 127 is too low."]:
            say(current, line)
        current["delivery"] = {"days": 10, "count": "10", "unit": "day", "check": {"status": "within"}}
        current["payment"] = {"days": 30}
        fake = {"kind": "summary", "unit_inr": "127", "includes_gst": True, "gst_pct": "18", "days": 10, "pay_days": 30,
                "condition": "after accepted delivery and invoice", "gross_paise": 1270000}
        check = vn.grounding_check(fake, current)
        self.assertEqual(check["status"], "failed")

    def test_policy_check_rejects_a_15_day_payment_question(self):
        current = state()
        result = vn.policy_check({"kind": "ask_payment", "days": 15, "condition": "after delivery"}, current, {})
        self.assertEqual(result["status"], "failed")
        ok = vn.policy_check({"kind": "ask_payment", "days": 30, "condition": "after accepted delivery and invoice"}, current, {})
        self.assertEqual(ok["status"], "verified")

    def test_checks_are_independent_and_not_applicable_is_not_a_pass(self):
        current = state()
        action, text, meta = vn.respond(current, vn.parse_turn("Hello.", current["pending"], current["lines"]))
        result = vn.validate(action, text, meta, current)
        self.assertEqual(set(result["checks"]), {"grounding", "financial", "policy", "authority"})
        self.assertEqual(result["checks"]["financial"]["status"], "not_applicable")

    def test_phrasing_verification(self):
        from routes.negotiation_voice import check_phrasing
        current = state("SUP-03", KONKAN_ORIGINAL)
        current["turns"].append({"text": "125 rupees per metre, GST extra."})
        action, template, meta = vn.respond(current, vn.parse_turn("125 rupees per metre, GST extra.", "price", current["lines"]))
        self.assertEqual(action["kind"], "counteroffer")
        good = "Thanks. Could you do 108 rupees per metre, excluding GST?"
        self.assertTrue(check_phrasing(good, action, meta, current)[0])
        for bad in ["Thanks. Could you do 108 rupees a metre?",                                  # exact phrase missing
                    "Could you offer 108 rupees per metre, excluding GST? Or 105?",                # extra figure, 2 questions
                    "Our budget allows 108 rupees per metre, excluding GST. Can you do it?",       # confidential wording
                    "Could you offer 108 rupees per metre, excluding GST? You have won the order."]:  # authority
            self.assertFalse(check_phrasing(bad, action, meta, current)[0], bad)


class ProvenanceTest(unittest.TestCase):
    def confirmed(self):
        current = state("SUP-03", KONKAN_ORIGINAL)
        for line in ["125 rupees per metre, GST extra.", "Yes.", "Yes, we can.", "Yes.", "Yes, that's final."]:
            say(current, line)
        return current

    def test_independent_transcript_supports_every_field(self):
        current = self.confirmed()
        result = vn.verify_provenance(current, "125 rupees per metre, GST extra. Yes. Yes, we can. Yes. Yes, that's final.")
        self.assertTrue(result["supported"])
        fields = {row["field"]: row for row in result["fields"]}
        self.assertEqual(fields["unit_price"]["origin"], "buyer_counteroffer_accepted")
        self.assertEqual(fields["delivery"]["confirmed_by"], "affirmation")

    def test_unsupported_supplier_figure_blocks(self):
        current = state("SUP-03", KONKAN_ORIGINAL)
        for line in ["125 rupees per metre, GST extra.", "We can do 118 per metre plus GST.", "Yes.", "Yes.", "Yes."]:
            say(current, line)
        result = vn.verify_provenance(current, "125 rupees per metre GST extra. We can do 180 per metre. Yes. Yes. Yes.")
        self.assertFalse(result["supported"])


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.db.tenders.insert_one({"tender_id": "TND-T", "title": "Wire", "description": "",
                                    "items": [{"sku": "CBL-4-FRLS", "quantity": 100}],
                                    "budget_ceiling": {"amount_inr": 15000, "includes_gst": True},
                                    "intelligence_documents": [{"document_id": DOC_ID, "filename": "master.pdf"}]})
        self.db.tender_documents.insert_one({"_id": DOC_ID, "state": "ready"})
        for page in PAGES:
            self.db.tender_pages.insert_one({"document_id": DOC_ID, **page})
        self.original = DECCAN_ORIGINAL
        self.patches = [patch("routes.negotiation_voice.get_db", return_value=self.db),
                        patch("spend_guard.check", return_value=None),
                        patch("routes.negotiation_voice.original_quotation", side_effect=lambda *_: (None, self.original)),
                        patch("routes.negotiation_voice.enqueue", side_effect=lambda function, *args: function(*args)),
                        patch("procurement.tender_budget", return_value={"status": "confirmed", "ceiling": {"amount_inr": 15000, "includes_gst": True}})]
        for item in self.patches:
            item.start()
        self.guard = patch("demo_models.DemoModels.guard", return_value=SAFE)
        self.guard_mock = self.guard.start()
        self.client = app.test_client()

    def tearDown(self):
        patch.stopall()

    def create(self, supplier="SUP-01", replay=True):
        response = self.client.post("/voice-api/negotiations", headers=ORIGIN, json={
            "tender_id": "TND-T", "supplier_id": supplier, "language": "en", "consent": True, "replay": replay})
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()["session"]

    def turn(self, session_id, text, version):
        return self.client.post(f"/voice-api/negotiations/{session_id}/turns", headers=ORIGIN,
                                json={"text": text, "expected_version": version}).get_json()

    def test_requirements_come_from_the_tender_document(self):
        session = self.create()
        self.assertEqual(session["requirements"]["payment"]["days"], 30)
        self.assertEqual(session["requirements"]["payment"]["status"], "resolved")

    def test_failed_session_replay_through_the_route(self):
        session = self.create()
        version, replies, ignored = session["version"], [], 0
        for turn in FAILED["turns"]:
            reply = self.turn(session["_id"], turn["text"], version)
            if reply.get("ignored"):
                ignored += 1
                continue
            replies.append(reply["response"])
            version = reply["session"]["version"]
        stored = self.db.negotiation_sessions.find_one({"_id": session["_id"]})
        self.assertEqual(ignored, 1)
        self.assertTrue(all(row["approved"] for row in replies))
        self.assertTrue(all(set(row["checks"]) == {"grounding", "financial", "policy", "authority", "guard"} for row in replies))
        self.assertEqual(stored["lines"][0]["offer"]["unit_price_inr"], "150")
        self.assertEqual(stored["counteroffers"][0]["status"], "rejected")
        self.assertEqual(stored["outcome"], "supplier_confirmed")
        texts = [row["text"] for row in replies]
        self.assertFalse(any("15 days" in text for text in texts))
        ended = self.client.post(f"/voice-api/negotiations/{session['_id']}/end", headers=ORIGIN)
        self.assertEqual(ended.status_code, 202)
        verification = self.db.negotiation_sessions.find_one({"_id": session["_id"]})["verification"]
        final = verification["final_offer"]
        self.assertEqual((final["gross_paise"], final["comparison"], final["increase_gross_paise"]), (1500000, "less_favourable", 178400))
        self.assertNotIn("savings_gross_paise", final)
        self.assertEqual(verification["revision"]["status"], "not_created")

    def test_reasoning_failure_falls_back_to_deterministic_and_stays_validated(self):
        session = self.create()
        failure = ProviderFailure("reasoning", "unavailable", "No negotiation reasoning model answered.")
        with patch("negotiation_intelligence.reasoning_enabled", return_value=True), \
                patch("negotiation_intelligence.interpret", side_effect=failure), \
                patch("negotiation_intelligence.phrase", side_effect=AssertionError("no phrasing after a reasoning failure")):
            reply = self.turn(session["_id"], "150 rupees per metre including GST.", session["version"])
        self.assertTrue(reply["response"]["approved"])
        self.assertEqual(reply["interpretation"]["source"], "deterministic_fallback")
        stored = self.db.negotiation_sessions.find_one({"_id": session["_id"]})
        self.assertEqual(stored["lines"][0]["offer"]["unit_price_inr"], "150")

    def test_llm_interpretation_and_verified_phrasing_reach_speech_only_after_guard(self):
        session = self.create()
        version = session["version"]
        for text in ["150 rupees per metre.", "It is including GST."]:
            version = self.turn(session["_id"], text, version)["session"]["version"]
        rejection = interpretation(intent="reject_buyer_counteroffer", counteroffer_response="rejected",
                                   referenced_offer={"amount": 127, "basis": "per_unit", "origin": "buyer"})
        phrased = "Understood, thanks for telling me. What is the lowest price per metre you can offer?"
        with patch("negotiation_intelligence.reasoning_enabled", return_value=True), \
                patch("negotiation_intelligence.interpret", return_value=(rejection, {"provider": "Groq", "model": "test-model"})), \
                patch("negotiation_intelligence.phrase", return_value=(phrased, {"model": "test-model"})):
            reply = self.turn(session["_id"], "No, 127 rupees per metre is way lesser than what we planned.", version)
        self.assertEqual(reply["response"]["text"], phrased)
        self.assertIn(phrased, [call.args[0] for call in self.guard_mock.call_args_list])
        stored = self.db.negotiation_sessions.find_one({"_id": session["_id"]})
        self.assertEqual(stored["counteroffers"][0]["status"], "rejected")
        self.assertEqual(stored["turns"][-1]["interpretation"]["source"], "llm")

    def test_unsafe_phrasing_falls_back_to_the_template(self):
        session = self.create()
        version = session["version"]
        with patch("negotiation_intelligence.reasoning_enabled", return_value=True), \
                patch("negotiation_intelligence.interpret", side_effect=ProviderFailure("reasoning", "unavailable", "x")):
            version = self.turn(session["_id"], "150 rupees per metre.", version)["session"]["version"]
        leak = "Our budget ceiling is 15,000 rupees. Does that include GST?"
        with patch("negotiation_intelligence.reasoning_enabled", return_value=True), \
                patch("negotiation_intelligence.interpret", return_value=(interpretation(pending_answer="not_addressed"), {"model": "m"})), \
                patch("negotiation_intelligence.phrase", return_value=(leak, {"model": "m"})):
            reply = self.turn(session["_id"], "Hmm, let me think.", version)
        self.assertNotIn("budget", reply["response"]["text"])
        self.assertNotIn("15,000", json.dumps(reply["session"]))

    def test_guard_failure_on_a_phrased_reply_blocks_it(self):
        session = self.create()
        verdicts = iter([{"verdict": "unsafe", "allowed": False, "raw": "Safety: Unsafe"}, SAFE])
        self.guard_mock.side_effect = lambda text, stage: next(verdicts)
        reply = self.turn(session["_id"], "150 rupees per metre including GST.", session["version"])
        self.assertEqual(reply["response"]["text"], vn.SAFE_CLARIFY["en"])
        self.assertEqual(reply["response"]["checks"]["guard"]["status"], "safe")
        self.assertTrue(reply["response"]["blocked_candidate"])
        self.assertEqual(self.db.negotiation_sessions.find_one({"_id": session["_id"]})["counteroffers"], [])

    def test_live_audio_turn_rejects_silence_without_a_model_request(self):
        session = self.create(replay=False)
        with patch("demo_models.DemoModels.transcribe", side_effect=AssertionError("silence must not be transcribed")):
            reply = self.client.post(f"/voice-api/negotiations/{session['_id']}/turns", headers=ORIGIN,
                                     data={"expected_version": str(session["version"]), "audio": (io.BytesIO(tone_wav(2.05, 0.0)), "turn.wav")},
                                     content_type="multipart/form-data").get_json()
        self.assertTrue(reply["ignored"])
        self.assertEqual(reply["reason"], "silence")
        stored = self.db.negotiation_sessions.find_one({"_id": session["_id"]})
        self.assertEqual(stored["turns"], [])
        self.assertEqual(len(stored["ignored_segments"]), 1)

    def live_turn(self, session_id, version, text):
        with patch("demo_models.DemoModels.transcribe", return_value={"text": text}):
            return self.client.post(f"/voice-api/negotiations/{session_id}/turns", headers=ORIGIN,
                                    data={"expected_version": str(version), "audio": (io.BytesIO(tone_wav(1.5, 0.3)), "turn.wav")},
                                    content_type="multipart/form-data").get_json()

    def test_verified_live_session_creates_a_revision_from_supplier_only_audio(self):
        self.original = KONKAN_ORIGINAL
        session = self.create("SUP-03", replay=False)
        version = session["version"]
        script = ["125 rupees per metre, GST extra.", "Yes.", "Yes, we can.", "Yes.", "Yes, that's final."]
        for text in script:
            reply = self.live_turn(session["_id"], version, text)
            version = reply["session"]["version"]
        self.assertEqual(len(self.db.negotiation_audio.find({"session_id": session["_id"]})), 5)
        with patch("demo_models.DemoModels.transcribe", return_value={"text": " ".join(script)}), \
                patch("routes.negotiation_voice.create_revision_from_terms", return_value={"status": "created", "submission_id": "bid-r"}) as create:
            self.client.post(f"/voice-api/negotiations/{session['_id']}/end", headers=ORIGIN)
        verification = self.db.negotiation_sessions.find_one({"_id": session["_id"]})["verification"]
        self.assertEqual(verification["audio_source"], "supplier turns only")
        self.assertTrue(verification["provenance"]["supported"])
        self.assertEqual(verification["revision"]["status"], "created")
        terms_ = create.call_args.args[3]
        self.assertEqual((terms_["lines"][0]["unit_price_inr"], terms_["delivery_days"], terms_["payment_days"]), (108.0, 12, 30))
        self.assertEqual(verification["final_offer"]["gross_paise"], 1274400)
        self.assertEqual(verification["final_offer"]["savings_gross_paise"], 200600)

    def test_independent_transcript_disagreement_blocks_the_revision(self):
        self.original = KONKAN_ORIGINAL
        session = self.create("SUP-03", replay=False)
        version = session["version"]
        for text in ["125 rupees per metre, GST extra.", "We can do 118 per metre plus GST.", "Yes.", "Yes.", "Yes."]:
            version = self.live_turn(session["_id"], version, text)["session"]["version"]
        self.assertTrue(self.db.negotiation_sessions.find_one({"_id": session["_id"]})["supplier_confirmed"])
        with patch("demo_models.DemoModels.transcribe",
                   return_value={"text": "125 rupees per metre, GST extra. We can do 180 per metre plus GST. Yes. Yes. Yes."}), \
                patch("routes.negotiation_voice.create_revision_from_terms", side_effect=AssertionError("must not be created")):
            self.client.post(f"/voice-api/negotiations/{session['_id']}/end", headers=ORIGIN)
        verification = self.db.negotiation_sessions.find_one({"_id": session["_id"]})["verification"]
        self.assertEqual(verification["revision"]["status"], "needs_review")
        self.assertIn("unit_price", verification["revision"]["unsupported"])


if __name__ == "__main__":
    unittest.main()
