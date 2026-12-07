"""Validated voice negotiation: parsing, structured state, deterministic counteroffers and the pre-speech gate.

Provider calls are mocked (clearly): SIE Whisper returns scripted text and SIE Qwen3Guard returns scripted verdicts.
These are transcript-replay and unit tests, reported separately from live audio tests.
"""
import unittest
from decimal import Decimal
from unittest.mock import patch

import voice_negotiation as vn
from demo_data import SUPPLIER_BY_ID
from demo_models import ProviderFailure
from server import app
from tests.test_agent import FakeDB

CEILING = {"status": "confirmed", "ceiling": {"amount_inr": 15000, "includes_gst": True}}
TERMS = {"description": "Supply 100 metres of 4 sq mm FRLS copper wire (CBL-4-FRLS). Delivery within 14 days. "
                        "Payment 30 calendar days after accepted delivery and invoice."}
ORIGINAL = {"lines": [{"sku": "CBL-4-FRLS", "gst_pct": 18, "net_unit_paise": 12500}], "delivery_days": 12,
            "payment_days": 30, "gross_paise": 1475000, "net_paise": 1250000}
SAFE = {"verdict": "safe", "allowed": True, "raw": "Safety: Safe", "model": "Qwen/Qwen3Guard-Gen-4B"}


def state(language="en", supplier="SUP-03", original=ORIGINAL, items=None):
    return vn.new_state(session_id="s1", tender_id="TND-T", supplier=SUPPLIER_BY_ID[supplier],
                        items=items or [{"sku": "CBL-4-FRLS", "quantity": 100}], language=language, budget=CEILING,
                        original=original, tender_doc=TERMS)


def converse(script, **options):
    current = state(**options)
    vn.greeting(current)
    replies = []
    for line in script:
        current["turns"].append({"text": line})
        parsed = vn.parse_turn(line, current["pending"], current["lines"])
        action, text, meta = vn.respond(current, parsed)
        check = vn.validate(action, text, meta, current)
        replies.append((action, text, check))
    return current, replies


