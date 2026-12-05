import copy
import unittest
from unittest.mock import MagicMock, patch

from demo_data import ASSETS, HISTORY, PRODUCTS, QUOTE_PDF, SCENARIOS, SUPPLIERS, TENDER_BY_ID
from demo_models import ModelFailure
from demo_matching import canonicalize, compatibility, make_plan, optimized_result, RELEASE_PROFILE
from demo_workflow import (
    SupplierQuote, compare_quotes, explicitly_alternative_specification, grounded_quote, normalize_line, resolve_product,
)
from demo_data import PRODUCT_BY_ID
from demo_messages import guarded_notice
from groq_ai import read_pdf_pages
from server import app


class WorkflowTest(unittest.TestCase):
    def test_synthetic_record_counts_and_references(self):
        self.assertEqual(tuple(map(len, (SUPPLIERS, PRODUCTS, TENDER_BY_ID, HISTORY, SCENARIOS))), (20, 100, 10, 100, 5))
        ids = {item["sku"] for item in PRODUCTS}
        suppliers = {item["id"] for item in SUPPLIERS}
        self.assertTrue(all(item["sku"] in ids and item["tender_id"] in TENDER_BY_ID and item["supplier_id"] in suppliers
                            for item in HISTORY))

    def test_pdf_contains_real_text(self):
        self.assertIn("DCW-2607", read_pdf_pages((ASSETS / "deccan.pdf").read_bytes())[0])

    def test_inclusive_and_exclusive_gst_and_convert_units(self):
        product = {"sku": "TEST", "unit": "m"}
        inclusive = normalize_line({"unit": "m", "quantity": 100, "unit_price_inr": 147.50,
                                    "gst_pct": 18, "price_includes_gst": True}, product)
        self.assertEqual((inclusive["net_paise"], inclusive["gst_paise"], inclusive["gross_paise"]),
                         (1_250_000, 225_000, 1_475_000))
        exclusive = normalize_line({"unit": "km", "quantity": 0.1, "unit_price_inr": 112000,
                                    "gst_pct": 18, "price_includes_gst": False}, product)
        self.assertEqual((exclusive["quantity"], exclusive["net_unit_paise"], exclusive["gross_paise"]),
                         (100, 11200, 1_321_600))

    def test_unsupported_model_claims_stay_missing(self):
        available = SupplierQuote.model_validate({
            "supplier": "Deccan Copper Works", "reference": "invented ID", "currency": "INR", "lines": [],
            "total_inr": 13216, "delivery_days": 100, "payment_days": 30,
            "documents": ["quotation"], "evidence": ["invented", "Payment: Net 30 days"],
        })
        grounded, missing = grounded_quote(available, QUOTE_PDF)
        self.assertIsNone(grounded["reference"])
        self.assertIsNone(grounded["delivery_days"])
        self.assertEqual(grounded["evidence"], ["Payment: Net 30 days"])
        self.assertEqual(set(missing), {"reference", "delivery_days"})

    def test_rerank_abstains_when_size_is_missing(self):
        models = MagicMock()
        models.embed.return_value = {"query": [1.0]}
        models.rerank.return_value = [
            {"item_id": "PPR-20", "score": 0.91}, {"item_id": "PPR-25", "score": 0.88},
        ]
        with patch("demo_workflow.os.getenv", side_effect=lambda key, default: default):
            result = resolve_product("PPR water pipe", models, {"PPR-20": [1.0], "PPR-25": [1.0]}, "test")
        self.assertIsNone(result["selected"])
        self.assertIn("variant", result["reason"])

    def test_material_expansion_keeps_incompatible_fr_wire_out(self):
        query = canonicalize("PVC is not the same as 6 square mm FRLS")
        self.assertIn("frls", query)
        text = canonicalize("6 square mm low-smoke copper building wire, not regular PVC")
        self.assertIsNone(compatibility(text, PRODUCT_BY_ID["CBL-6-FRLS"]))
        self.assertIsNotNone(compatibility(text, PRODUCT_BY_ID["CBL-4-PVC"]))
        expanded = "4 sq mm polyvinyl chloride insulated copper wire"
        vectors = {"CBL-4-PVC": [1.0, 0.0], "CBL-4-FRLS": [0.9, 0.1]}
        plan = make_plan(expanded, [1.0, 0.0], vectors, RELEASE_PROFILE)
        result = optimized_result(plan, [
            {"item_id": "CBL-4-PVC", "score": 0.998},
            {"item_id": "CBL-4-FRLS", "score": 0.993},
        ])
        self.assertEqual(result["selected"], "CBL-4-PVC")
        self.assertFalse(result["candidates"][1]["compatible"])

    def test_light_duty_cap_evidence_is_independent_of_bump_token(self):
        text = canonicalize("basball safety cap light duty")
        self.assertIsNone(compatibility(text, PRODUCT_BY_ID["PPE-BUMP"]))
        self.assertIsNotNone(compatibility(text, PRODUCT_BY_ID["PPE-IS2925"]))
        self.assertIsNotNone(compatibility(canonicalize("site protection cap"), PRODUCT_BY_ID["PPE-BUMP"]))

    def test_shared_unit_alternatives_require_clarification(self):
        self.assertTrue(explicitly_alternative_specification("GI conduit 20 or 32 mm"))
        self.assertTrue(explicitly_alternative_specification("पाइप 20 या 25 मिमी"))
        self.assertFalse(explicitly_alternative_specification("Conduit 32 mm, 20 pcs"))
        self.assertFalse(explicitly_alternative_specification("12 mm Fe500D steel, 800 kg"))

    def test_cheapest_noncompliant_offer_cannot_win(self):
        good = {"input_id": "Q1", "supplier": SUPPLIERS[0], "extracted": {"reference": "A", "delivery_days": 7,
                "payment_days": 30}, "lines": [], "flags": [], "gross_paise": 1_321_600,
                "net_paise": 1_120_000, "gst_paise": 201_600}
        bad = {**good, "input_id": "Q2", "supplier": SUPPLIERS[4], "gross_paise": 990_000,
               "flags": [{"level": "hold", "code": "supplier_eligibility"}], "extracted": {**good["extracted"], "reference": "B"}}
        decision = compare_quotes([good, bad], TENDER_BY_ID["DEMO-RFQ-01"])
        self.assertEqual(decision["recommendation"]["input_id"], "Q1")
        self.assertEqual(bad["status"], "held")
        self.assertNotIn("rank", bad)

    def test_notice_is_blocked_when_guard_is_unavailable(self):
        models = MagicMock()
        models.guard_model = "test-guard"
        models.guard.side_effect = ModelFailure("unavailable")
        quote = {"input_id": "Q1", "language": "hi", "supplier": SUPPLIERS[0],
                 "extracted": {"reference": "A"}, "flags": []}
        notice = guarded_notice(models, quote, "eligible")
        self.assertEqual(notice["status"], "blocked")
        self.assertFalse(notice["guard"]["allowed"])
        self.assertIn("समीक्षा", notice["text"])


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.collection = MagicMock()
        self.payload = {"reviewer": "Test reviewer", "confirmed": True, "action": "approve"}
        self.quote = {"input_id": "Q1", "language": "en", "supplier": SUPPLIERS[0],
                      "extracted": {"reference": "A"}, "flags": []}
        self.run = {"_id": "a" * 32, "state": "completed", "decision": {
            "status": "ready_for_approval", "quotes": [self.quote],
            "recommendation": {"input_id": "Q1", "total_paise": 100000, "supplier_id": "SUP-01"},
        }}
        self.collection.find_one.return_value = self.run
        self.url = f"/demo-api/runs/{self.run['_id']}/review"
        self.db_patch = patch("routes.demo.get_db", return_value=MagicMock(demo_runs=self.collection))
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)

    def test_requires_explicit_human_confirmation(self):
        response = self.client.post(self.url, json={**self.payload, "confirmed": False})
        self.assertEqual(response.status_code, 400)
        self.collection.find_one_and_update.assert_not_called()

    def test_hold_has_no_approval_or_receipt(self):
        self.run["decision"]["status"] = "held"
        response = self.client.post(self.url, json=self.payload)
        self.assertEqual(response.status_code, 409)
        self.collection.find_one_and_update.assert_not_called()

    def test_blocked_guard_cannot_commit_purchase(self):
        with patch("routes.demo.guarded_notice", return_value={"status": "blocked"}):
            response = self.client.post(self.url, json=self.payload)
        self.assertEqual(response.status_code, 409)
        self.collection.find_one_and_update.assert_not_called()
        self.assertEqual(self.collection.update_one.call_args.args[1]["$push"]["outbox"]["status"], "blocked")

    def test_purchase_and_review_commit_once_together(self):
        def commit(query, operation, **_):
            self.assertEqual(query["decision.status"], "ready_for_approval")
            self.assertEqual(query["review"], {"$exists": False})
            updated = copy.deepcopy(self.run)
            for field in ("review", "receipt"):
                updated[field] = operation["$set"][field]
            self.collection.find_one.return_value = updated
            return updated
        self.collection.find_one_and_update.side_effect = commit
        with patch("routes.demo.guarded_notice", return_value={"status": "dispatched"}):
            first = self.client.post(self.url, json=self.payload)
            second = self.client.post(self.url, json=self.payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json["receipt"], second.json["receipt"])
        self.collection.find_one_and_update.assert_called_once()


