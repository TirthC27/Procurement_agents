import unittest
from unittest.mock import Mock, patch

from demo_data import PRODUCT_BY_ID, SUPPLIER_BY_ID, TENDER_BY_ID
from demo_models import ModelFailure
from vapi_voice import recording, start_web_call
from voice_intelligence import SpokenQuote, ground_voice_quote


def offer(price, evidence, kind, speaker="supplier", includes_gst=None, condition=None):
    return {"unit_price_inr": price, "evidence": evidence, "offer_type": kind, "speaker": speaker,
            "includes_gst": includes_gst, "condition": condition}


class VoiceTests(unittest.TestCase):
    def test_hinglish_tax_fallback_and_commitments(self):
        text = ("100 मीटर केबल। ओरिजिनल रेट 120 रुपए। फाइनल रेट 110 रुपए कंफर्म है। "
                "दोनों दर में GST अलग है। GST 18 परसेंट। डिलिवरी 7 दिन में।")
        quote = SpokenQuote.model_validate({
            "currency": "INR", "total_inr": None, "total_evidence": None, "payment_days": None,
            "payment_evidence": None, "delivery_days": 7, "delivery_evidence": "डिलिवरी 7 दिन में",
            "commitments": ["Delivery tomorrow"],
            "lines": [{
                "product": "केबल", "quantity": 100, "quantity_evidence": "100 मीटर", "unit": "मीटर",
                "gst_pct": 18, "tax_evidence": "GST 18 परसेंट",
                "offers": [
                    offer(120, "ओरिजिनल रेट 120 रुपए", "opening"),
                    offer(110, "फाइनल रेट 110 रुपए कंफरम है", "final"),
                ],
            }],
        })
        grounded, prices, commitments, _ = ground_voice_quote(quote, SUPPLIER_BY_ID["SUP-01"], "VOICE-1", text)
        self.assertEqual(grounded["lines"][0]["unit_price_inr"], 110)
        self.assertEqual(prices[0]["negotiated_evidence"], "फाइनल रेट 110 रुपए कंफर्म है")
        self.assertFalse(prices[0]["opening_tax_included"])
        self.assertFalse(prices[0]["negotiated_tax_included"])
        self.assertEqual(grounded["delivery_days"], 7)
        self.assertIn("डिलिवरी 7 दिन में", commitments)
        self.assertNotIn("Delivery tomorrow", commitments)
        altered = text.replace("फाइनल रेट 110 रुपए कंफर्म है", "110 रुपए शायद")
        grounded, _, _, _ = ground_voice_quote(quote, SUPPLIER_BY_ID["SUP-01"], "VOICE-2", altered)
        self.assertIsNone(grounded["lines"][0]["unit_price_inr"])

    def test_devanagari_vowel_length_variants_still_ground_terms(self):
        transcript = "डिलीवरी 7 दिन में पेमेंट 30 दिन में"
        quote = SpokenQuote.model_validate({
            "currency": None, "total_inr": None, "total_evidence": None, "lines": [], "commitments": [],
            "delivery_days": 7, "delivery_evidence": "डिलिवरि 7 दिन में",
            "payment_days": 30, "payment_evidence": "पेमैंट 30 दिन में",
        })
        grounded, _, _, _ = ground_voice_quote(quote, SUPPLIER_BY_ID["SUP-02"], "VOICE-3", transcript)
        self.assertEqual((grounded["delivery_days"], grounded["payment_days"]), (7, 30))
        wrong = quote.model_copy(update={"delivery_evidence": "डिलिवरि 9 दिन में", "delivery_days": 9})
        self.assertIsNone(ground_voice_quote(wrong, SUPPLIER_BY_ID["SUP-02"], "VOICE-4", transcript)[0]["delivery_days"])

    @patch("vapi_voice.public_call_token", return_value="synthetic-public-token")
    @patch("vapi_voice.vapi_request")
    def test_browser_call_uses_groq_and_no_phone_number(self, request, _token):
        identifier = "cefbdcbe-deb2-4eb9-8331-10c25f048cc4"
        request.return_value.json.return_value = {"id": identifier, "webCallUrl": "https://vapi.daily.co/example"}
        with self.assertRaises(ModelFailure):
            start_web_call(SUPPLIER_BY_ID["SUP-01"], TENDER_BY_ID["DEMO-RFQ-01"], PRODUCT_BY_ID, "en",
                           origin="https://unconfigured.example")
        with patch.dict("os.environ", {"APP_ORIGINS": "https://demo.example, http://127.0.0.1:5173"}):
            self.assertEqual(start_web_call(SUPPLIER_BY_ID["SUP-01"], TENDER_BY_ID["DEMO-RFQ-01"], PRODUCT_BY_ID, "en",
                                            origin="https://demo.example"),
                             (identifier, "https://vapi.daily.co/example"))
        self.assertEqual(request.call_args.kwargs["origin"], "https://demo.example")
        self.assertEqual(request.call_args.args, ("POST", "call/web"))
        body = request.call_args.kwargs["json"]
        self.assertEqual(set(body), {"assistant"})
        self.assertEqual(body["assistant"]["model"]["provider"], "groq")
        self.assertTrue(body["assistant"]["artifactPlan"]["recordingEnabled"])

    @patch("vapi_voice.requests.get")
    @patch("vapi_voice.vapi_request")
    def test_recording_redirect_uses_no_authorization(self, request, download):
        redirected = Mock(is_redirect=True, headers={"Location": "https://storage.googleapis.com/test/track"})
        request.return_value.is_redirect = redirected.is_redirect
        request.return_value.headers = redirected.headers
        storage = download.return_value.__enter__.return_value
        storage.status_code = 200
        storage.iter_content.return_value = [b"RIFFxxxxWAVE"]
        identifier = "cefbdcbe-deb2-4eb9-8331-10c25f048cc4"
        self.assertEqual(recording(identifier, "customer"), (b"RIFFxxxxWAVE", "wav"))
        self.assertNotIn("headers", download.call_args.kwargs)
        with self.assertRaises(ValueError):
            recording(identifier, "combined")