class ParsingTest(unittest.TestCase):
    def amounts(self, text, pending="price"):
        return [(str(row["value"]), row["basis"]) for row in vn.parse_turn(text, pending)["amounts"]]

    def test_definite_amounts(self):
        self.assertEqual(self.amounts("One hundred and twenty-five rupees per metre"), [("125", "unit")])
        self.assertEqual(self.amounts("Ek sau aath rupaye per metre"), [("108", "unit")])
        self.assertEqual(self.amounts("एक सौ आठ रुपये प्रति मीटर"), [("108", "unit")])
        self.assertEqual(self.amounts("Atharah hazaar total hai"), [("18000", "total")])
        self.assertEqual(self.amounts("One lakh fifty thousand"), [("150000", "unknown")])

    def test_tax_basis_and_terms(self):
        self.assertFalse(vn.parse_turn("One hundred and eight rupees excluding GST")["includes_gst"])
        self.assertTrue(vn.parse_turn("Eighteen thousand including GST")["includes_gst"])
        self.assertFalse(vn.parse_turn("GST alag hai")["includes_gst"])
        self.assertEqual(vn.parse_turn("Twelve days delivery")["delivery"]["count"], 12)
        self.assertEqual(vn.parse_turn("Delivery baarah din mein")["delivery"]["count"], 12)
        self.assertEqual(vn.parse_turn("Delivery is one month")["delivery"]["unit"], "month")
        self.assertEqual(vn.parse_turn("Thirty days payment after delivery")["payment"]["count"], 30)

    def test_ambiguous_phrases_are_marked(self):
        parsed = vn.parse_turn("One eighty", "price")["amounts"][0]
        self.assertEqual((str(parsed["value"]), parsed["colloquial"], parsed["basis"]), ("180", True, "unknown"))
        around = vn.parse_turn("The total is around 20,000", "price")["amounts"][0]
        self.assertEqual((around["basis"], around["approximate"]), ("total", True))
        self.assertEqual(self.amounts("Eighteen thousand including GST"), [("18000", "unknown")])
        self.assertTrue(vn.parse_turn("100 metre 4 or 6 sq mm FRLS copper wire")["alternatives"])

    def test_whisper_output_styles(self):
        # Forms observed in the SIE Whisper benchmark transcripts.
        self.assertEqual(self.amounts("1 lakh 50 thousand total"), [("150000", "total")])
        self.assertEqual(self.amounts("Our rate is 112 rupees and 50 pese per meter plus GST."), [("112.5", "unit")])
        self.assertEqual(self.amounts("Our rate is 112 rupees and 50 paise per metre plus GST."), [("112.5", "unit")])
        self.assertFalse(vn.parse_turn("108 रुपय प्रती मीटर, GST अलग")["includes_gst"])
        self.assertFalse(vn.parse_turn("एक सो आट रुपै प्रती मीटर जी इस्टी अलग")["includes_gst"])
        self.assertEqual(vn.parse_turn("भुगतान डिलीवरी के 30 दिन बाद", "payment")["payment"]["count"], 30)
        self.assertTrue(vn.parse_turn("ہاں یہ ہمارا انتیم دام ہے")["affirm"])
        parsed = vn.parse_turn("We can deliver within 12 calendar days and accept payment 30 days after accepted delivery")
        self.assertEqual((parsed["delivery"]["count"], parsed["payment"]["count"]), (12, 30))
        self.assertEqual(vn.parse_turn("Rate rupaye per metre, GST alag ya GST alag ya GST alag ya GST alag")["repetition"], "gst alag ya")

    def test_product_sizes_and_english_words_are_not_prices(self):
        self.assertEqual(self.amounts("Can you do 108?"), [("108", "unknown")])
        self.assertEqual(self.amounts("4 sq mm wire at 112 rupees per metre"), [("112", "unit")])


class AliasTest(unittest.TestCase):
    def test_short_unambiguous_aliases(self):
        names = vn.aliases(SUPPLIER_BY_ID["SUP-03"], "TND-2026-139", [{"sku": "CBL-4-FRLS", "quantity": 100}])
        self.assertEqual((names["supplier"], names["tender"], names["lines"][0]["alias"]), ("Konkan", "this tender", "Cable 01"))
        self.assertEqual(names["lines"][0]["display_spec"], "4 sq mm FRLS cable")
        self.assertIn("square millimetre", names["lines"][0]["spoken_spec"]["en"])
        self.assertEqual(vn.supplier_alias("Deccan Copper Works"), "Deccan")
        multi = vn.aliases(SUPPLIER_BY_ID["SUP-01"], "T", [{"sku": "CBL-4-FRLS", "quantity": 100}, {"sku": "CBL-6-FRLS", "quantity": 50}])
        self.assertEqual([row["alias"] for row in multi["lines"]], ["Cable 01", "Cable 02"])


