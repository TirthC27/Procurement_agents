"""Mandatory budget ceilings, live counteroffer validation, freight and discounts (independent fixtures A, B, C)."""
import copy
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

import financial
import tests.test_integration as integration
from demo_data import POLICY, PRODUCT_BY_ID
from demo_workflow import CommercialQuote, compare_quotes, evaluate_quote, grounded_quote, quote_status
from procurement import procurement_tender, rank_submissions, validate_ceiling
from routes.voice import authorised_figures, negotiation_state, offer_check
from server import app
from vapi_voice import CHECK_OFFER_TOOL, assistant_config

CEILING = {"amount_inr": 15000.0, "includes_gst": True}
CONFIRMED = {"status": "confirmed", "ceiling": CEILING, "reason": "Entered by the buyer.", "entered": CEILING, "extracted": None}
TENDER = {"id": "T", "items": [{"sku": "CBL-4-FRLS", "quantity": 100}], "mandatory_documents": ["quotation"], "budget": CONFIRMED}
STATE = {"quantity": 100, "unit": "m", "sku": "CBL-4-FRLS", "gst_pct": None, "ceiling": CEILING, "budget_status": "confirmed",
         "max_delivery_days": 14, "lines": 1}


def extracted(price, inclusive, *, delivery=7, period=None, total=None, **extra):
    values = {"supplier": "Deccan Copper Works", "reference": "DCW-1", "currency": "INR", "total_inr": total,
              "delivery_days": delivery, "payment_days": 30, "documents": ["quotation"], "evidence": [],
              "lines": [{"product": "4 sq mm FRLS copper wire", "quantity": 100, "unit": "m", "unit_price_inr": price,
                         "gst_pct": 18, "price_includes_gst": inclusive}], **extra}
    if period:
        values["delivery_period"] = period
    return values