class SubmissionContractTest(unittest.TestCase):
    def test_frontend_route_creates_validated_submission(self):
        database = MagicMock()
        database.tenders.find_one.return_value = {"_id": "tender"}
        payload = {"bidder_name": "Example Supplier", "bidder_contact": "Contact",
                   "bidder_phone": "000", "bidder_email": "sample@example.invalid", "bid_amount": 100}
        with patch("routes.submissions.get_db", return_value=database):
            client = app.test_client()
            rejected = client.post("/tenders/example/submissions", json={**payload, "bid_amount": "free"})
            accepted = client.post("/tenders/example/submissions", json=payload)
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(accepted.status_code, 201)
        database.submissions.insert_one.assert_called_once()
        self.assertEqual(database.submissions.insert_one.call_args.args[0]["bid_id"], accepted.json["bid_id"])

    def test_stage_update_cannot_use_generic_route_to_award(self):
        database = MagicMock()
        database.submissions.find_one.return_value = {"_id": "submission", "current_stage": 5}
        with patch("routes.submissions.get_db", return_value=database):
            response = app.test_client().post("/submissions/example/update_stage", json={"stage": 6})
        self.assertEqual(response.status_code, 409)
        database.submissions.update_one.assert_not_called()


if __name__ == "__main__":
    unittest.main()