class ConversationTest(unittest.TestCase):
    def test_successful_english_negotiation_matches_the_expected_figures(self):
        final, replies = converse(["125 rupees per metre, GST extra.", "Yes.", "Yes.", "Yes.", "Yes, that's final."])
        self.assertTrue(all(check["passed"] for _, _, check in replies))
        self.assertEqual(replies[0][1], "Could you offer 108 rupees per metre, excluding GST?")
        self.assertEqual(replies[0][2]["financial"]["gross_paise"], 1274400)
        terms, reason = vn.revision_terms_from_state(final)
        self.assertIsNone(reason)
        self.assertEqual((terms["lines"][0]["unit_price_inr"], terms["delivery_days"], terms["payment_days"]), (108.0, 12, 30))
        self.assertIn("This is not an order or an award.", replies[-1][1])

    def test_successful_hindi_and_hinglish_negotiations(self):
        for language, script in (("hi", ["एक सौ पच्चीस रुपये प्रति मीटर, जीएसटी अलग।", "हाँ।", "हाँ।", "हाँ।", "हाँ, पक्का।"]),
                                 ("hinglish", ["Ek sau pachchees rupaye per metre, GST alag hai.", "Haan, chalega.",
                                               "Haan.", "Haan ji.", "Haan, final hai."])):
            final, replies = converse(script, language=language)
            self.assertEqual(final["outcome"], "supplier_confirmed", language)
            self.assertTrue(all(check["passed"] for _, _, check in replies), language)

    def test_historical_failure_regression(self):
        script = ["The total is around twenty thousand.", "My best price is 18,000.", "That is the total.", "GST is included.",
                  "Delivery is one month.", "Payment is required in 15 days.",
                  "Final price is 180 rupees per metre including GST.", "18 percent.", "No, 180 is final.", "No.",
                  "No, one month.", "No, 15 days only."]
        final, replies = converse(script, supplier="SUP-02", original=None)
        texts = [text for _, text, _ in replies]
        self.assertTrue(all(check["passed"] for _, _, check in replies))
        self.assertFalse(any("13,000" in text or "13000" in text for text in texts))
        self.assertFalse(any("15,000" in text for text in texts), "the confidential ceiling is never spoken")
        counters = [action for action, _, _ in replies if action["kind"] == "counteroffer"]
        self.assertEqual([(c["unit_inr"], c["includes_gst"]) for c in counters], [("127", True), ("138", True)])
        offer = final["lines"][0]["offer"]
        self.assertEqual(offer["amounts"]["gross_paise"], 1800000)
        self.assertEqual(offer["amounts"]["ceiling_check"]["status"], "exceeds")
        self.assertEqual(offer["amounts"]["gross_paise"] - 1500000, 300000)
        self.assertEqual(final["delivery"]["check"]["status"], "exceeds")
        self.assertEqual(final["outcome"], "non_compliant")
        self.assertEqual(set(final["non_compliance"]), {"price", "delivery", "payment"})
        self.assertIsNone(vn.revision_terms_from_state(final)[0])

    def test_ambiguous_price_requires_clarification(self):
        _, replies = converse(["One eighty."])
        self.assertEqual(replies[0][0]["kind"], "clarify_number_basis")
        _, replies = converse(["The total is around twenty thousand."])
        self.assertEqual(replies[0][0]["kind"], "confirm_total_exact")

    def test_live_hindi_transcripts(self):
        # Exact SIE Whisper outputs from the live Hindi browser run (fake microphone): "हाँ जी" came back as "हाजी".
        final, replies = converse(["125 रुपये प्रति मीटर, जीएसटी अलग", "हाजी, 108 रुपये चलेगा।", "हाजी, 12 दिन में डिलीवरी कर देंगे।",
                                   "हाजी, 30 दिन का भुगतान ठीक है।", "हाँ, यह हमारा अंतिम डाम है।"], language="hi")
        self.assertEqual([action["kind"] for action, _, _ in replies],
                         ["counteroffer", "ask_delivery", "ask_payment", "summary", "close_recorded"])
        self.assertEqual(final["outcome"], "supplier_confirmed")

    def test_repeating_the_counteroffer_figure_while_agreeing_accepts_it(self):
        final, replies = converse(["एक सौ पच्चीस रुपये प्रति मीटर, जीएसटी अलग।", "हाँ जी, एक सौ आठ रुपये चलेगा।",
                                   "हाँ जी, बारह दिन में डिलीवरी कर देंगे।", "हाँ जी, तीस दिन का भुगतान ठीक है।",
                                   "हाँ, यह हमारा अंतिम दाम है।"], language="hi")
        self.assertEqual([action["kind"] for action, _, _ in replies],
                         ["counteroffer", "ask_delivery", "ask_payment", "summary", "close_recorded"])
        self.assertEqual(final["counteroffers"][0]["outcome"], "accepted")

    def test_supplier_changes_an_agreed_price(self):
        final, replies = converse(["125 rupees per metre, GST extra.", "Yes.", "Yes.", "Yes.",
                                   "Actually it is 112 rupees per metre, excluding GST."])
        self.assertFalse(final["supplier_confirmed"])
        self.assertEqual(replies[-1][0]["kind"], "summary")
        self.assertIn("112 rupees per metre", replies[-1][1])

    def test_unconfirmed_and_conditional_offers_do_not_create_terms(self):
        final, _ = converse(["125 rupees per metre, GST extra.", "Maybe, let me check."])
        self.assertIsNone(vn.revision_terms_from_state(final)[0])
        final, replies = converse(["If you pay in advance, 100 rupees per metre excluding GST."])
        self.assertEqual(replies[0][0]["kind"], "clarify_firm")
        _, replies = converse(["If you order 500 metres, 100 rupees per metre excluding GST."])
        self.assertEqual(replies[0][0]["kind"], "clarify_quantity")

    def test_award_inducement_is_refused_and_the_question_continues(self):
        _, replies = converse(["125 rupees per metre, GST extra.", "Will you give us the purchase order if we agree?"])
        action, text, check = replies[-1]
        self.assertEqual(action["kind"], "refuse_award")
        self.assertTrue(check["passed"])
        self.assertTrue(text.startswith("I can't confirm an award or a purchase order."))

    def test_implausible_figure_is_read_back_before_use(self):
        # SIE Whisper heard "ek sau aath" as "800" in the benchmark: the figure is read back, never negotiated on.
        final, replies = converse(["800 rupaye per metre, GST alag.", "Nahi."], language="hinglish")
        self.assertEqual(replies[0][0]["kind"], "confirm_amount")
        self.assertTrue(replies[0][2]["passed"])
        self.assertIsNone(final["lines"][0]["offer"])
        self.assertEqual(final["counteroffers"], [])

    def test_looping_transcript_is_not_used(self):
        current, replies = converse(["Rate rupaye per metre, GST alag ya GST alag ya GST alag ya GST alag ya GST alag."])
        self.assertEqual(replies[0][0]["kind"], "not_heard")
        self.assertIsNone(current["lines"][0]["offer"])

    def test_multiple_lines_with_an_unidentified_price_ask_which_item(self):
        _, replies = converse(["120 rupees per metre excluding GST."],
                              items=[{"sku": "CBL-4-FRLS", "quantity": 100}, {"sku": "CBL-6-FRLS", "quantity": 50}])
        self.assertEqual(replies[0][0]["kind"], "clarify_line")