@patch("demo_workflow.resolve_with_sie", return_value={"selected": "CBL-4-FRLS", "candidates": [], "reason": "match"})
class FixtureTests(unittest.TestCase):
    def evaluate(self, values, tender=TENDER):
        quote = evaluate_quote(values, tender, MagicMock(), lambda: {}, "Q1", derive_total=True)
        quote.update(input_id="Q1", fingerprint="f")
        quote["status"] = quote_status(quote)
        return quote

    def test_fixture_a_mandatory_budget(self, _match):
        # ₹15,000 incl. 18% GST for 100 m: ₹150/m gross; 150 / 1.18 = 127.1186… → ₹127.11 excl. GST.
        limits = financial.budget_limits(15000, 100, 18, budget_includes_gst=True)
        self.assertEqual((limits["max_gross_unit_inr_2dp"], limits["max_net_unit_inr_2dp"]), (Decimal("150.00"), Decimal("127.11")))
        within = self.evaluate(extracted(127.11, False))      # gross ₹14,998.98
        over = self.evaluate(extracted(127.12, False))        # gross ₹15,000.16
        self.assertEqual((within["gross_paise"], over["gross_paise"]), (1_499_898, 1_500_016))
        self.assertEqual(within["status"], "eligible")
        self.assertEqual(over["status"], "held")
        flag = next(flag for flag in over["flags"] if flag["code"] == "budget_ceiling")
        self.assertEqual((flag["evidence"]["excess_paise"], flag["evidence"]["compared_basis"]), (16, "gross including GST"))
        self.assertIsNone(compare_quotes([over], TENDER)["recommendation"])

    def test_fixture_b_failed_live_negotiation(self, _match):
        # ₹20,000 → ₹18,000 gross for 100 m incl. 18%; ceiling ₹15,000 incl.; delivery one month vs 14 days.
        position = financial.negotiation_position(STATE, 18000, "total", True, 100, gst_pct=18, delivery_count=1, delivery_unit="month")
        self.assertEqual(position["supplier_unit_gross_inr"], 180.0)
        self.assertEqual(position["ceiling_check"]["excess_paise"], 300_000)               # ₹3,000 over
        self.assertEqual((position["status"], position["counteroffer_unit_inr"]), ("exceeds", 150.0))
        self.assertEqual(position["delivery_check"]["status"], "exceeds")                 # ≥ 28 days > 14
        opening = financial.negotiation_position(STATE, 20000, "total", True, 100, gst_pct=18)
        self.assertEqual((opening["supplier_unit_gross_inr"], opening["ceiling_check"]["excess_paise"]), (200.0, 500_000))
        quote = self.evaluate(extracted(180, True, delivery=None, period={"count": 1, "unit": "month", "text": "one month"}))
        codes = {(flag["code"], flag["level"]) for flag in quote["flags"]}
        self.assertIn(("budget_ceiling", "hold"), codes)
        self.assertIn(("delivery_deadline", "hold"), codes)
        self.assertEqual(quote["status"], "held")
        self.assertIsNone(compare_quotes([quote], TENDER)["recommendation"])              # no award eligibility

    def test_fixture_c_valid_negotiation(self, _match):
        opening, revised = self.evaluate(extracted(125, False)), self.evaluate(extracted(108, False))
        self.assertEqual((opening["gross_paise"], revised["gross_paise"]), (1_475_000, 1_274_400))
        result = financial.negotiation_savings({**opening, "quantity": 100}, {**revised, "quantity": 100})
        self.assertEqual((result["savings_gross_paise"], result["reduction_pct"]), (200_600, 13.6))
        self.assertEqual((opening["status"], revised["status"]), ("eligible", "eligible"))  # both within ₹15,000

    def test_unresolved_ceiling_blocks_eligibility_and_none_does_not(self, _match):
        unresolved = {**TENDER, "budget": {"status": "unresolved", "ceiling": None, "reason": "stated in PDF"}}
        quote = self.evaluate(extracted(108, False), unresolved)
        self.assertIn(("budget_ceiling_unresolved", "clarify"), {(f["code"], f["level"]) for f in quote["flags"]})
        self.assertEqual(quote["status"], "needs_clarification")
        no_ceiling = {**TENDER, "budget": {"status": "none", "ceiling": None}}
        self.assertEqual(self.evaluate(extracted(300, False), no_ceiling)["status"], "eligible")  # an estimate is not a ceiling

    def test_exclusive_ceiling_compares_net(self, _match):
        exclusive = {**TENDER, "budget": {**CONFIRMED, "ceiling": {"amount_inr": 12000.0, "includes_gst": False}}}
        quote = self.evaluate(extracted(125, False), exclusive)        # net ₹12,500 > ₹12,000; gross not used
        flag = next(flag for flag in quote["flags"] if flag["code"] == "budget_ceiling")
        self.assertEqual((flag["evidence"]["compared_paise"], flag["evidence"]["excess_paise"]), (1_250_000, 50_000))

    def test_existing_records_without_charges_or_budget_still_evaluate(self, _match):
        legacy = {"id": "T", "items": [{"sku": "CBL-4-FRLS", "quantity": 100}], "mandatory_documents": ["quotation"]}
        quote = self.evaluate(extracted(112, False, total=13216), legacy)
        self.assertEqual((quote["gross_paise"], quote["status"], quote["budget_check"]), (1_321_600, "eligible", None))
        self.assertNotIn("commercial", quote)

    def test_freight_and_discounts_in_evaluation(self, _match):
        charges = [{"kind": "freight", "description": "Freight", "amount_inr": 500, "percent": None, "gst_pct": 18,
                    "includes_gst": False, "before_gst": None},
                   {"kind": "discount_percent", "description": "Trade discount", "amount_inr": None, "percent": 5, "gst_pct": None,
                    "includes_gst": None, "before_gst": True}]
        # Lines ₹11,200 net; 5% discount −₹560 net, −₹100.80 GST; freight ₹500 + ₹90 GST.
        # Net ₹11,140, GST ₹2,005.20, gross ₹13,145.20.
        quote = self.evaluate(extracted(112, False, total=13145.20, charges=charges, freight_included=False))
        self.assertEqual((quote["net_paise"], quote["gst_paise"], quote["gross_paise"]), (1_114_000, 200_520, 1_314_520))
        self.assertEqual(quote["status"], "eligible")
        self.assertEqual(quote["extracted"]["charges"], charges)                         # supplier values preserved
        ambiguous = copy.deepcopy(charges)
        ambiguous[0]["gst_pct"] = None
        quote = self.evaluate(extracted(112, False, charges=ambiguous))
        self.assertIn(("commercial_terms", "clarify"), {(f["code"], f["level"]) for f in quote["flags"]})
        self.assertIsNone(quote["gross_paise"])


