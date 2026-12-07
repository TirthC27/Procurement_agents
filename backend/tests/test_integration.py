"""Integration guarantees: identity consistency, award persistence, pricing and stage gates, spending guard."""
import copy
import unittest
from unittest.mock import MagicMock, patch

from demo_data import SUPPLIER_BY_ID, TENDER_BY_ID
from demo_workflow import compare_quotes, evaluate_quote
from procurement import apply_identity, evaluation_sections, procurement_tender, validate_items
from server import app

RUN_ID = "b" * 32


def quote_for(supplier_id="SUP-01", status_flags=()):
    return {"input_id": "Q1", "language": "en", "supplier": SUPPLIER_BY_ID.get(supplier_id), "flags": list(status_flags),
            "extracted": {"reference": "DCW-2607", "supplier": "Deccan Copper Works", "delivery_days": 7, "payment_days": 30},
            "lines": [{"sku": "CBL-4-FRLS", "quantity": 100.0, "unit": "m", "net_unit_paise": 11200, "net_paise": 1120000,
                       "gst_paise": 201600, "gross_paise": 1321600}],
            "checks": [{"rule": rule, "passed": True, "observed": None, "required": None} for rule in (
                "GST verification", "Company registration", "Supplier delivery history", "Delivery deadline",
                "Payment terms", "Quote document")],
            "gross_paise": 1321600, "net_paise": 1120000, "gst_paise": 201600, "status": "eligible"}


class IdentityAndSpecTest(unittest.TestCase):
    def test_quote_from_another_supplier_is_held(self):
        quote = quote_for("SUP-01")
        apply_identity(quote, {"bid_id": "bid-1", "supplier_id": "SUP-02", "bidder_name": "Sahyadri Electrical Traders"})
        self.assertEqual(quote["flags"][-1]["code"], "supplier_identity")
        self.assertEqual(quote["flags"][-1]["level"], "hold")

    def test_unregistered_bidder_is_held_and_matching_bidder_passes(self):
        quote = quote_for("SUP-01")
        apply_identity(quote, {"bid_id": "bid-1", "supplier_id": None, "bidder_name": "Deccan Electrical Supply"})
        self.assertIn("not in the supplier register", quote["flags"][-1]["message"])
        clean = quote_for("SUP-01")
        apply_identity(clean, {"bid_id": "bid-2", "supplier_id": "SUP-01"})
        self.assertEqual(clean["flags"], [])

    def test_tender_without_items_needs_clarification_and_never_uses_a_demo_rfq(self):
        spec = procurement_tender({"tender_id": "TND-X", "title": "Pumps"})
        self.assertEqual((spec["id"], spec["items"]), ("TND-X", []))
        extracted = {"supplier": "Deccan Copper Works", "reference": "A", "currency": "INR", "lines": [], "total_inr": 10,
                     "delivery_days": 7, "payment_days": 30, "documents": ["quotation"], "evidence": []}
        quote = evaluate_quote(extracted, spec, MagicMock(), lambda: {}, "Q1")
        self.assertIn("tender_items_missing", {flag["code"] for flag in quote["flags"]})
        quote.update(input_id="Q1")
        self.assertEqual(compare_quotes([quote], spec)["status"], "needs_clarification")

    def test_incomplete_assessment_has_no_overall_score(self):
        sections, score = evaluation_sections(quote_for(), TENDER_BY_ID["DEMO-RFQ-01"])
        self.assertIsNotNone(score)
        self.assertEqual(sections["technical"]["score"], 100)
        sections, score = evaluation_sections(quote_for(), {"items": [], "items_reason": "No items"})
        self.assertIsNone(sections["technical"]["score"])
        self.assertIsNone(score)

    def test_item_validation(self):
        self.assertEqual(validate_items([{"sku": "CBL-4-FRLS", "quantity": 100}]), [{"sku": "CBL-4-FRLS", "quantity": 100}])
        for bad in ([{"sku": "NOPE", "quantity": 1}], [{"sku": "CBL-4-FRLS", "quantity": 0}],
                    [{"sku": "CBL-4-FRLS", "quantity": 1}, {"sku": "CBL-4-FRLS", "quantity": 2}]):
            with self.assertRaises(ValueError):
                validate_items(bad)