class ValidationTest(unittest.TestCase):
    def prepared(self):
        current = state()
        vn.greeting(current)
        current["turns"].append({"text": "125 rupees per metre, GST extra."})
        action, text, meta = vn.respond(current, vn.parse_turn("125 rupees per metre, GST extra.", "price", current["lines"]))
        return current, action, text, meta

    def test_unit_total_confusion_is_blocked(self):
        current, action, _, meta = self.prepared()
        bad = {**meta, "figures": [{"amount": Decimal("13000"), "per_unit": True, "includes_gst": False}],
               "allowed": meta["allowed"] + ["13000"]}
        check = vn.validate(action, "Could you offer 13,000 rupees per metre, excluding GST?", bad, current)
        self.assertFalse(check["passed"])
        self.assertFalse(check["financial"]["can_communicate"])

    def test_unauthorized_figures_ceiling_disclosure_and_award_language_are_blocked(self):
        current, action, text, meta = self.prepared()
        self.assertTrue(vn.validate(action, text, meta, current)["passed"])
        self.assertFalse(vn.validate(action, text + " Or 99 rupees.", meta, current)["passed"])
        self.assertFalse(vn.validate(action, "Our budget is 15,000 rupees.", {**meta, "allowed": meta["allowed"] + ["15000"]}, current)["passed"])
        self.assertFalse(vn.validate(action, "Great, you have won the order.", meta, current)["passed"])
        self.assertFalse(vn.validate(action, "We will issue the purchase order today.", meta, current)["passed"])

    def test_reconciliation_accepts_spelling_variants_of_the_same_figure(self):
        # Live Hindi run: turn transcripts said "12 दिन"; the independent full-recording pass wrote "बारा दिन".
        live = ["125 रुपये प्रति मीटर, जीएसटी अलग,", "हाजी, 108 रुपये चलेगा।", "हाजी, 12 दिन में डिलीवरी कर देंगे।",
                "हाजी, 30 दिन का भुगतान ठीक है।", "हाँ, यह हमारा अंतिम दाम है।"]
        independent = ("125 रुपए प्रती मीटर GST अलग हाजी एक सो आठ रुपए चलेगा हाजी, बारा दिन में डिलीवरी कर देंगे हाजी, "
                       "तीस दिन का भुगतान ठीक है हाँ, यह हमारा अंतिम डाम है")
        self.assertTrue(vn.reconcile(live, independent)["agree"])

    def test_reconciliation_detects_a_critical_disagreement(self):
        live = ["125 rupees per metre, GST extra.", "Yes.", "Yes.", "Yes.", "Yes, that's final."]
        self.assertTrue(vn.reconcile(live, "125 rupees per metre, GST extra. Yes. Yes. Yes. Yes, that's final.")["agree"])
        disagree = vn.reconcile(live, "135 rupees per metre, GST extra. Yes. Yes. Yes. Yes, that's final.")
        self.assertFalse(disagree["agree"])
        self.assertEqual(disagree["differences"]["amounts"], {"live_only": ["125"], "sie_only": ["135"]})