class ChargeArithmeticTests(unittest.TestCase):
    LINES = [{"net_paise": 1_000_000, "gst_paise": 180_000, "gst_pct": 18}]

    def charge(self, **values):
        return {"kind": "freight", "description": None, "amount_inr": None, "percent": None, "gst_pct": None,
                "includes_gst": None, "before_gst": None, **values}

    def test_fixed_discounts_and_inclusive_freight(self):
        totals, issues = financial.apply_charges(self.LINES, [self.charge(kind="discount_amount", amount_inr=1000, before_gst=True)])
        self.assertEqual((totals["net_paise"], totals["gst_paise"], totals["gross_paise"], issues), (900_000, 162_000, 1_062_000, []))
        totals, _ = financial.apply_charges(self.LINES, [self.charge(kind="discount_amount", amount_inr=1000, before_gst=False)])
        self.assertEqual((totals["net_paise"], totals["gross_paise"]), (1_000_000, 1_080_000))   # after GST: gross only
        totals, _ = financial.apply_charges(self.LINES, [self.charge(amount_inr=590, gst_pct=18, includes_gst=True)])
        self.assertEqual((totals["net_paise"], totals["gst_paise"]), (1_050_000, 189_000))       # 590 / 1.18 = 500
        totals, _ = financial.apply_charges(self.LINES, [self.charge(amount_inr=200, gst_pct=0)])
        self.assertEqual(totals["gross_paise"], 1_200_000)                                       # exempt freight

    def test_zero_missing_and_conflicting_values(self):
        totals, issues = financial.apply_charges(self.LINES, [self.charge(amount_inr=0)])
        self.assertEqual((totals["gross_paise"], issues), (1_180_000, []))                       # explicit zero is valid
        _, issues = financial.apply_charges(self.LINES, [self.charge(amount_inr=None)])
        self.assertEqual(len(issues), 1)                                                         # missing is not zero
        _, issues = financial.apply_charges(self.LINES, [self.charge(amount_inr=100, gst_pct=18)], freight_included=True)
        self.assertIn("included", issues[0]["reason"])
        _, issues = financial.apply_charges(self.LINES, [], freight_included=False)
        self.assertIn("extra", issues[0]["reason"])
        _, issues = financial.apply_charges(self.LINES, [self.charge(kind="discount_percent", percent=10)])
        self.assertIn("before GST", issues[0]["reason"])
        _, issues = financial.apply_charges(self.LINES + [{"net_paise": 100_000, "gst_paise": 5_000, "gst_pct": 5}],
                                            [self.charge(kind="discount_amount", amount_inr=100, before_gst=True)])
        self.assertIn("allocation", issues[0]["reason"])
        _, issues = financial.apply_charges(self.LINES, [self.charge(kind="discount_amount", amount_inr=20000, before_gst=False)])
        self.assertIn("exceed", issues[-1]["reason"])

    def test_charge_values_must_be_printed(self):
        source = ("Quote: Q-9\nSupplier: Deccan Copper Works\nProduct: 4 sq mm FRLS copper wire\nQuantity: 100 metres\n"
                  "Unit price: INR 112 per metre excluding GST\nGST: 18%\nFreight: INR 500 plus 18% GST")
        quote = CommercialQuote.model_validate({
            "supplier": "Deccan Copper Works", "reference": "Q-9", "currency": "INR", "total_inr": None, "delivery_days": None,
            "payment_days": None, "documents": [], "evidence": [], "freight_included": None,
            "lines": [{"product": "4 sq mm FRLS copper wire", "quantity": 100, "unit": "m", "unit_price_inr": 112, "gst_pct": 18,
                       "price_includes_gst": False}],
            "charges": [{"kind": "freight", "description": "Freight", "amount_inr": 500, "percent": None, "gst_pct": 18,
                         "includes_gst": False, "before_gst": None},
                        {"kind": "discount_amount", "description": "Discount", "amount_inr": 300, "percent": None, "gst_pct": None,
                         "includes_gst": None, "before_gst": True}]})
        grounded, missing = grounded_quote(quote, source)
        self.assertEqual(grounded["charges"][0]["amount_inr"], 500)
        self.assertIsNone(grounded["charges"][1]["amount_inr"])                                 # invented discount removed
        self.assertIn("charges.1.amount_inr", missing)