class FinalAwardTest(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.runs = self.db.demo_runs
        self.run = {"_id": RUN_ID, "state": "completed", "linked_tender": "TND-1", "submission": "bid-1",
                    "tender_snapshot": [], "submission_attachments": [{"file_name": "q.pdf"}],
                    "decision": {"status": "ready_for_approval", "quotes": [quote_for()], "recommendation": {
                        "input_id": "Q1", "supplier_id": "SUP-01", "supplier": "Deccan Copper Works", "total_paise": 1321600,
                        "quotation_net_paise": 1120000, "gst_paise": 201600, "quote_reference": "DCW-2607"}}}
        self.tender = {"_id": "t", "tender_id": "TND-1", "title": "Wire", "stage": "live", "attachments": [], "intelligence_documents": []}
        self.bid = {"_id": "s", "bid_id": "bid-1", "tender_id": "TND-1", "supplier_id": "SUP-01", "bidder_name": "Deccan Copper Works",
                    "attachments": [{"file_name": "q.pdf"}], "evaluation_run_id": RUN_ID, "current_stage": 4,
                    "evaluation_state": "completed", "evaluation": {"status": "eligible"}}
        self.runs.find_one.return_value = self.run
        self.runs.find.return_value = [{"_id": "voice-1"}]
        self.db.tenders.find_one.return_value = self.tender
        self.db.tender_documents.find.return_value = []
        self.db.submissions.find_one.return_value = self.bid
        self.db.submissions.find.return_value = [self.bid]

        def commit(query, operation, **_):
            updated = copy.deepcopy(self.run)
            updated.update({key: value for key, value in operation["$set"].items() if "." not in key})
            return updated
        self.runs.find_one_and_update.side_effect = commit
        patcher = patch("routes.demo.get_db", return_value=self.db)
        patcher.start()
        self.addCleanup(patcher.stop)
        guard = patch("routes.demo.guarded_notice", return_value={"status": "dispatched"})
        guard.start()
        self.addCleanup(guard.stop)
        self.body = {"action": "approve", "confirmed": True, "reviewer": "Test reviewer"}

    def review(self):
        return app.test_client().post(f"/demo-api/runs/{RUN_ID}/review", json=self.body)

    def test_award_persists_on_run_tender_and_winning_submission(self):
        response = self.review()
        self.assertEqual(response.status_code, 200)
        award = response.json["award"]
        self.assertEqual((award["tender_id"], award["submission_id"], award["supplier_id"], award["amount_paise"]),
                         ("TND-1", "bid-1", "SUP-01", 1321600))
        self.assertEqual(award["supplier_name"], "Deccan Copper Works")
        self.assertEqual(award["negotiation_ids"], ["voice-1"])
        self.assertEqual(award["evaluation_id"], RUN_ID)
        tender_update = self.db.tenders.update_one.call_args
        self.assertEqual(tender_update.args[0], {"tender_id": "TND-1", "award": {"$exists": False}})
        self.assertEqual(tender_update.args[1]["$set"]["stage"], "awarded")
        submission_update = self.db.submissions.update_one.call_args.args[1]
        self.assertEqual(submission_update["$set"]["current_stage"], 6)
        self.assertEqual(submission_update["$push"]["stage_history"]["by"], "Test reviewer")

    def test_duplicate_award_is_refused(self):
        self.tender["award"] = {"award_id": "AWD-OLD"}
        response = self.review()
        self.assertEqual(response.status_code, 409)
        self.runs.find_one_and_update.assert_not_called()
        self.db.tenders.update_one.assert_not_called()

    def test_award_to_a_different_supplier_than_the_bidder_is_refused(self):
        self.bid["supplier_id"] = "SUP-02"
        self.assertEqual(self.review().status_code, 409)
        self.runs.find_one_and_update.assert_not_called()

    def test_stale_evaluation_cannot_be_awarded(self):
        self.bid["evaluation_run_id"] = "c" * 32
        self.assertEqual(self.review().status_code, 409)
        self.runs.find_one_and_update.assert_not_called()


class SubmissionGateTest(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        patcher = patch("routes.submissions.get_db", return_value=self.db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = app.test_client()

    def test_pricing_requires_an_eligible_completed_evaluation(self):
        self.db.submissions.find_one.return_value = {"_id": "s", "evaluation_state": "completed",
                                                     "evaluation": {"state": "completed", "status": "held", "evaluation_id": "e",
                                                                    "quotation": {"gross_paise": 100}}}
        response = self.client.post("/submissions/bid-1/pricing", json={"reviewer": "R"})
        self.assertEqual(response.status_code, 409)
        self.db.submissions.update_one.assert_not_called()

    def test_pricing_persists_without_awarding(self):
        bid = {"_id": "s", "bid_id": "bid-1", "tender_id": "T", "supplier_id": "SUP-01", "evaluation_state": "completed",
               "evaluation": {"state": "completed", "status": "eligible", "evaluation_id": "e",
                              "quotation": {"gross_paise": 1321600, "quotation_id": "e:Q1"}}}
        self.db.submissions.find_one.return_value = bid
        self.db.submissions.find.return_value = [bid]
        self.db.submissions.update_one.return_value.modified_count = 1
        response = self.client.post("/submissions/bid-1/pricing", json={"reviewer": "R"})
        self.assertEqual(response.status_code, 200)
        pricing = response.json["pricing"]
        self.assertEqual((pricing["total_paise"], pricing["commits_funds"]), (1321600, False))
        update = self.db.submissions.update_one.call_args.args[1]["$set"]
        self.assertEqual(set(update), {"pricing"})
        self.db.tenders.update_one.assert_not_called()

    def test_stage_advance_requires_completed_evaluation_and_records_reviewer(self):
        self.db.submissions.find_one.return_value = {"_id": "s", "current_stage": 0, "evaluation_state": "running"}
        self.assertEqual(self.client.post("/submissions/bid-1/update_stage", json={"reviewer": "R"}).status_code, 409)
        self.db.submissions.find_one.return_value = {"_id": "s", "current_stage": 0, "evaluation_state": "completed"}
        self.db.submissions.update_one.return_value.matched_count = 1
        self.assertEqual(self.client.post("/submissions/bid-1/update_stage", json={"reviewer": "R"}).status_code, 200)
        operation = self.db.submissions.update_one.call_args.args[1]
        self.assertEqual((operation["$set"]["current_stage"], operation["$push"]["stage_history"]["by"]), (3, "R"))

    def test_oversized_upload_returns_a_json_limit_message(self):
        self.db.submissions.find_one.return_value = {"_id": "s", "tender_id": "T"}
        from io import BytesIO
        response = self.client.post("/submissions/bid-1/attachments",
                                    data={"file": (BytesIO(b"%PDF-" + b"0" * (9 * 1024 * 1024)), "quote.pdf")},
                                    content_type="multipart/form-data")
        self.assertEqual(response.status_code, 413)
        self.assertIn("up to 8 MiB", response.json["error"])

    def test_attachment_type_and_content_are_validated(self):
        self.db.submissions.find_one.return_value = {"_id": "s", "tender_id": "T"}
        from io import BytesIO
        response = self.client.post("/submissions/bid-1/attachments", data={"file": (BytesIO(b"MZ binary"), "quote.exe")},
                                    content_type="multipart/form-data")
        self.assertEqual(response.status_code, 400)
        response = self.client.post("/submissions/bid-1/attachments", data={"file": (BytesIO(b"not a pdf"), "quote.pdf")},
                                    content_type="multipart/form-data")
        self.assertEqual(response.status_code, 400)


class SpendGuardTest(unittest.TestCase):
    def test_pause_and_access_token_block_inference(self):
        db = MagicMock()
        db.app_settings.find_one.return_value = {"_id": "inference", "paused": True}
        with patch("spend_guard.get_db", return_value=db):
            response = app.test_client().post("/demo-api/runs", json={"scenario": "pdf"})
            self.assertEqual(response.status_code, 503)
            with patch.dict("os.environ", {"INFERENCE_ACCESS_TOKEN": "secret"}):
                self.assertEqual(app.test_client().post("/demo-api/runs", json={"scenario": "pdf"}).status_code, 403)
        db.inference_usage.insert_one.assert_not_called()


if __name__ == "__main__":
    unittest.main()
