"""Regression tests for the confirmed end-to-end bugs (BUG-01..BUG-05, BUG-11..BUG-14).

Provider failures are injected with mocks, so no live inference credits are used here.
"""
import copy
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
from groq import RateLimitError

from demo_data import SUPPLIER_BY_ID
from demo_models import DemoModels, ModelFailure, ProviderFailure, classify_groq
from demo_workflow import (
    SupplierQuote, compare_quotes, evaluate_quote, grounded_quote, merge_extractions, quote_status, quotation_windows,
    split_supplier,
)
from negotiation import revised_extraction, revision_terms, savings
from procurement import active_versions, rank_submissions
from tender_evidence import TenderReview, apply_tender_evaluation, tender_evaluation
from voice_intelligence import SpokenQuote, ground_voice_quote, voice_price_summary

DATASET = Path(__file__).resolve().parents[2] / "test_data" / "quotations" / "pdf"

SCAN_OCR = ("# BIDTRUST / PROCUREMENT LAB\n\nQ-KONKAN-001\n\n## PRICE SCHEDULE / 03\n\n### Quotation reference\n\nQ-KONKAN-001\n\n"
            "### Commercial basis\n\nAll rates in INR. Freight and packing included; no additional charges.\n\n<table>\n  <thead>\n"
            "    <tr>\n      <th>Description</th>\n      <th>Amount</th>\n    </tr>\n  </thead>\n  <tbody>\n    <tr>\n"
            "      <td>Product</td>\n      <td>4 sq mm FRLS insulated copper wire</td>\n    </tr>\n    <tr>\n"
            "      <td>Quantity</td>\n      <td>100 m</td>\n    </tr>\n    <tr>\n      <td>Rate</td>\n      <td>INR 125/m</td>\n"
            "    </tr>\n    <tr>\n      <td>Base amount</td>\n      <td>INR 12,500</td>\n    </tr>\n    <tr>\n"
            "      <td>GST (18%)</td>\n      <td>INR 2,250</td>\n    </tr>\n    <tr>\n      <td>Gross payable</td>\n"
            "      <td>INR 14,750</td>\n    </tr>\n  </tbody>\n</table>\n\nSupplier quotation | Demo use only\n\n03 / 10")