class CeilingExtractionTests(unittest.TestCase):
    def test_document_ceilings_and_estimates(self):
        pages = [{"page": 1, "document_id": "d", "content": "Estimated Cost Rs. 45,98,034 /-. Budget ceiling INR 15,000 inclusive of GST and delivery."},
                 {"page": 34, "document_id": "d", "content": "The ceiling for the lot is INR 15,000. A lower quote is not automatically eligible."},
                 {"page": 9, "document_id": "d", "content": "Liquidated damages shall not exceed Rs. 5,000 in total."}]
        mentions = financial.ceiling_mentions(pages)
        self.assertEqual([(m["page"], m["amount_inr"], m["includes_gst"]) for m in mentions], [(1, 15000.0, True), (34, 15000.0, None)])
        self.assertEqual(financial.resolve_ceiling(None, mentions)["status"], "unresolved")
        self.assertEqual(financial.resolve_ceiling(CEILING, mentions)["status"], "confirmed")
        self.assertEqual(financial.resolve_ceiling({"amount_inr": 16000, "includes_gst": True}, mentions)["status"], "conflict")
        self.assertEqual(financial.resolve_ceiling({"amount_inr": 16000, "includes_gst": True, "resolution_note": "Corrigendum 2"},
                                                   mentions)["status"], "confirmed")
        self.assertEqual(financial.resolve_ceiling({"amount_inr": 15000, "includes_gst": False}, mentions)["status"], "conflict")
        self.assertEqual(financial.resolve_ceiling(None, financial.ceiling_mentions(pages[:0] + [
            {"page": 1, "document_id": "d", "content": "Estimated Cost Rs. 45,98,034 /-"}]))["status"], "none")

    def test_validation(self):
        self.assertEqual(validate_ceiling({"amount_inr": 15000, "includes_gst": True}), CEILING)
        self.assertIsNone(validate_ceiling(None))
        for bad in ({"amount_inr": 0, "includes_gst": True}, {"amount_inr": 100, "includes_gst": None}, {"amount_inr": True, "includes_gst": True}, 5):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_ceiling(bad)

    def test_tender_spec_carries_budget_state(self):
        db = MagicMock()
        db.tender_documents.find.return_value = []
        spec = procurement_tender({"tender_id": "T", "amount": 15000, "budget_ceiling": CEILING}, db)
        self.assertEqual((spec["budget"]["status"], spec["budget"]["ceiling"]), ("confirmed", CEILING))
        estimate_only = procurement_tender({"tender_id": "T", "amount": 15000}, db)
        self.assertEqual(estimate_only["budget"]["status"], "none")


def submission(bid, supplier, gross, net):
    return {"bid_id": bid, "supplier_id": supplier, "tender_id": "T", "submitted_at": "1", "evaluation_state": "completed",
            "current_stage": 4, "evaluation": {"status": "eligible", "state": "completed", "evaluation_id": "e",
                                               "quotation": {"gross_paise": gross, "net_paise": net, "delivery_days": 10, "payment_days": 30}}}