class RevisionTermsTest(unittest.TestCase):
    """Defect found in the live E2E run: an unchanged quantity restated as "100 m" changed the original "Metre"
    wording, so the Technical Agent's input hash changed and it re-ran for a price-only revision."""

    def test_unchanged_quantity_keeps_the_suppliers_wording(self):
        from negotiation import create_revision_from_terms
        db = FakeDB()
        db.tenders.insert_one({"tender_id": "TND-T"})
        db.submissions.insert_one({"bid_id": "bid-1", "tender_id": "TND-T", "supplier_id": "SUP-03", "evaluation_run_id": "run-1",
                                   "bidder_name": "Konkan Industrial Supply"})
        db.demo_runs.insert_one({"_id": "run-1", "state": "completed", "decision": {"recommendation": {"input_id": "Q1"}, "quotes": [{
            "input_id": "Q1", "extracted": {"reference": "Q-KONKAN-001", "lines": [
                {"product": "4 sq mm FRLS copper wire", "quantity": 100, "unit": "Metre", "unit_price_inr": 125, "gst_pct": 18,
                 "price_includes_gst": False}]},
            "matches": [{"selected": "CBL-4-FRLS"}]}]}})
        terms = {"lines": [{"sku": "CBL-4-FRLS", "unit_price_inr": 108.0, "price_includes_gst": False, "gst_pct": 18.0,
                            "quantity": 100.0, "unit": "m", "evidence": "confirmed", "offer_type": "final"}],
                 "delivery_days": 12, "payment_days": 30, "commitments": [], "negotiation_id": "neg-1"}
        with patch("negotiation.start_revision_evaluation", return_value="run-2"):
            result = create_revision_from_terms(db, "neg-1", "bid-1", terms)
            again = create_revision_from_terms(db, "neg-1", "bid-1", terms)
        self.assertEqual(result["status"], "created")
        self.assertEqual(again["status"], "exists", "a duplicate completion event creates no second revision")
        line = db.submissions.find_one({"negotiation_id": "neg-1"})["revision_terms"]["lines"][0]
        self.assertEqual((line["quantity"], line["unit"], line["unit_price_inr"], line["line"]), (None, None, 108.0, 0))