def rate_limit(message, retry_after=None, code="rate_limit_exceeded"):
    headers = {"retry-after": str(retry_after)} if retry_after is not None else {}
    response = httpx.Response(429, headers=headers, request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat"))
    return RateLimitError(message, response=response, body={"error": {"message": message, "code": code}})


def groq_reply(content='{"findings": []}'):
    reply = MagicMock()
    reply.model_dump.return_value = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
    reply.usage = None
    reply.id = "req-groq"
    return reply


def sie_reply(content):
    return ({"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}, {"request_id": "req-sie", "usage": None})


class MemoryCache:
    def __init__(self):
        self.rows = {}

    def get(self, key):
        return self.rows.get(key)

    def put(self, key, stage, provider, model, value, meta):
        self.rows.setdefault(key, {"value": value, "provider": provider, "model": model,
                                   "request_id": (meta or {}).get("request_id"), "created_at": "earlier"})


def models_with(trace, cache=None, env=None):
    environment = {"GROQ_API_KEY": "test", "SIE_API_KEY": "test", "PROVIDER_BACKOFF_BASE_S": "0.01", **(env or {})}
    with patch.dict("os.environ", environment):
        models = DemoModels(trace.append, cache=cache)
    models.groq_client = MagicMock()
    return models


class ProviderFailureTests(unittest.TestCase):
    def test_classifies_rate_limit_and_daily_quota_without_storing_the_message(self):
        minute = classify_groq(rate_limit("Rate limit reached for model `m` in organization `org_secret` on tokens per "
                                          "minute (TPM): Limit 6000. Please try again in 2.5s.", 3))
        self.assertEqual((minute.kind, minute.retry_after, minute.limit_scope), ("rate_limited", 3.0, "TPM"))
        self.assertNotIn("org_secret", str(minute))
        daily = classify_groq(rate_limit("Rate limit reached on tokens per day (TPD): Limit 500000. "
                                         "Please try again in 7m12.5s."))
        self.assertEqual((daily.kind, daily.limit_scope), ("quota_exhausted", "TPD"))
        self.assertAlmostEqual(daily.retry_after, 432.5)

    @patch("demo_models.sleep")
    def test_bounded_retries_honour_retry_after(self, sleep):
        trace = []
        models = models_with(trace)
        models.groq_client.chat.completions.create.side_effect = [
            rate_limit("on tokens per minute (TPM)", 2), rate_limit("on tokens per minute (TPM)", 1), groq_reply()]
        self.assertEqual(models.groq_json("Compare", "x", {}, schema=TenderReview), {"findings": []})
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2.0, 1.0])
        self.assertEqual([entry["status"] for entry in trace], ["running", "retrying", "retrying", "completed"])
        self.assertEqual(models.last_reasoning["provider"], "Groq")

    @patch("demo_models.sleep")
    def test_exhausted_quota_falls_back_to_sie_reasoning_model(self, sleep):
        trace = []
        models = models_with(trace)
        models.groq_client.chat.completions.create.side_effect = rate_limit("on tokens per day (TPD)", 900)
        with patch.object(DemoModels, "post_sie", return_value=sie_reply('{"findings": []}')) as post:
            output = models.groq_json("Compare", "x", {"bid": "b"}, schema=TenderReview)
        self.assertEqual(output, {"findings": []})
        sleep.assert_not_called()  # a 15-minute wait is not retried; the fallback runs immediately
        self.assertEqual(post.call_args.args[1]["model"], models.reasoning_model)
        self.assertEqual(post.call_args.args[1]["response_format"]["type"], "json_schema")
        self.assertEqual(models.last_reasoning["provider"], "Superlinked SIE")
        self.assertEqual(models.last_reasoning["fallback_from"]["kind"], "quota_exhausted")

    @patch("demo_models.sleep")
    def test_provider_failure_is_not_a_supplier_clarification_and_never_eligible(self, _sleep):
        trace = []
        models = models_with(trace)
        models.groq_client.chat.completions.create.side_effect = rate_limit("on tokens per day (TPD)", 900)
        with patch.object(DemoModels, "post_sie", side_effect=ProviderFailure("Superlinked SIE", "unavailable", "SIE 503")):
            passages = [{"_id": "p", "document_id": "d", "page": 31, "section": "C",
                         "content": "C-01: Delivery period shall be 14 days."}]
            evidence = tender_evaluation(models, passages, "Delivery 10 calendar days from PO.", 10)
        self.assertEqual(evidence["provider_failure"]["kind"], "quota_exhausted")
        self.assertIn("fallback", evidence["provider_failure"])
        self.assertEqual([row["status"] for row in evidence["findings"]], ["verified"])
        quote = {"flags": [], "input_id": "Q1", "supplier": SUPPLIER_BY_ID["SUP-01"], "extracted": {"reference": "R"}}
        apply_tender_evaluation(quote, evidence)
        self.assertEqual([(flag["code"], flag["level"]) for flag in quote["flags"]], [("tender_review_unavailable", "provider")])
        self.assertEqual(quote_status(quote), "awaiting_provider")
        decision = compare_quotes([{**quote, "gross_paise": 1, "lines": []}], {"id": "T", "items": []})
        self.assertEqual((decision["status"], decision["recommendation"]), ("awaiting_provider", None))

    def test_deterministic_hold_still_wins_over_a_provider_failure(self):
        quote = {"flags": [{"code": "delivery_deadline", "level": "hold", "message": "late", "evidence": {}}]}
        apply_tender_evaluation(quote, {"findings": [], "needs_review": True,
                                        "provider_failure": {"kind": "rate_limited", "message": "429", "temporary": True}})
        self.assertEqual(quote_status(quote), "held")

    def test_completed_stages_are_reused_on_resume(self):
        cache = MemoryCache()
        payload = '{"supplier": "Deccan Copper Works", "reference": "Q", "currency": "INR", "lines": [], "total_inr": null, ' \
                  '"delivery_days": null, "payment_days": null, "documents": [], "evidence": []}'
        first, second = [], []
        with patch.object(DemoModels, "post_sie", return_value=sie_reply(payload)) as post:
            models_with(first, cache).extract_quote("quote text", SupplierQuote, "Q1 · structured extraction")
            models_with(second, cache).extract_quote("quote text", SupplierQuote, "Q1 · structured extraction")
        self.assertEqual(post.call_count, 1)
        self.assertEqual(second[0]["status"], "cached")
        self.assertEqual(second[0]["cached_request_id"], "req-sie")

    @patch("demo_models.sleep")
    def test_sie_gateway_errors_are_retried_with_backoff(self, sleep):
        trace = []
        models = models_with(trace)
        bad = MagicMock(status_code=502, ok=False, headers={})
        good = MagicMock(status_code=200, ok=True, headers={"X-Request-Id": "r"})
        good.json.return_value = {"scores": []}
        models._transport.session = MagicMock()
        models._transport.session.post.side_effect = [bad, good]
        self.assertEqual(models.post_sie("score/x", {})[0], {"scores": []})
        self.assertEqual(sleep.call_count, 1)
        bad_again = MagicMock(status_code=502, ok=False, headers={"X-SIE-Error-Code": ""})
        models._transport.session.post.side_effect = [bad_again, bad_again, bad_again]
        with self.assertRaises(ProviderFailure) as raised:
            models.post_sie("score/x", {})
        self.assertEqual(raised.exception.kind, "unavailable")


class ExplanationTests(unittest.TestCase):
    def test_explanations_with_invented_figures_are_discarded(self):
        from routes.demo import explain

        decision = {"status": "ready_for_approval", "quotes": [],
                    "recommendation": {"total_paise": 1321600, "supplier": "Deccan Copper Works", "delivery_days": 10}}
        models = MagicMock(last_reasoning={"provider": "Superlinked SIE", "model": "m"})
        models.groq_json.return_value = {"explanation": "Deccan's total of INR 13,216.00 with 10-day delivery is ready."}
        self.assertEqual(explain(models, decision)["provider"], "Superlinked SIE")
        models.groq_json.return_value = {"explanation": "Net cost 11,200,000 paise."}
        self.assertIsNone(explain(models, decision))


class LongQuotationTests(unittest.TestCase):
    def test_sixty_page_quotation_is_split_into_page_marked_windows(self):
        pages = [{"page": number, "text": f"Clause {number}. Delivery and payment terms apply. " + "x" * 900}
                 for number in range(1, 61)]
        pages[29]["text"] = "Intentionally blank."
        windows, skipped = quotation_windows(pages, 9000)
        self.assertEqual(skipped, [30])
        self.assertGreater(len(windows), 5)
        self.assertTrue(all(sum(len(part) + 2 for _, part in window) <= 9000 + 2 for window in windows))
        self.assertEqual(sorted(page for window in windows for page, _ in window), [n for n in range(1, 61) if n != 30])
        self.assertTrue(windows[0][0][1].startswith("--- Page 1 ---"))

    def test_window_merge_keeps_agreeing_values_and_flags_conflicts(self):
        line = {"product": "4 sq mm FRLS copper wire", "quantity": 100.0, "unit": "m", "unit_price_inr": 112.0,
                "gst_pct": 18.0, "price_includes_gst": False}
        base = {"supplier": "Deccan Copper Works", "reference": "Q-1", "currency": "INR", "total_inr": 13216.0,
                "delivery_days": 10, "payment_days": 30, "documents": ["quotation"], "evidence": [], "lines": [line]}
        later = {**copy.deepcopy(base), "delivery_days": 25, "lines": [{**line, "unit_price_inr": 112}]}
        merged, missing, conflicts = merge_extractions([(base, [], {"page_refs": {"delivery_days": [1]}}),
                                                       (later, [], {"page_refs": {"delivery_days": [40]}})])
        self.assertEqual(merged["lines"][0]["unit_price_inr"], 112.0)
        self.assertIsNone(merged["delivery_days"])
        self.assertEqual(conflicts[0]["field"], "delivery_days")
        self.assertEqual([row["pages"] for row in conflicts[0]["values"]], [[1], [40]])

    def test_page_limit_is_configurable_and_reported(self):
        import pypdfium2 as pdfium
        from routes.demo import check_pdf_pages

        document = pdfium.PdfDocument.new()
        for _ in range(61):
            document.new_page(200, 200)
        output = BytesIO()
        document.save(output)
        with self.assertRaises(ValueError) as raised:
            check_pdf_pages(output.getvalue())
        self.assertIn("at most 60 pages; this file has 61", str(raised.exception))
        with patch.dict("os.environ", {"QUOTE_MAX_PAGES": "61"}):
            self.assertEqual(check_pdf_pages(output.getvalue()), 61)

    @unittest.skipUnless((DATASET / "02_Deccan_Quotation.pdf").exists(), "synthetic dataset not present")
    def test_original_ten_page_quotation_is_read_in_full(self):
        from demo_workflow import extract_quotation

        record = {"format": "pdf", "content": (DATASET / "02_Deccan_Quotation.pdf").read_bytes()}
        models = MagicMock()
        models.extract_quote.return_value = SupplierQuote.model_validate({
            "supplier": "Deccan Copper Works", "reference": "Q-DECCAN-001", "currency": "INR",
            "lines": [{"product": "4 sq mm FRLS insulated copper wire", "quantity": 100, "unit": "m", "unit_price_inr": 112,
                       "gst_pct": 18, "price_includes_gst": False}],
            "total_inr": 13216, "delivery_days": 10, "payment_days": 30, "documents": ["quotation"], "evidence": []})
        result = extract_quotation(record, models, "Q1", SupplierQuote)
        self.assertEqual(result["document"]["pages"], 10)
        self.assertEqual(models.extract_quote.call_count, 1)
        sent = models.extract_quote.call_args.args[0]
        self.assertIn("--- Page 10 ---", sent)
        self.assertEqual(result["ungrounded"], [])
        self.assertEqual(result["extracted"]["total_inr"], 13216)
        self.assertIn(1, result["document"]["page_refs"]["total_inr"])
        from bson import BSON
        BSON.encode({"document": result["document"]})  # MongoDB requires string keys throughout


class OcrGroundingTests(unittest.TestCase):
    def scan_quote(self, **changes):
        values = {"supplier": None, "reference": "Q-KONKAN-001", "currency": "INR",
                  "lines": [{"product": "4 sq mm FRLS insulated copper wire", "quantity": 100, "unit": "m",
                             "unit_price_inr": 125, "gst_pct": 18, "price_includes_gst": False}],
                  "total_inr": 14750, "delivery_days": None, "payment_days": None, "documents": ["quotation"], "evidence": []}
        values.update(changes)
        return SupplierQuote.model_validate(values)

    def test_scanned_table_values_are_grounded_against_their_own_rows(self):
        grounded, missing = grounded_quote(self.scan_quote(), SCAN_OCR)
        line = grounded["lines"][0]
        self.assertEqual((line["quantity"], line["unit_price_inr"], grounded["total_inr"]), (100, 125, 14750))
        self.assertIs(line["price_includes_gst"], False)  # base 12,500 + GST 2,250 = 14,750 printed in the scan
        self.assertEqual(missing, [])
        self.assertIsNone(grounded["delivery_days"])  # genuinely absent from the scan, still requested

    def test_numbers_not_next_to_their_label_are_still_rejected(self):
        grounded, missing = grounded_quote(self.scan_quote(total_inr=2250, lines=[{
            "product": "4 sq mm FRLS insulated copper wire", "quantity": 12500, "unit": "m", "unit_price_inr": 18,
            "gst_pct": 18, "price_includes_gst": True}]), SCAN_OCR)
        self.assertIsNone(grounded["total_inr"])
        self.assertIsNone(grounded["lines"][0]["quantity"])
        self.assertIsNone(grounded["lines"][0]["unit_price_inr"])
        self.assertIsNone(grounded["lines"][0]["price_includes_gst"])
        self.assertIn("total_inr", missing)

    def test_equivalent_number_formats_ground(self):
        source = "Grand total: ₹ 1,47,500.00\nRate Rs.1475/- per metre\nQty: 100 mtr"
        quote = self.scan_quote(total_inr=147500, lines=[{"product": None, "quantity": 100, "unit": "m",
                                                          "unit_price_inr": 1475, "gst_pct": None, "price_includes_gst": None}])
        grounded, missing = grounded_quote(quote, source)
        self.assertEqual((grounded["total_inr"], grounded["lines"][0]["unit_price_inr"], grounded["lines"][0]["quantity"]),
                         (147500, 1475, 100))


class LeaderboardTests(unittest.TestCase):
    def sub(self, bid, supplier, status, at, state="completed", gross=1321600, **extra):
        return {"bid_id": bid, "supplier_id": supplier, "submitted_at": at, "evaluation_state": state,
                "evaluation": {"status": status, "quotation": {"gross_paise": gross, "delivery_days": 10, "payment_days": 30}},
                **extra}

    def test_only_the_latest_valid_version_of_each_supplier_competes(self):
        rows = [
            self.sub("d1", "SUP-01", "held", "2026-12-06T01:00:00"),
            self.sub("d2", "SUP-01", "eligible", "2026-12-06T02:00:00"),
            self.sub("d3", "SUP-01", None, "2026-12-06T03:00:00", state="failed"),
            self.sub("n1", "SUP-04", "held", "2026-12-06T01:00:00", gross=1003000),
            self.sub("k1", "SUP-03", "eligible", "2026-12-06T01:00:00", gross=1475000),
            self.sub("k2", "SUP-03", "eligible", "2026-12-06T04:00:00", gross=1274400, revision_of="k1"),
        ]
        versions = active_versions(rows)
        self.assertEqual({bid for bid, info in versions.items() if info["active"]}, {"d2", "n1", "k2"})
        self.assertEqual(versions["d3"]["category"], "failed")
        self.assertEqual(versions["d1"]["category"], "superseded")
        self.assertEqual(versions["k1"]["superseded_by"], "k2")
        self.assertEqual(versions["n1"]["category"], "held")
        ranking = rank_submissions(rows)
        self.assertEqual(set(ranking), {"d2", "k2"})  # the cheapest held quote (Narmada) is never ranked
        self.assertNotIn("k1", ranking)

    def test_held_supplier_is_not_ranked_even_with_the_lowest_price(self):
        rows = [self.sub("n", "SUP-04", "held", "1", gross=1), self.sub("p", "SUP-02", "awaiting_provider", "1")]
        self.assertEqual(rank_submissions(rows), {})
        self.assertEqual(active_versions(rows)["p"]["category"], "provider_pending")


def offer(price, evidence, kind, speaker="supplier", includes_gst=None):
    return {"unit_price_inr": price, "evidence": evidence, "offer_type": kind, "speaker": speaker,
            "includes_gst": includes_gst, "condition": None}


def spoken(text, *offers, quantity=100, gst=18):
    return SpokenQuote.model_validate({
        "currency": "INR", "total_inr": None, "total_evidence": None, "delivery_days": None, "delivery_evidence": None,
        "payment_days": None, "payment_evidence": None, "commitments": [],
        "lines": [{"product": None, "quantity": None, "unit": "m", "gst_pct": None, "quantity_evidence": None,
                   "tax_evidence": None,
                   "offers": [{"unit_price_inr": price, "evidence": evidence, "offer_type": kind, "speaker": "supplier",
                               "includes_gst": None, "condition": None} for price, evidence, kind in offers]}]})


class VoiceOfferTests(unittest.TestCase):
    def ground(self, text, *offers, buyer=None):
        _, prices, _, _ = ground_voice_quote(spoken(text, *offers), SUPPLIER_BY_ID["SUP-03"], "V", text, buyer)
        return prices[0]

    def test_can_revise_is_a_revised_supplier_offer(self):
        text = ("We are offering 100 metres of 4 square millimetre FRLS copper wire at 125 rupees per metre excluding GST. "
                "We can revise to 108 rupees per metre excluding 18 percent GST.")
        price = self.ground(text, (125, "at 125 rupees per metre excluding GST", "opening"),
                            (108, "We can revise to 108 rupees per metre excluding 18 percent GST", "counteroffer"))
        self.assertEqual((price["opening_inr"], price["negotiated_inr"], price["negotiated_offer_type"]), (125, 108, "revised"))
        self.assertIs(price["negotiated_tax_included"], False)
        self.assertIs(price["opening_tax_included"], False)

    def test_tentative_conditional_declined_and_buyer_prices_are_not_binding(self):
        cases = [
            ("Maybe we could go to 110 rupees per metre.", (110, "we could go to 110 rupees per metre", "revised")),
            ("If you order 500 metres, we can do 100 rupees per metre.", (100, "we can do 100 rupees per metre", "revised")),
            ("You asked for 100 rupees per metre.", (100, "You asked for 100 rupees per metre", "revised")),
            ("We cannot do 100 rupees per metre.", (100, "We cannot do 100 rupees per metre", "final")),
            ("Can you accept 108 rupees per metre?", (108, "accept 108 rupees per metre", "final")),
        ]
        for text, offered in cases:
            with self.subTest(text=text):
                self.assertIsNone(self.ground(text, offered)["negotiated_inr"])

    def test_counteroffer_after_buyer_request_keeps_only_the_supplier_price(self):
        text = "You asked for 100 rupees, but we can do 110 rupees per metre excluding GST."
        price = self.ground(text, (100, "You asked for 100 rupees", "buyer_proposal"),
                            (110, "we can do 110 rupees per metre excluding GST", "counteroffer"))
        self.assertEqual(price["negotiated_inr"], 110)
        self.assertEqual([row["offer_type"] for row in price["offers"]], ["buyer_proposal", "revised"])

    def test_buyer_track_prices_are_never_supplier_commitments(self):
        price = self.ground("Our rate is 125 rupees per metre.", (100, "can you do 100 rupees", "final"),
                            buyer="Can you do 100 rupees per metre?")
        self.assertIsNone(price["negotiated_inr"])
        self.assertEqual(price["offers"][0]["speaker"], "buyer")

    def test_hindi_and_hinglish_variations(self):
        hindi = "पहले रेट 125 रुपये था। अब हम 108 रुपये प्रति मीटर कर सकते हैं, जीएसटी अलग।"
        price = self.ground(hindi, (125, "पहले रेट 125 रुपये था", "opening"), (108, "अब हम 108 रुपये प्रति मीटर कर सकते हैं", "revised"))
        self.assertEqual((price["opening_inr"], price["negotiated_inr"]), (125, 108))
        self.assertIsNone(self.ground("अगर आप 500 मीटर लेंगे तो 100 रुपये कर देंगे।",
                                      (100, "100 रुपये कर देंगे", "revised"))["negotiated_inr"])
        self.assertEqual(self.ground("Rate 108 kar denge, GST 18% extra.", (108, "Rate 108 kar denge", "revised"))["negotiated_inr"], 108)
        self.assertIsNone(self.ground("Shayad 110 ho sakta hai.", (110, "Shayad 110 ho sakta hai", "revised"))["negotiated_inr"])
        self.assertIsNone(self.ground("Agar 500 meter loge to 100 kar denge.", (100, "100 kar denge", "revised"))["negotiated_inr"])
        # A bare amount is still classified as the supplier's final offer, but without a per-unit or total basis it
        # is never used as a price (mathematical audit: price basis must be confirmed).
        bare = self.ground("Aapne 100 bola tha, woh nahi ho payega. 110 final pakka.",
                           (100, "Aapne 100 bola tha", "buyer_proposal"), (110, "110 final pakka", "final"))
        self.assertEqual((bare["negotiated_offer_type"], bare["negotiated_amount_inr"]), ("final", 110))
        self.assertEqual(bare["negotiated_price_basis"], "unknown")
        self.assertIsNone(bare["negotiated_inr"])
        final = self.ground("Aapne 100 bola tha, woh nahi ho payega. 110 per meter final pakka.",
                            (100, "Aapne 100 bola tha", "buyer_proposal"), (110, "110 per meter final pakka", "final"))
        self.assertEqual(final["negotiated_inr"], 110)

    def test_live_hindi_sample_with_placeholder_glyphs_and_unpunctuated_hinglish(self):
        # Transcripts and extractor output recorded from the built-in Hindi and Hinglish voice samples.
        hindi = ("यह मेरा कोटेशन है 50 मीटर PPR पानी का पाइप 20 मिली मीटर पहले की दर 70 रुपे प्रती मीटर थी मैं अंतिम दर 60 "
                 "रुपे प्रती मीटर की पुष्टी करता हूँ दोनों दर में GST अलग है GST 18 प्रतिशत डिलीवरी 7 दिन में भुगतान 30 दिन में")
        quote = SpokenQuote.model_validate({
            "currency": "INR", "total_inr": None, "total_evidence": None, "commitments": ["दोनﬁ दर मﬁ GST अलग हﬁ"],
            "delivery_days": 7, "delivery_evidence": "डिलﬁवरﬁ 7 दन मﬁ", "payment_days": 30, "payment_evidence": "भुगतﬁन 30 दन मﬁ",
            "lines": [{"product": "PPR पानी कﬁ पाइप 20 मिली मीटर", "quantity": 50, "unit": "मीटर", "gst_pct": 18,
                       "quantity_evidence": "50 मीटर PPR पानी कﬁ पाइप 20 मिली मीटर", "tax_evidence": "GST 18 पﬁतिशत",
                       "offers": [offer(70, "पहलﬁ कﬁ दर 70 रुपे पﬁतﬁ मीटर थﬁ", "opening", includes_gst=False),
                                  offer(60, "मﬁ अﬁतम दर 60 रुपे पﬁतﬁ मीटर कﬁ पुﬁﬁतﬁ करतﬁ हﬁ", "final", includes_gst=False)]}]})
        grounded, prices, _, _ = ground_voice_quote(quote, SUPPLIER_BY_ID["SUP-03"], "V", hindi)
        self.assertEqual((prices[0]["opening_inr"], prices[0]["negotiated_inr"]), (70, 60))
        self.assertEqual((grounded["delivery_days"], grounded["payment_days"], grounded["lines"][0]["quantity"]), (7, 30, 50))
        evidence = prices[0]["negotiated_evidence"]
        self.assertIn(evidence, hindi)  # repaired to literal transcript text
        self.assertTrue(evidence.startswith("मैं अंतिम दर 60"))
        self.assertIs(prices[0]["negotiated_tax_included"], False)
        # A placeholder may not stand in for digits: a different price does not ground.
        wrong = quote.model_copy(deep=True)
        wrong.lines[0].offers[1].unit_price_inr = 65
        wrong.lines[0].offers[1].evidence = "मﬁ अﬁतम दर 65 रुपे पﬁतﬁ मीटर कﬁ पुﬁﬁतﬁ करतﬁ हﬁ"
        self.assertIsNone(ground_voice_quote(wrong, SUPPLIER_BY_ID["SUP-03"], "V", hindi)[1][0]["negotiated_inr"])
        hinglish = ("नमस्ते यह मेरी सप्लायर क्वोटेशन है क्वांटिटी 100 मीटर है ओरिजिनल रेट 120 रुपए प्रती मीटर था फाइनल रेट 110 "
                    "रुपए प्रती मीटर कंफर्म है दोनों दर में GST अलग है 18 परसेंट डिलिवरी 7 दिन में पेमेंट 30 दिन में")
        price = self.ground(hinglish, (120, "ओरिजिनल रेट 120 रुपए प्रती मीटर था", "opening"),
                            (110, "फाइनल रेट 110 रुपए प्रती मीटर कंफर्म है", "final"))
        self.assertEqual([row["offer_type"] for row in price["offers"]], ["opening", "final"])
        self.assertEqual((price["opening_inr"], price["negotiated_inr"]), (120, 110))

    def test_savings_before_and_including_gst_against_the_submitted_quotation(self):
        quote = {"extracted": {"currency": "INR", "delivery_days": 12, "payment_days": 30,
                               "lines": [{"quantity": 100, "gst_pct": 18}]}}
        prices = [{"opening_inr": 125, "negotiated_inr": 108, "opening_tax_included": False, "negotiated_tax_included": False}]
        summary = voice_price_summary(prices, quote, {0: {"net_unit_paise": 12500, "quantity": 100, "gst_pct": 18,
                                                          "reference": "Q-KONKAN-001"}})
        self.assertEqual((summary["opening_gross_paise"], summary["revised_gross_paise"]), (1475000, 1274400))
        self.assertEqual((summary["potential_savings_paise"], summary["potential_savings_gross_paise"]), (170000, 200600))
        self.assertEqual(summary["reduction_pct"], 13.6)
        self.assertTrue(summary["prices"][0]["opening_matches_submission"])


class NegotiatedRevisionTests(unittest.TestCase):
    def original(self):
        return {"input_id": "Q1", "gross_paise": 1475000, "net_paise": 1250000,
                "matches": [{"selected": "CBL-4-FRLS"}],
                "lines": [{"sku": "CBL-4-FRLS", "quantity": 100.0, "net_unit_paise": 12500}],
                "extracted": {"supplier": "Konkan Industrial Supply", "reference": "Q-KONKAN-001", "currency": "INR",
                              "lines": [{"product": "4 sq mm FRLS insulated copper wire", "quantity": 100.0, "unit": "m",
                                         "unit_price_inr": 125.0, "gst_pct": 18.0, "price_includes_gst": False}],
                              "total_inr": 14750.0, "delivery_days": 12, "payment_days": 30, "documents": ["quotation"],
                              "evidence": ["Unit price excluding GST INR 125/m"]}}

    @patch("demo_workflow.resolve_with_sie", return_value={"selected": "CBL-4-FRLS", "candidates": [], "reason": "match"})
    def test_revised_quotation_reprices_and_preserves_the_original(self, _match):
        original = self.original()
        before = copy.deepcopy(original)
        voice_quote = {"matches": [{"selected": "CBL-4-FRLS"}],
                       "extracted": {"lines": [{"product": "FRLS copper wire", "quantity": None, "unit": None, "gst_pct": 18.0}],
                                     "delivery_days": 12, "payment_days": 30, "evidence": ["We can revise to 108"]}}
        prices = [{"negotiated_inr": 108, "negotiated_tax_included": False, "negotiated_evidence": "We can revise to 108",
                   "negotiated_offer_type": "revised"}]
        terms = revision_terms(original, voice_quote, prices, "neg-1")
        extracted = revised_extraction(original, terms, 1)
        self.assertEqual(original, before)
        self.assertEqual(extracted["reference"], "Q-KONKAN-001-NEG1")
        quote = evaluate_quote(extracted, {"id": "T", "items": [{"sku": "CBL-4-FRLS", "quantity": 100}],
                                           "mandatory_documents": ["quotation"]}, MagicMock(), lambda: {}, "Q1", derive_total=True)
        self.assertEqual((quote["gross_paise"], quote["net_paise"]), (1274400, 1080000))
        self.assertEqual(quote_status(quote), "eligible")
        self.assertEqual(savings(original, quote), {
            "original_gross_paise": 1475000, "original_net_paise": 1250000, "revised_gross_paise": 1274400,
            "revised_net_paise": 1080000, "savings_net_paise": 170000, "savings_gross_paise": 200600, "reduction_pct": 13.6,
            "direction": "reduction", "savings_status": "computed"})

    def test_no_revision_without_a_binding_supplier_price(self):
        voice_quote = {"matches": [], "extracted": {"lines": [{"product": None}], "evidence": []}}
        self.assertIsNone(revision_terms(self.original(), voice_quote, [{"negotiated_inr": None}], "neg-2"))


class SupplierCodeTests(unittest.TestCase):
    def test_register_code_is_separated_and_cross_checked(self):
        self.assertEqual(split_supplier("Deccan Copper Works | SUP-01"), ("Deccan Copper Works", "SUP-01"))
        self.assertEqual(split_supplier("Konkan Industrial Supply (SUP-03)"), ("Konkan Industrial Supply", "SUP-03"))
        self.assertEqual(split_supplier("Deccan Electrical Supply"), ("Deccan Electrical Supply", None))
        extracted = {"supplier": "Deccan Copper Works | SUP-03", "reference": "Q", "currency": "INR", "lines": [],
                     "total_inr": 1, "delivery_days": 10, "payment_days": 30, "documents": ["quotation"], "evidence": []}
        quote = evaluate_quote(extracted, {"id": "T", "items": [], "mandatory_documents": ["quotation"]}, MagicMock(),
                               lambda: {}, "Q1")
        self.assertEqual(quote["supplier"]["id"], "SUP-01")
        self.assertIn(("supplier_code", "hold"), {(flag["code"], flag["level"]) for flag in quote["flags"]})
        unregistered = evaluate_quote({**extracted, "supplier": "Deccan Electrical Supply | SUP-01"},
                                      {"id": "T", "items": [], "mandatory_documents": ["quotation"]}, MagicMock(), lambda: {}, "Q1")
        self.assertIsNone(unregistered["supplier"])  # the identity rule (exact register name) is unchanged


if __name__ == "__main__":
    unittest.main()