class EntryPointTests(unittest.TestCase):
    """The tender's current ceiling is enforced wherever a stored evaluation is ranked, priced, advanced or awarded."""

    def setUp(self):
        self.db = MagicMock()
        self.db.tender_documents.find.return_value = []
        self.tender = {"_id": "t", "tender_id": "T", "stage": "live", "budget_ceiling": CEILING, "intelligence_documents": []}
        self.db.tenders.find_one.return_value = self.tender
        self.over = submission("over", "SUP-01", 1_600_000, 1_355_932)
        self.ok = submission("ok", "SUP-03", 1_274_400, 1_080_000)
        patcher = patch("routes.submissions.get_db", return_value=self.db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = app.test_client()

    def test_ranking_excludes_over_budget_quotation(self):
        ranking = rank_submissions([self.over, self.ok], CONFIRMED)
        self.assertEqual(set(ranking), {"ok"})
        self.assertEqual(ranking["ok"]["components"]["price"], 65.0)   # the excluded quote is not the price reference
        self.assertEqual(set(rank_submissions([self.over, self.ok])), {"over", "ok"})

    def test_leaderboard_marks_over_budget_as_held(self):
        self.db.submissions.find.return_value = [self.over, self.ok]
        rows = {row["submission_id"]: row for row in self.client.get("/tenders/T/submissions").json}
        self.assertEqual((rows["over"]["category"], rows["over"]["policy_rank"]), ("held", None))
        self.assertEqual(rows["over"]["budget_block"]["evidence"]["excess_paise"], 100_000)
        self.assertEqual(rows["ok"]["policy_rank"], 1)

    def test_pricing_finalization_refused(self):
        self.db.submissions.find_one.return_value = self.over
        self.db.submissions.find.return_value = [self.over]
        response = self.client.post("/submissions/over/pricing", json={"reviewer": "R"})
        self.assertEqual(response.status_code, 409)
        self.assertIn("mandatory budget", response.json["error"])
        self.db.submissions.update_one.assert_not_called()

    def test_manual_stage_advance_to_final_review_refused(self):
        self.db.submissions.find_one.return_value = {**self.over, "_id": "s"}
        response = self.client.post("/submissions/over/update_stage", json={"stage": 5, "reviewer": "R"})
        self.assertEqual(response.status_code, 409)
        self.db.submissions.update_one.assert_not_called()

    def test_budget_endpoint_validates_and_refuses_awarded(self):
        with patch("routes.tenders.get_db", return_value=self.db):
            client = app.test_client()
            self.assertEqual(client.put("/tenders/T/budget-ceiling", json={"budget_ceiling": {"amount_inr": 0, "includes_gst": True},
                                                                         "actor": "A"}).status_code, 400)
            self.assertEqual(client.put("/tenders/T/budget-ceiling", json={"budget_ceiling": CEILING}).status_code, 400)
            response = client.put("/tenders/T/budget-ceiling", json={"budget_ceiling": CEILING, "actor": "A"})
            self.assertEqual(response.status_code, 200)
            self.tender["award"] = {"award_id": "AWD"}
            self.assertEqual(client.put("/tenders/T/budget-ceiling", json={"budget_ceiling": None, "actor": "A"}).status_code, 409)


class AwardBudgetTests(integration.FinalAwardTest):
    def test_award_refused_when_over_the_current_ceiling(self):
        self.tender["budget_ceiling"] = {"amount_inr": 13000.0, "includes_gst": True}   # ₹13,216 > ₹13,000
        response = self.review()
        self.assertEqual(response.status_code, 409)
        self.assertIn("mandatory budget", response.json["error"])
        self.runs.find_one_and_update.assert_not_called()

    def test_award_allowed_within_ceiling_and_still_needs_human_confirmation(self):
        self.tender["budget_ceiling"] = CEILING
        self.body["confirmed"] = False
        self.assertEqual(self.review().status_code, 400)                                 # human approval stays mandatory
        self.body["confirmed"] = True
        self.assertEqual(self.review().status_code, 200)


class LiveNegotiationTests(unittest.TestCase):
    def test_clarifications_before_any_figure(self):
        missing = financial.negotiation_position(STATE, 20000, "unknown", None, None, gst_pct=None)
        self.assertEqual(missing["status"], "clarify")
        self.assertIn("per m or the total", missing["say"])
        self.assertIn("includes GST", missing["say"])
        self.assertIsNone(missing["counteroffer_unit_inr"])
        quantity = financial.negotiation_position(STATE, 120, "unit", False, 80, gst_pct=18)
        self.assertTrue(quantity.get("quantity_mismatch"))
        uneven = financial.negotiation_position(STATE, 1000, "total", False, 3, gst_pct=18)
        self.assertEqual(uneven["status"], "clarify")

    def test_counteroffer_on_the_suppliers_tax_basis(self):
        exclusive = financial.negotiation_position(STATE, 140, "unit", False, 100, gst_pct=18)   # ₹16,520 gross
        self.assertEqual((exclusive["status"], exclusive["counteroffer_unit_inr"]), ("exceeds", 127.11))
        self.assertIn("₹127.11 per m excluding GST", exclusive["say"])
        within = financial.negotiation_position(STATE, 108, "unit", False, 100, gst_pct=18)
        self.assertEqual((within["status"], within["counteroffer_unit_inr"]), ("within", None))

    def test_proposal_validation(self):
        reasons = lambda value: financial.negotiation_position(STATE, 180, "unit", True, 100, gst_pct=18,
                                                               proposed_unit_inr=value)["proposal"]
        self.assertTrue(reasons(150)["valid"])
        self.assertFalse(reasons(160)["valid"])                         # above the ceiling rate
        self.assertFalse(reasons(13000)["valid"])                       # the ₹13,000 per metre failure
        self.assertFalse(reasons(190)["valid"])                         # not lower than the supplier

    def test_backend_offer_check_records_and_authorises_figures(self):
        run = {"voice": {"negotiation_state": STATE, "offer_checks": []}}
        record = offer_check(run, {"amount_inr": 18000, "amount_basis": "total", "includes_gst": True, "gst_pct": 18,
                                   "quantity": 100, "delivery_count": 1, "delivery_unit": "month"})
        self.assertEqual(record["result"]["status"], "exceeds")
        self.assertIn("₹150.00 per m including GST", record["result"]["say"])
        self.assertIn("14 calendar days", record["result"]["say"])
        allowed = authorised_figures(STATE, [record])
        self.assertTrue(financial.check_buyer_utterance("We can accept ₹150 per metre including GST.", allowed)["valid"])
        self.assertTrue(financial.check_buyer_utterance("So that is 18,000 rupees in total.", allowed)["valid"])
        self.assertEqual(financial.check_buyer_utterance("Could you do 13,000 rupees per metre?", allowed)["unauthorised"], [13000.0])
        self.assertTrue(financial.check_buyer_utterance("Delivery within 14 days please.", allowed)["valid"])
        bad = offer_check(run, {"amount_inr": True, "amount_basis": "unit", "includes_gst": "yes", "gst_pct": 18, "quantity": 100})
        self.assertEqual(bad["result"]["status"], "clarify")

    def test_state_and_assistant_configuration(self):
        spec = {"items": [{"sku": "CBL-4-FRLS", "quantity": 100}], "budget": CONFIRMED}
        state = negotiation_state(spec, PRODUCT_BY_ID)
        self.assertEqual((state["quantity"], state["unit"], state["ceiling"], state["max_delivery_days"]), (100, "m", CEILING, 14))
        unresolved = negotiation_state({**spec, "budget": {"status": "unresolved", "ceiling": None}}, PRODUCT_BY_ID)
        self.assertIsNone(unresolved["ceiling"])
        config = assistant_config({"name": "Deccan Copper Works", "id": "SUP-01"}, {"title": "Wire", **spec}, PRODUCT_BY_ID, "en")
        tool = config["model"]["tools"][0]
        self.assertEqual(tool["function"]["name"], CHECK_OFFER_TOOL)
        self.assertNotIn("server", tool)                                # no public URL: the browser relays the tool call
        self.assertIn("tool-calls", config["clientMessages"])
        with patch.dict("os.environ", {"VAPI_TOOL_SERVER_URL": "https://example.test/voice-api/vapi/tool", "VAPI_TOOL_SECRET": "s"}):
            self.assertEqual(assistant_config({"name": "D", "id": "SUP-01"}, {"title": "W", **spec}, PRODUCT_BY_ID, "en")
                             ["model"]["tools"][0]["server"]["url"], "https://example.test/voice-api/vapi/tool")

    def test_relay_endpoints(self):
        db = MagicMock()
        db.demo_runs.find_one.return_value = {"_id": "r", "voice": {"mode": "vapi-web-call", "negotiation_state": STATE, "offer_checks": []}}
        headers = {"Origin": "http://127.0.0.1:5173"}
        with patch("routes.voice.get_db", return_value=db):
            client = app.test_client()
            response = client.post("/voice-api/calls/r/check-offer", headers=headers, json={"tool_call_id": "t1", "arguments": {
                "amount_inr": 20000, "amount_basis": "total", "includes_gst": True, "gst_pct": 18, "quantity": 100,
                "delivery_count": None, "delivery_unit": None}})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["status"], "exceeds")
            self.assertIn(150.0, response.json["authorised"])
            self.assertEqual(client.post("/voice-api/calls/r/check-offer", json={}).status_code, 403)  # origin required
            check = client.post("/voice-api/calls/r/buyer-utterance", headers=headers, json={"text": "How about ₹13,000 per metre?"})
            self.assertFalse(check.json["valid"])
            self.assertIn("disregard", check.json["correction"])
            self.assertEqual(client.post("/voice-api/vapi/tool", json={}).status_code, 401)            # server tool needs its secret


if __name__ == "__main__":
    unittest.main()
