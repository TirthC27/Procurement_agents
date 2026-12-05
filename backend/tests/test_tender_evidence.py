import unittest
from unittest.mock import Mock, patch

from tender_evidence import (
    answer_question, diversify_pages, evidence_refs, evidence_window, normalize_query, page_chunks, reference_keys,
    tender_evaluation, validate_answer,
)


class TenderEvidenceTests(unittest.TestCase):
    def test_cover_window_treats_location_as_metadata(self):
        text = "Tender cover notice. " + "Administrative header. " * 26 + "Time Allowed for Completion 2 Months."
        question = "What is the completion period stated on the cover notice?"
        self.assertIn("Time Allowed for Completion 2 Months", evidence_window(text, question, focus_cover=True))

    def test_question_normalization_keeps_original_codes_and_exact_annexure_labels(self):
        self.assertEqual(normalize_query("  EMD for NIT-107? "), "EMD for NIT-107? earnest money deposit notice inviting tender")
        self.assertEqual(reference_keys("annexure-III and schedule B"), {("annexure", "III"), ("schedule", "B")})
        rows = [{"document_id": "d", "page": page} for page in (2, 2, 4, 8)]
        self.assertEqual([row["page"] for row in diversify_pages(rows, 3)], [2, 4, 8])

    def test_unknown_prose_and_string_null_do_not_count_as_grounded_answers(self):
        page = {"_id": "P1", "page": 2, "document_id": "d", "section": "Annexure",
                "content": "Minimum average turnover is Rs. 22,99,017."}
        evidence = [{"id": "P1", "quote": "Minimum average turnover is Rs. 22,99,017."}]
        for answer in ("null", "It is not stated in the supplied document.", "Rs. 30,00,000"):
            self.assertIsNone(validate_answer({"answer": answer, "evidence": evidence}, "What is the turnover?", [page])["answer"])
        self.assertEqual(validate_answer({"answer": "Rs. 22 99 017", "evidence": evidence},
                         "What is the turnover?", [page])["answer"], "Rs. 22 99 017")

    def test_awarded_stage_cannot_be_set_from_edit_route(self):
        from server import app

        with patch("routes.tenders.get_db") as database, app.test_client() as client:
            response = client.put("/tenders/TND-synthetic", json={"stage": "awarded"})
        self.assertEqual(response.status_code, 409)
        database.return_value.tenders.update_one.assert_not_called()

    def test_sections_and_table_rows_remain_on_their_source_page(self):
        passage = "Introductory paragraph.\nANNEXURE - II\nTool | Quantity\nDrill machine | 1"
        chunks = list(page_chunks(passage, "Opening"))
        self.assertEqual(chunks[1][0], "ANNEXURE - II")
        self.assertIn("Drill machine | 1", chunks[1][1])

    def test_evidence_rejects_unknown_id_and_fabricated_text(self):
        passage = {"_id": "p1", "document_id": "d", "page": 7, "section": "Delivery",
                   "content": "Delivery period shall be 14 days."}
        self.assertEqual(evidence_refs([
            {"id": "p9", "quote": "Delivery period shall be 14 days"},
            {"id": "p1", "quote": "Delivery period shall be 30 days"},
        ], [passage]), [])
        models = Mock()
        models.groq_json.return_value = {"answer": "30 days", "evidence": [{"id": "p1", "quote": "Delivery in 30 days"}]}
        self.assertIsNone(answer_question(models, "When is delivery?", [passage])["answer"])

    def test_detects_late_delivery_and_explicit_eligibility_conflict(self):
        passages = [
            {"_id": "p1", "document_id": "d", "page": 1, "section": "Cover", "content": "Time Allowed for Completion 2 Months"},
            {"_id": "p37", "document_id": "d", "page": 37, "section": "Undertaking",
             "content": "Neither myself nor my firm has ever been blacklisted by any institution."},
            {"_id": "p19", "document_id": "d", "page": 19, "section": "Scope",
             "content": "There should not be any hanging or uncovered wire."},
        ]
        models = Mock()
        models.groq_json.return_value = {"findings": []}
        result = tender_evaluation(models, passages,
            "Our company was blacklisted by a government institution. We will leave installed wires hanging and uncovered.", 90)
        self.assertTrue(result["needs_review"])
        self.assertEqual({row["evidence"][0]["page"] for row in result["findings"] if row["status"] == "violation"}, {1, 19, 37})
        negated = tender_evaluation(models, passages,
            "Our company was not blacklisted. We will not leave wires hanging or uncovered.", 61)
        self.assertEqual([row["status"] for row in negated["findings"]], ["unknown"])

    def test_reasoner_duration_findings_defer_to_the_deterministic_delivery_check(self):
        passage = {"_id": "p1", "document_id": "d", "page": 1, "section": "Cover",
                   "content": "Delivery period shall be 14 days. Payment term: net 30 days."}
        models = Mock()
        models.groq_json.return_value = {"findings": [{
            "topic": "Delivery Period", "finding": "Bid offers 7 days against 14 days.", "status": "conflict",
            "criterion": "Delivery period shall be 14 days", "bid_quote": "Delivery in 7 days.",
            "evidence": [{"id": "P1", "quote": "Delivery period shall be 14 days"}]}]}
        result = tender_evaluation(models, [passage], "Delivery in 7 days. Payment due in 30 days.", 7)
        self.assertEqual([row["status"] for row in result["findings"]], ["verified"])
        self.assertFalse(result["needs_review"])