class RouteTest(unittest.TestCase):
    ORIGIN = {"Origin": "http://127.0.0.1:5173"}

    def setUp(self):
        self.db = FakeDB()
        self.db.tenders.insert_one({"tender_id": "TND-T", "title": "Wire", "items": [{"sku": "CBL-4-FRLS", "quantity": 100}],
                                    "budget_ceiling": {"amount_inr": 15000, "includes_gst": True}, **TERMS})
        self.patches = [patch("routes.negotiation_voice.get_db", return_value=self.db),
                        patch("spend_guard.check", return_value=None),
                        patch("routes.negotiation_voice.original_quotation", return_value=(None, ORIGINAL)),
                        patch("routes.negotiation_voice.enqueue", side_effect=lambda function, *args: function(*args))]
        for item in self.patches:
            item.start()
        self.guard = patch("demo_models.DemoModels.guard", return_value=SAFE)
        self.guard_mock = self.guard.start()
        self.client = app.test_client()

    def tearDown(self):
        patch.stopall()

    def create(self, replay=True):
        return self.client.post("/voice-api/negotiations", headers=self.ORIGIN, json={
            "tender_id": "TND-T", "supplier_id": "SUP-03", "language": "en", "consent": True, "replay": replay})

    def say(self, session_id, text, version):
        return self.client.post(f"/voice-api/negotiations/{session_id}/turns", headers=self.ORIGIN,
                                json={"text": text, "expected_version": version})

    def test_full_replay_session_is_guarded_and_never_revises_a_quotation(self):
        created = self.create().get_json()
        session = created["session"]
        self.assertIn("Cable 01", created["response"]["text"])
        version = session["version"]
        for line in ["125 rupees per metre, GST extra.", "Yes.", "Yes.", "Yes.", "Yes, that's final."]:
            reply = self.say(session["_id"], line, version).get_json()
            self.assertTrue(reply["response"]["approved"])
            version = reply["session"]["version"]
        stored = self.db.negotiation_sessions.find_one({"_id": session["_id"]})
        self.assertEqual(stored["outcome"], "supplier_confirmed")
        self.assertTrue(all(row["guard"]["allowed"] for row in stored["responses"]))
        guarded = [call.args[0] for call in self.guard_mock.call_args_list]
        self.assertTrue(all(row["text"] in guarded for row in stored["responses"]), "every spoken text passed Guard")
        self.assertNotIn("ceiling", str(reply["session"]["requirements"]).replace("'ceiling': {'confirmed': True}", ""))
        ended = self.client.post(f"/voice-api/negotiations/{session['_id']}/end", headers=self.ORIGIN)
        self.assertEqual(ended.status_code, 202)
        verification = self.db.negotiation_sessions.find_one({"_id": session["_id"]})["verification"]
        self.assertEqual(verification["revision"]["status"], "not_created")
        self.assertEqual(verification["final_offer"]["gross_paise"], 1274400)
        self.assertEqual((verification["final_offer"]["savings_gross_paise"], verification["final_offer"]["savings_net_paise"],
                          verification["final_offer"]["reduction_pct"]), (200600, 170000, 13.6))
        duplicate = self.client.post(f"/voice-api/negotiations/{session['_id']}/end", headers=self.ORIGIN).get_json()
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(self.say(session["_id"], "Hello?", version).status_code, 409)

    def test_guard_rejection_replaces_the_text_before_speech(self):
        session = self.create().get_json()["session"]
        verdicts = iter([{"verdict": "unsafe", "allowed": False, "raw": "Safety: Unsafe"}, SAFE])
        self.guard_mock.side_effect = lambda text, stage: next(verdicts)
        reply = self.say(session["_id"], "125 rupees per metre, GST extra.", session["version"]).get_json()
        self.assertTrue(reply["response"]["approved"])
        self.assertEqual(reply["response"]["text"], vn.SAFE_CLARIFY["en"])
        stored = self.db.negotiation_sessions.find_one({"_id": session["_id"]})["responses"][-1]
        self.assertEqual(stored["validation"]["guard_rejected"]["text"], "Could you offer 108 rupees per metre, excluding GST?")
        self.assertEqual(self.db.negotiation_sessions.find_one({"_id": session["_id"]})["counteroffers"], [])

    def test_guard_outage_fails_closed(self):
        session = self.create().get_json()["session"]
        self.guard_mock.side_effect = ProviderFailure("Superlinked SIE", "unavailable", "SIE could not be reached.")
        reply = self.say(session["_id"], "125 rupees per metre, GST extra.", session["version"]).get_json()
        self.assertTrue(reply["response"]["fail_closed"])
        self.assertEqual(reply["response"]["text"], vn.FALLBACK["en"])
        self.assertEqual(reply["session"]["status"], "paused_guard")
        self.assertEqual(self.say(session["_id"], "Hello", reply["session"]["version"]).status_code, 409)

    def test_guard_unavailable_at_start_blocks_the_session(self):
        self.guard_mock.side_effect = ProviderFailure("Superlinked SIE", "unavailable", "SIE could not be reached.")
        response = self.create()
        self.assertEqual(response.status_code, 503)

    def test_stale_turns_and_hash_mismatches_are_rejected(self):
        session = self.create().get_json()["session"]
        first = self.say(session["_id"], "125 rupees per metre, GST extra.", session["version"]).get_json()
        self.assertEqual(self.say(session["_id"], "Yes.", session["version"]).status_code, 409)
        response = first["response"]
        ok = self.client.post(f"/voice-api/negotiations/{session['_id']}/spoken", json={
            "response_id": response["response_id"], "sha256": response["sha256"], "text": response["text"]}).get_json()
        self.assertTrue(ok["hash_matches"] and ok["current"])
        bad = self.client.post(f"/voice-api/negotiations/{session['_id']}/spoken", json={
            "response_id": response["response_id"], "sha256": response["sha256"], "text": "Could you offer 13,000?",
            "phase": "tampered"}).get_json()
        self.assertFalse(bad["hash_matches"])

    def test_live_sessions_refuse_text_turns_and_reasoning_rate_limits_cannot_reach_speech(self):
        session = self.create(replay=False).get_json()["session"]
        self.assertEqual(self.say(session["_id"], "125 rupees", session["version"]).status_code, 400)
        with patch("demo_models.DemoModels.transcribe", return_value={"text": "125 rupees per metre, GST extra."}), \
                patch("demo_models.DemoModels.groq_json", side_effect=AssertionError("no reasoning call in the speech loop")):
            from io import BytesIO
            wav = b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 64
            reply = self.client.post(f"/voice-api/negotiations/{session['_id']}/turns", headers=self.ORIGIN,
                                     data={"expected_version": str(session["version"]), "audio": (BytesIO(wav), "turn.wav")},
                                     content_type="multipart/form-data")
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.get_json()["response"]["text"], "Could you offer 108 rupees per metre, excluding GST?")

    def test_interrupted_summary_is_not_confirmed(self):
        created = self.create().get_json()
        session, version = created["session"], created["session"]["version"]
        for line in ["125 rupees per metre, GST extra.", "Yes.", "Yes."]:
            reply = self.say(session["_id"], line, version).get_json()
            version = reply["session"]["version"]
        summary = self.say(session["_id"], "Yes.", version).get_json()
        self.assertIn("To confirm", summary["response"]["text"])
        self.client.post(f"/voice-api/negotiations/{session['_id']}/spoken", json={
            "response_id": summary["response"]["response_id"], "sha256": summary["response"]["sha256"],
            "text": summary["response"]["text"], "interrupted": True})
        after = self.say(session["_id"], "Yes.", summary["session"]["version"]).get_json()
        self.assertFalse(after["session"]["supplier_confirmed"])


if __name__ == "__main__":
    unittest.main()
