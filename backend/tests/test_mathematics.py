"""Mathematical regression suite for BidTrust procurement arithmetic.

Expected values are calculated by hand in the comments, independently of the implementation. No test calls a live
model: model outputs are fixed inputs, and the deterministic engine is what is under test.
"""
import random
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

import financial
from demo_data import POLICY, SUPPLIER_BY_ID
from demo_workflow import (SupplierQuote, compare_quotes, day_value_present, evaluate_quote, grounded_quote,
                           quantity_numbers, unit_factor)
from negotiation import savings
from procurement import rank_submissions
from routes.demo import misstates_totals
from voice_intelligence import SpokenQuote, ground_voice_quote, voice_price_summary

WEIGHTS = POLICY["ranking"]
MAX_DAYS = POLICY["max_delivery_days"]


class MoneyTests(unittest.TestCase):
    def test_rupee_paise_conversion_happens_once(self):
        self.assertEqual(financial.rupees_to_paise(18000), 1_800_000)          # 18000 × 100
        self.assertEqual(financial.rupees_to_paise("180"), 18_000)             # ₹180 per metre is 18000 paise, not ₹18000
        self.assertEqual(financial.paise_to_rupees(1_274_400), Decimal("12744"))
        self.assertEqual(financial.rupees_to_paise(0.1 + 0.2), 30)             # float noise does not leak into paise

    def test_indian_and_spoken_amounts(self):
        cases = {"₹1,50,000": 150000, "1.5 lakh": 150000, "20 thousand": 20000, "Rs. 12,744.00": 12744,
                 "2 crore": 20_000_000, "INR 150,000": 150000, "₹ 15000/-": 15000, "20 हज़ार": 20000}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(financial.parse_inr(text), Decimal(expected))
        for text in ("1,5000", "180 per metre", "about 2 lakh", "", "₹", "1.5 dozen"):
            with self.subTest(text=text):
                self.assertIsNone(financial.parse_inr(text))

    def test_invalid_numbers_are_rejected(self):
        for value in (float("nan"), float("inf"), None, True, "abc"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                financial.to_decimal(value)

    def test_percentage_denominators(self):
        self.assertEqual(financial.percentage(39, 40), 97.5)                  # 39 / 40
        self.assertEqual(financial.percentage(38, 40), 95.0)
        self.assertEqual(financial.percentage(13, 14, 2), 92.86)              # 0.928571… → 92.86
        self.assertIsNone(financial.percentage(1, 0))
        self.assertEqual(financial.percentage(1, 8, 0), 13.0)                 # 12.5 rounds half up, not to even


class LineAmountTests(unittest.TestCase):
    def test_gst_exclusive_line(self):
        # 100 m × ₹112 = ₹11,200 net; GST 18% = ₹2,016; gross ₹13,216.
        amounts = financial.line_amounts(100, 112, 18, False)
        self.assertEqual((amounts["net_paise"], amounts["gst_paise"], amounts["gross_paise"]), (1_120_000, 201_600, 1_321_600))
        self.assertEqual(amounts["net_unit_paise"], 11_200)

    def test_gst_inclusive_line(self):
        # 100 m × ₹147.50 incl. 18% = ₹14,750 gross; net = 14750 / 1.18 = ₹12,500; GST ₹2,250.
        amounts = financial.line_amounts(100, 147.5, 18, True)
        self.assertEqual((amounts["net_paise"], amounts["gst_paise"], amounts["gross_paise"]), (1_250_000, 225_000, 1_475_000))
        self.assertEqual(financial.inclusive_split(1_475_000, 18), (1_250_000, 225_000))

    def test_zero_gst_multiple_rates_and_unit_conversion(self):
        self.assertEqual(financial.line_amounts(3, 99.99, 0, False)["gst_paise"], 0)
        lines = [financial.line_amounts(100, 112, 18, False), financial.line_amounts(10, 50, 5, False)]
        # ₹11,200 + ₹500 net; GST ₹2,016 + ₹25; gross ₹13,216 + ₹525.
        self.assertEqual(financial.quote_totals(lines), {"net_paise": 1_170_000, "gst_paise": 204_100, "gross_paise": 1_374_100})
        # 0.1 km at ₹1,12,000 per km = 100 m at ₹112 per m (112000 / 1000); net ₹11,200.
        km = financial.line_amounts("0.1", 112000, 18, False, Decimal(1000))
        self.assertEqual((km["quantity"], km["net_unit_paise"], km["net_paise"]), (Decimal("100.0"), 11_200, 1_120_000))

    def test_invalid_lines_are_rejected(self):
        for args in ((0, 10, 18, False), (-1, 10, 18, False), (1, -5, 18, False), (1, 10, 101, False),
                     (1, 10, 18, None), (1, float("nan"), 18, False)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                financial.line_amounts(*args)

    def test_property_net_plus_gst_equals_gross(self):
        generator = random.Random(20261206)
        for _ in range(3000):
            quantity = Decimal(generator.randint(1, 1_000_000)) / Decimal(10 ** generator.randint(0, 3))
            price = Decimal(generator.randint(1, 10_000_000)) / 100
            rate = Decimal(generator.choice([0, 5, 12, 18, 28]))
            inclusive = generator.random() < 0.5
            amounts = financial.line_amounts(quantity, price, rate, inclusive)
            self.assertEqual(amounts["net_paise"] + amounts["gst_paise"], amounts["gross_paise"])
            stated = quantity * price * 100
            if inclusive:
                self.assertEqual(amounts["gross_paise"], financial.round_paise(stated))
                # |net·(1+r) − gross| ≤ 0.5·(1+r) (net rounding) + 0.5 (gross rounding)
                self.assertLessEqual(abs(amounts["net_paise"] * (1 + rate / 100) - amounts["gross_paise"]),
                                     Decimal("0.5") * (1 + rate / 100) + Decimal("0.5"))
            else:
                self.assertEqual(amounts["net_paise"], financial.round_paise(stated))
                self.assertLessEqual(abs(amounts["gst_paise"] - stated * rate / 100), 1)
            self.assertGreaterEqual(amounts["gross_paise"], amounts["net_paise"])

    def test_printed_total_is_preserved_next_to_the_computed_total(self):
        check = financial.printed_total_check(1_321_600, 13000, POLICY["arithmetic_tolerance_paise"])
        self.assertEqual((check["printed_paise"], check["computed_paise"], check["difference_paise"]), (1_300_000, 1_321_600, -21_600))
        self.assertFalse(check["within_tolerance"])
        self.assertTrue(financial.printed_total_check(1_321_600, 13216.5, 100)["within_tolerance"])  # 50 paise ≤ ₹1


class UnitTests(unittest.TestCase):
    def test_conversions(self):
        self.assertEqual(unit_factor("km", "m"), Decimal(1000))
        self.assertEqual(unit_factor("cm", "m"), Decimal("0.01"))
        self.assertEqual(unit_factor("mm", "m"), Decimal("0.001"))
        self.assertEqual(unit_factor("grams", "kg"), Decimal("0.001"))
        self.assertEqual(unit_factor("tonne", "kg"), Decimal(1000))
        self.assertEqual(unit_factor("mtrs", "m"), Decimal(1))
        for unit, catalogue in (("box", "pc"), ("pack", "pc"), ("roll", "m"), ("sq mm", "m"), ("MT", "kg"), ("kg", "m"), (None, "m")):
            with self.subTest(unit=unit):
                self.assertIsNone(unit_factor(unit, catalogue))

    def test_dimensions_are_not_quantities(self):
        self.assertEqual(quantity_numbers("100 metres of 4 sq mm FRLS copper wire"), {Decimal(100)})
        self.assertEqual(quantity_numbers("20 mm PPR pipe, 50 m"), {Decimal(50)})
        self.assertEqual(quantity_numbers("60 nos 18 W LED batten"), {Decimal(60)})


class DayTests(unittest.TestCase):
    def test_only_calendar_days_ground(self):
        self.assertTrue(day_value_present("Delivery 10 calendar days from PO", 10))
        self.assertTrue(day_value_present("डिलीवरी 20 दिन।", 20))
        self.assertTrue(day_value_present("Payment: Net 30", 30, payment=True))
        self.assertFalse(day_value_present("Delivery within 1 month", 1))
        self.assertFalse(day_value_present("Delivery within 2 weeks", 2))
        self.assertFalse(day_value_present("Delivery 10 working days", 10))
        self.assertFalse(day_value_present("Delivery 110 days", 10))

    def test_bid_validity_is_not_a_delivery_period(self):
        source = ("Quote: Q-1\nSupplier: Deccan Copper Works\nOffer validity is 90 calendar days; this is not the delivery period.\n"
                  "Delivery 10 calendar days from PO\nPayment 30 days after delivery")
        base = {"supplier": "Deccan Copper Works", "reference": "Q-1", "currency": None, "lines": [], "total_inr": None,
                "payment_days": 30, "documents": [], "evidence": []}
        wrong, missing = grounded_quote(SupplierQuote.model_validate({**base, "delivery_days": 90}), source)
        self.assertIsNone(wrong["delivery_days"])
        self.assertIn("delivery_days", missing)
        right, _ = grounded_quote(SupplierQuote.model_validate({**base, "delivery_days": 10}), source)
        self.assertEqual((right["delivery_days"], right["payment_days"]), (10, 30))

    def test_one_month_offer_is_not_converted_to_days(self):
        source = "Supplier: Deccan Copper Works\nDelivery within one month (1 month) of order"
        quote = SupplierQuote.model_validate({"supplier": "Deccan Copper Works", "reference": None, "currency": None, "lines": [],
                                              "total_inr": None, "delivery_days": 1, "payment_days": None,
                                              "documents": [], "evidence": []})
        grounded, missing = grounded_quote(quote, source)
        self.assertIsNone(grounded["delivery_days"])  # needs clarification against a 14-day limit; no date is invented

    def test_dimension_is_not_grounded_as_order_quantity(self):
        source = "Quote: Q-2\nProduct: 4 sq mm FRLS copper wire, quantity as per schedule\nUnit price: INR 112 per metre excluding GST"
        quote = SupplierQuote.model_validate({
            "supplier": None, "reference": "Q-2", "currency": "INR", "total_inr": None, "delivery_days": None, "payment_days": None,
            "documents": [], "evidence": [], "lines": [{"product": "4 sq mm FRLS copper wire", "quantity": 4, "unit": "m",
                                                        "unit_price_inr": 112, "gst_pct": None, "price_includes_gst": False}]})
        grounded, missing = grounded_quote(quote, source)
        self.assertIsNone(grounded["lines"][0]["quantity"])
        self.assertIn("lines.0.quantity", missing)


class BudgetTests(unittest.TestCase):
    def test_gst_inclusive_ceiling(self):
        limits = financial.budget_limits(15000, 100, 18, budget_includes_gst=True)
        self.assertEqual(limits["max_gross_unit_inr"], Decimal(150))                              # 15000 / 100
        self.assertEqual(round(limits["max_net_unit_inr"], 10), Decimal("127.1186440678"))         # 150 / 1.18
        self.assertEqual(limits["max_net_unit_inr_2dp"], Decimal("127.11"))
        # 127.11 → net ₹12,711, gross ₹14,998.98 ≤ ₹15,000; 127.12 → gross ₹15,000.16 > ₹15,000.
        self.assertLessEqual(financial.line_amounts(100, "127.11", 18, False)["gross_paise"], 1_500_000)
        self.assertGreater(financial.line_amounts(100, "127.12", 18, False)["gross_paise"], 1_500_000)

    def test_rounding_never_admits_an_over_budget_total(self):
        generator = random.Random(7)
        for _ in range(500):
            budget = Decimal(generator.randint(100, 10_000_000)) / 100
            quantity = generator.randint(1, 5000)
            rate = generator.choice([0, 5, 12, 18, 28])
            limits = financial.budget_limits(budget, quantity, rate)
            if limits["max_net_unit_inr_2dp"] > 0:
                gross = financial.line_amounts(quantity, limits["max_net_unit_inr_2dp"], rate, False)["gross_paise"]
                self.assertLessEqual(gross, financial.rupees_to_paise(budget))

    def test_estimate_comparison_states_both_tax_bases(self):
        self.assertEqual(financial.budget_check(15000, 1_120_000, 1_321_600)["status"], "within")
        self.assertEqual(financial.budget_check(15000, 1_313_600, 1_550_048)["status"], "depends_on_tax_basis")
        self.assertEqual(financial.budget_check(15000, 1_530_000, 1_805_400)["status"], "exceeds")
        self.assertFalse(financial.budget_check(15000, 1, 1)["estimate_is_ceiling"])
        for estimate in (None, 0, -1, "abc", True):
            with self.subTest(estimate=estimate):
                self.assertIsNone(financial.budget_check(estimate, 1_120_000, 1_321_600))


class SavingsTests(unittest.TestCase):
    def amounts(self, price, quantity=100):
        line = financial.line_amounts(quantity, price, 18, False)
        return {"net_paise": line["net_paise"], "gross_paise": line["gross_paise"], "quantity": Decimal(quantity)}

    def test_regression_fixture_125_to_108(self):
        # Net ₹12,500 → ₹10,800; GST ₹2,250 → ₹1,944; gross ₹14,750 → ₹12,744.
        opening, revised = self.amounts(125), self.amounts(108)
        self.assertEqual((opening["net_paise"], opening["gross_paise"]), (1_250_000, 1_475_000))
        self.assertEqual((revised["net_paise"], revised["gross_paise"]), (1_080_000, 1_274_400))
        self.assertEqual(opening["gross_paise"] - opening["net_paise"], 225_000)
        self.assertEqual(revised["gross_paise"] - revised["net_paise"], 194_400)
        result = financial.negotiation_savings(opening, revised)
        # Pre-tax ₹1,700; incl. GST ₹2,006; 1700 / 12500 = 13.6 %.
        self.assertEqual((result["savings_net_paise"], result["savings_gross_paise"], result["reduction_pct"]), (170_000, 200_600, 13.6))
        self.assertEqual(result["direction"], "reduction")
        self.assertEqual(result["opening_gross_paise"] - result["revised_gross_paise"], result["savings_gross_paise"])

    def test_price_increase_is_not_a_saving(self):
        result = financial.negotiation_savings(self.amounts(108), self.amounts(125))
        self.assertEqual((result["direction"], result["savings_net_paise"], result["reduction_pct"]), ("increase", -170_000, -15.7))

    def test_incomparable_offers_have_no_savings(self):
        cases = [(None, self.amounts(108)), (self.amounts(125), None),
                 (self.amounts(125), {**self.amounts(108, 200)}),
                 (self.amounts(125), {**self.amounts(108), "confirmed": False}),
                 ({"net_paise": 0, "gross_paise": 0, "quantity": Decimal(100)}, self.amounts(108)),
                 ({**self.amounts(125), "quantity": None}, self.amounts(108))]
        for opening, revised in cases:
            with self.subTest(opening=opening, revised=revised):
                result = financial.negotiation_savings(opening, revised)
                self.assertEqual(result["status"], "not_comparable")
                self.assertIsNone(result["savings_net_paise"])
                self.assertIsNone(result["reduction_pct"])

    def test_revision_savings_require_the_same_items(self):
        original = {"gross_paise": 1_475_000, "net_paise": 1_250_000, "lines": [{"sku": "CBL-4-FRLS", "quantity": 100.0}]}
        revised = {"gross_paise": 1_274_400, "net_paise": 1_080_000, "lines": [{"sku": "CBL-4-FRLS", "quantity": 100.0}]}
        self.assertEqual(savings(original, revised)["savings_gross_paise"], 200_600)
        more = {**revised, "lines": [{"sku": "CBL-4-FRLS", "quantity": 150.0}]}
        self.assertEqual(savings(original, more)["savings_status"], "not_comparable")
        self.assertNotIn("savings_net_paise", savings(original, more))


def voice(transcript, offers, quantity=100, quantity_evidence="Quantity 100 metres", gst=18, tax_evidence="GST 18%"):
    return SpokenQuote.model_validate({
        "currency": "INR", "total_inr": None, "total_evidence": None, "delivery_days": None, "delivery_evidence": None,
        "payment_days": None, "payment_evidence": None, "commitments": [],
        "lines": [{"product": None, "quantity": quantity, "unit": "metres", "gst_pct": gst, "quantity_evidence": quantity_evidence,
                   "tax_evidence": tax_evidence,
                   "offers": [{"unit_price_inr": price, "evidence": evidence, "offer_type": kind, "speaker": speaker,
                               "includes_gst": None, "condition": None} for price, evidence, kind, speaker in offers]}]})


class VoiceMathTests(unittest.TestCase):
    def test_price_basis_words(self):
        self.assertEqual(financial.price_basis("125 rupees per metre excluding GST"), "unit")
        self.assertEqual(financial.price_basis("फाइनल रेट 110 रुपए प्रती मीटर"), "unit")
        self.assertEqual(financial.price_basis("Rate 108 kar denge"), "unit")
        self.assertEqual(financial.price_basis("Our final total is 20000 rupees"), "total")
        self.assertEqual(financial.price_basis("कुल 20000 रुपये"), "total")
        self.assertEqual(financial.price_basis("20000 for 100 metres"), "total")
        self.assertEqual(financial.price_basis("110 final pakka"), "unknown")
        self.assertEqual(financial.price_basis("total 20000, that is 200 per metre"), "unknown")

    def test_spoken_total_is_never_used_as_a_unit_price(self):
        # The live-call failure: ₹20,000 for the whole order must become ₹200 per metre, never ₹20,000 per metre.
        transcript = ("Quantity 100 metres. Our final total is 20000 rupees for 100 metres excluding GST. GST 18%.")
        spoken = voice(transcript, [(20000, "Our final total is 20000 rupees for 100 metres excluding GST", "final", "supplier")])
        grounded, prices, _, _ = ground_voice_quote(spoken, SUPPLIER_BY_ID["SUP-03"], "V", transcript)
        self.assertEqual((prices[0]["negotiated_price_basis"], prices[0]["negotiated_amount_inr"]), ("total", 20000))
        self.assertEqual(prices[0]["negotiated_inr"], 200.0)
        self.assertEqual(grounded["lines"][0]["unit_price_inr"], 200.0)
        amounts = financial.line_amounts(100, grounded["lines"][0]["unit_price_inr"], 18, False)
        self.assertEqual(amounts["net_paise"], 2_000_000)  # the stated ₹20,000 total, not ₹20,00,000

    def test_ai_buyer_counteroffer_that_confuses_a_total_is_reported(self):
        transcript = "Quantity 100 metres. Our final total is 20000 rupees for 100 metres excluding GST. GST 18%."
        buyer = "Can you do 13000 rupees per metre?"
        spoken = voice(transcript, [(20000, "Our final total is 20000 rupees for 100 metres excluding GST", "final", "supplier"),
                                    (13000, "Can you do 13000 rupees per metre", "buyer_proposal", "buyer")])
        _, prices, _, _ = ground_voice_quote(spoken, SUPPLIER_BY_ID["SUP-03"], "V", transcript, buyer)
        codes = {row["code"] for row in prices[0]["counteroffer_warnings"]}
        self.assertEqual(codes, {"buyer_proposal_not_lower", "buyer_total_as_unit"})
        self.assertEqual(prices[0]["negotiated_inr"], 200.0)  # the buyer's figure never becomes the price

    def test_amount_without_basis_needs_clarification(self):
        transcript = "Quantity 100 metres. 110 final pakka. GST 18% extra."
        spoken = voice(transcript, [(110, "110 final pakka", "final", "supplier")])
        grounded, prices, _, _ = ground_voice_quote(spoken, SUPPLIER_BY_ID["SUP-03"], "V", transcript)
        self.assertIsNone(grounded["lines"][0]["unit_price_inr"])
        self.assertEqual(prices[0]["negotiated_amount_inr"], 110)
        self.assertIn("per unit or the total", prices[0]["basis_issue"])

    def test_spoken_months_and_dimensions_do_not_ground(self):
        transcript = "100 meters of 4 square millimetre wire. Delivery within one month."
        spoken = SpokenQuote.model_validate({
            "currency": None, "total_inr": None, "total_evidence": None, "payment_days": None, "payment_evidence": None,
            "commitments": [], "delivery_days": 1, "delivery_evidence": "Delivery within one month",
            "lines": [{"product": None, "quantity": 4, "unit": "m", "gst_pct": None, "quantity_evidence": "100 meters of 4 square millimetre wire",
                       "tax_evidence": None, "offers": []}]})
        grounded, _, _, _ = ground_voice_quote(spoken, SUPPLIER_BY_ID["SUP-03"], "V", transcript)
        self.assertIsNone(grounded["delivery_days"])
        self.assertIsNone(grounded["lines"][0]["quantity"])

    def baseline(self):
        return {0: {"net_unit_paise": 12500, "net_paise": 1_250_000, "gross_paise": 1_475_000, "quantity": 100.0, "unit": "m",
                    "sku": "CBL-4-FRLS", "gst_pct": 18, "reference": "Q-KONKAN-001"}}

    def summary(self, negotiated, quantity=None, unit=None):
        quote = {"extracted": {"currency": "INR", "delivery_days": 12, "payment_days": 30,
                               "lines": [{"quantity": quantity, "unit": unit, "gst_pct": 18}]}}
        prices = [{"opening_inr": None, "opening_tax_included": None, "negotiated_inr": negotiated, "negotiated_tax_included": False}]
        return voice_price_summary(prices, quote, self.baseline())

    def test_voice_summary_against_submission(self):
        summary = self.summary(108)
        self.assertEqual((summary["opening_net_paise"], summary["revised_net_paise"]), (1_250_000, 1_080_000))
        self.assertEqual((summary["opening_gross_paise"], summary["revised_gross_paise"]), (1_475_000, 1_274_400))
        self.assertEqual((summary["potential_savings_paise"], summary["potential_savings_gross_paise"]), (170_000, 200_600))
        self.assertEqual((summary["reduction_pct"], summary["direction"]), (13.6, "reduction"))
        self.assertEqual(summary["prices"][0]["unit_price_reduction_inr"], 17.0)

    def test_voice_summary_increase_quantity_mismatch_and_units(self):
        increase = self.summary(130)
        self.assertEqual((increase["direction"], increase["potential_savings_paise"]), ("increase", -50_000))
        mismatch = self.summary(108, quantity=200, unit="m")
        self.assertIsNone(mismatch["potential_savings_paise"])
        self.assertIn("quantity differs", mismatch["prices"][0]["savings_reason"])
        # ₹108,000 per km for 0.1 km is the same order as ₹108 per metre for 100 m.
        kilometres = self.summary(108000, quantity=0.1, unit="km")
        self.assertEqual(kilometres["potential_savings_paise"], 170_000)
        unknown_unit = self.summary(108, quantity=100, unit="coil")
        self.assertIsNone(unknown_unit["potential_savings_paise"])


def eligible_quote(input_id, supplier_id, gross, net, delivery, payment=30):
    return {"input_id": input_id, "supplier": SUPPLIER_BY_ID[supplier_id], "flags": [], "fingerprint": input_id,
            "extracted": {"reference": f"REF-{input_id}", "delivery_days": delivery, "payment_days": payment},
            "gross_paise": gross, "net_paise": net, "gst_paise": gross - net, "lines": []}


def submission(bid, supplier_id, status, at, gross, delivery=10, payment=30, state="completed"):
    return {"bid_id": bid, "supplier_id": supplier_id, "submitted_at": at, "evaluation_state": state,
            "evaluation": {"status": status, "quotation": {"gross_paise": gross, "delivery_days": delivery, "payment_days": payment}}}


class ScoringTests(unittest.TestCase):
    def test_reproduces_the_observed_tender_comparison(self):
        # Deccan: ₹13,216, 97% on time, 10 days, net 30. Konkan NEG1: ₹12,744, 86%, 12 days, net 30.
        # Deccan  price 65 × 12744/13216 = 62.678571; on-time 19.4; delivery 10 × (1 − 10/15) = 3.333333;
        #         payment 5 × 30/45 = 3.333333; total 88.745238 → 88.75 (the earlier 88.74 summed rounded parts).
        # Konkan  65 + 17.2 + 10 × (1 − 12/15) = 2 + 3.333333 = 87.533333 → 87.53.
        rows = [submission("deccan", "SUP-01", "eligible", "2026-12-06T01", 1_321_600),
                submission("konkan-v1", "SUP-03", "eligible", "2026-12-06T01", 1_475_000, delivery=12),
                submission("konkan-neg1", "SUP-03", "eligible", "2026-12-06T02", 1_274_400, delivery=12),
                submission("narmada", "SUP-04", "held", "2026-12-06T01", None, delivery=25)]
        ranking = rank_submissions(rows)
        self.assertEqual(set(ranking), {"deccan", "konkan-neg1"})
        self.assertEqual(ranking["deccan"]["policy_score"], 88.75)
        self.assertEqual(ranking["deccan"]["components"], {"price": 62.68, "on_time": 19.4, "delivery": 3.33, "payment": 3.33})
        self.assertEqual(ranking["konkan-neg1"]["policy_score"], 87.53)
        self.assertEqual(ranking["konkan-neg1"]["components"], {"price": 65.0, "on_time": 17.2, "delivery": 2.0, "payment": 3.33})
        self.assertEqual((ranking["deccan"]["rank"], ranking["konkan-neg1"]["rank"]), (1, 2))

    def test_held_duplicate_and_superseded_rows_do_not_change_eligible_scores(self):
        base = [submission("deccan", "SUP-01", "eligible", "1", 1_321_600),
                submission("konkan", "SUP-03", "eligible", "1", 1_274_400, delivery=12)]
        noisy = base + [submission("narmada", "SUP-04", "held", "1", 100),                       # cheapest but held
                        submission("deccan-old", "SUP-01", "eligible", "0", 1_000_000),           # superseded version
                        submission("sahyadri", "SUP-02", "needs_clarification", "1", 900_000),
                        submission("deccan-new", "SUP-01", None, "2", None, state="running")]     # newer upload still running
        self.assertEqual({key: value["policy_score"] for key, value in rank_submissions(base).items()},
                         {key: value["policy_score"] for key, value in rank_submissions(noisy).items()})

    def test_missing_terms_are_not_scored_and_zero_day_delivery_is_full_credit(self):
        rows = [submission("a", "SUP-01", "eligible", "1", 1_000_000, delivery=None),
                submission("b", "SUP-02", "eligible", "1", 1_000_000, delivery=0)]
        ranking = rank_submissions(rows)
        self.assertNotIn("a", ranking)
        self.assertEqual(ranking["b"]["components"]["delivery"], 10.0)   # 10 × (1 − 0/15); previously defaulted to 14 days

    def test_ties_break_deterministically(self):
        rows = [submission("z", "SUP-07", "eligible", "1", 1_000_000), submission("y", "SUP-11", "eligible", "1", 1_000_000)]
        # SUP-07 has 95% on time, SUP-11 96%: SUP-11 leads on score.
        self.assertEqual(rank_submissions(rows)["y"]["rank"], 1)
        same = [submission("b", "SUP-01", "eligible", "1", 1_000_000), submission("a", "SUP-01", "eligible", "1", 1_000_000)]
        entries = [{"key": row["bid_id"], "gross_paise": 1_000_000, "on_time_pct": 97, "delivery_days": 10, "payment_days": 30,
                    "supplier_id": "SUP-01"} for row in same]
        first = financial.score_population(entries, WEIGHTS, MAX_DAYS)
        second = financial.score_population(list(reversed(entries)), WEIGHTS, MAX_DAYS)
        self.assertEqual({key: value["rank"] for key, value in first.items()}, {key: value["rank"] for key, value in second.items()})
        self.assertEqual(first["a"]["rank"], 1)

    def test_score_ranges_and_direction(self):
        generator = random.Random(11)
        for _ in range(300):
            entries = [{"key": index, "gross_paise": generator.randint(1, 10 ** 9), "on_time_pct": generator.randint(0, 100),
                        "delivery_days": generator.randint(0, MAX_DAYS), "payment_days": generator.randint(0, 120),
                        "supplier_id": f"S{index}"} for index in range(generator.randint(1, 6))]
            for row in financial.score_population(entries, WEIGHTS, MAX_DAYS).values():
                self.assertTrue(0 < row["exact"] <= 100)
                self.assertTrue(0 < row["components"]["price"] <= WEIGHTS["price"])
                self.assertTrue(0 <= row["components"]["payment"] <= WEIGHTS["payment"])
        cheaper = financial.policy_components(WEIGHTS, lowest_gross_paise=100, gross_paise=100, on_time_pct=90,
                                              delivery_days=5, payment_days=30, max_delivery_days=MAX_DAYS)
        dearer = financial.policy_components(WEIGHTS, lowest_gross_paise=100, gross_paise=120, on_time_pct=90,
                                             delivery_days=5, payment_days=30, max_delivery_days=MAX_DAYS)
        slower = financial.policy_components(WEIGHTS, lowest_gross_paise=100, gross_paise=100, on_time_pct=90,
                                             delivery_days=9, payment_days=30, max_delivery_days=MAX_DAYS)
        self.assertGreater(cheaper["price"], dearer["price"])
        self.assertGreater(cheaper["delivery"], slower["delivery"])
        self.assertEqual(sum(WEIGHTS.values()), 100)  # weights are points, applied once (not percentages of percentages)

    def test_run_comparison_and_tender_ranking_agree(self):
        quotes = [eligible_quote("Q1", "SUP-01", 1_321_600, 1_120_000, 10), eligible_quote("Q2", "SUP-03", 1_274_400, 1_080_000, 12)]
        decision = compare_quotes(quotes, {"id": "T", "items": []})
        ranking = rank_submissions([submission("Q1", "SUP-01", "eligible", "1", 1_321_600),
                                    submission("Q2", "SUP-03", "eligible", "1", 1_274_400, delivery=12)])
        for quote in decision["quotes"]:
            self.assertEqual(quote["score"], ranking[quote["input_id"]]["policy_score"])
            self.assertEqual(quote["rank"], ranking[quote["input_id"]]["rank"])
        self.assertTrue(all(quote["status"] == "eligible" for quote in decision["quotes"] if quote.get("rank")))

    def test_section_scores_round_half_up(self):
        self.assertEqual(financial.section_score([True] + [False] * 7), 13)   # 12.5 %
        self.assertEqual(financial.section_score([True, None, False]), 50)   # unknown checks are not counted
        self.assertIsNone(financial.section_score([None]))
        self.assertEqual(financial.mean_score([100, 100, 75, 100, 80]), 91.0)
        self.assertIsNone(financial.mean_score([100, None]))


@patch("demo_workflow.resolve_with_sie")
class EvaluationTests(unittest.TestCase):
    TENDER = {"id": "T", "items": [{"sku": "CBL-4-FRLS", "quantity": 100}], "mandatory_documents": ["quotation"]}

    def extracted(self, **line):
        values = {"product": "4 sq mm FRLS copper wire", "quantity": 100, "unit": "m", "unit_price_inr": 112, "gst_pct": 18,
                  "price_includes_gst": False}
        values.update(line)
        return {"supplier": "Deccan Copper Works", "reference": "DCW-1", "currency": "INR", "lines": [values],
                "total_inr": 13216, "delivery_days": 7, "payment_days": 30, "documents": ["quotation"], "evidence": []}

    def evaluate(self, match, extracted, tender=None, sku="CBL-4-FRLS"):
        match.return_value = {"selected": sku, "candidates": [], "reason": "match"}
        return evaluate_quote(extracted, tender or self.TENDER, MagicMock(), lambda: {}, "Q1")

    def test_authoritative_totals(self, match):
        quote = self.evaluate(match, self.extracted())
        self.assertEqual((quote["net_paise"], quote["gst_paise"], quote["gross_paise"]), (1_120_000, 201_600, 1_321_600))
        self.assertEqual(quote["net_paise"] + quote["gst_paise"], quote["gross_paise"])

    def test_zero_price_is_never_eligible(self, match):
        quote = self.evaluate(match, {**self.extracted(unit_price_inr=0), "total_inr": 0})
        self.assertIn(("zero_price", "clarify"), {(flag["code"], flag["level"]) for flag in quote["flags"]})
        self.assertIsNone(quote["gross_paise"])

    def test_fractional_pieces_need_clarification(self, match):
        tender = {"id": "T", "items": [{"sku": "LED-18", "quantity": 60}], "mandatory_documents": ["quotation"]}
        quote = self.evaluate(match, {**self.extracted(product="18W LED batten", quantity=2.5, unit="pcs", unit_price_inr=390),
                                      "total_inr": None}, tender, "LED-18")
        self.assertIn("fractional_quantity", {flag["code"] for flag in quote["flags"]})

    def test_incorrect_printed_total_keeps_both_values(self, match):
        quote = self.evaluate(match, {**self.extracted(), "total_inr": 13000})
        flag = next(flag for flag in quote["flags"] if flag["code"] == "quote_arithmetic")
        self.assertEqual((flag["evidence"]["printed_paise"], flag["evidence"]["computed_paise"]), (1_300_000, 1_321_600))
        self.assertEqual(quote["extracted"]["total_inr"], 13000)  # the supplier's stated amount is not overwritten
        self.assertEqual(flag["level"], "hold")

    def test_quantity_in_kilometres_converts_once(self, match):
        quote = self.evaluate(match, {**self.extracted(quantity=0.1, unit="km", unit_price_inr=112000)})
        self.assertEqual((quote["lines"][0]["quantity"], quote["gross_paise"]), (100.0, 1_321_600))
        self.assertNotIn("required_quantity", {flag["code"] for flag in quote["flags"]})


class ExplanationTests(unittest.TestCase):
    def test_total_described_per_unit_is_rejected(self):
        recommendation = {"total_paise": 1_321_600, "gst_paise": 201_600, "supplier": "Deccan Copper Works"}
        self.assertTrue(misstates_totals("Deccan offers ₹13,216 per metre.", recommendation))
        self.assertTrue(misstates_totals("Deccan offers INR 13216.00/m", recommendation))
        self.assertFalse(misstates_totals("Deccan's total is ₹13,216 including ₹2,016 GST.", recommendation))
        self.assertFalse(misstates_totals("Deccan quoted 112 per metre.", recommendation))


import tests.test_integration as integration  # noqa: E402  (reuses the award workflow harness without re-running it)


class AwardAmountTests(integration.FinalAwardTest):
    """Award, pricing and ERP amounts are one authoritative figure: the evaluated, finalized quotation gross."""

    def test_award_receipt_and_erp_order_use_the_approved_amount(self):
        from routes.operations import orders

        self.bid["evaluation"] = {"status": "eligible", "quotation": {"gross_paise": 1_321_600}}
        self.bid["pricing"] = {"evaluation_id": RUN_ID_FOR_AWARD, "total_paise": 1_321_600}
        response = self.review()
        self.assertEqual(response.status_code, 200)
        award, receipt = response.json["award"], response.json["receipt"]
        self.assertEqual(award["amount_paise"], 1_321_600)
        self.assertEqual(receipt["total_paise"], award["amount_paise"])
        self.assertEqual(award["net_paise"] + award["gst_paise"], award["amount_paise"])
        db = MagicMock()
        db.erp_orders.find.return_value = []
        db.demo_runs.find.return_value.sort.return_value = [{**response.json, "_id": RUN_ID_FOR_AWARD}]
        self.assertEqual([row["total_paise"] for row in orders(db)], [award["amount_paise"]])

    def test_award_refused_when_finalized_pricing_differs(self):
        self.bid["pricing"] = {"evaluation_id": RUN_ID_FOR_AWARD, "total_paise": 1_475_000}
        self.assertEqual(self.review().status_code, 409)
        self.runs.find_one_and_update.assert_not_called()

    def test_award_refused_when_pricing_belongs_to_an_older_evaluation(self):
        self.bid["pricing"] = {"evaluation_id": "old-evaluation", "total_paise": 1_321_600}
        self.assertEqual(self.review().status_code, 409)

    def test_award_refused_when_evaluated_total_differs(self):
        self.bid["evaluation"] = {"status": "eligible", "quotation": {"gross_paise": 1_274_400}}
        self.assertEqual(self.review().status_code, 409)


RUN_ID_FOR_AWARD = "b" * 32  # same run ID as the integration harness


class StageBoardTests(unittest.TestCase):
    def test_board_shows_evaluated_total_and_unknown_as_none(self):
        from server import app

        rows = [{"bid_id": "a", "tender_id": "T", "supplier_id": "SUP-01", "current_stage": 3, "bid_amount": 0,
                 "submitted_at": "2026-12-06T01", "evaluation_state": "completed",
                 "evaluation": {"status": "eligible", "quotation": {"gross_paise": 1_321_600}}},
                {"bid_id": "b", "tender_id": "T", "supplier_id": "SUP-03", "current_stage": 0, "bid_amount": 0,
                 "submitted_at": "2026-12-06T01"}]
        db = MagicMock()
        db.submissions.find.return_value = rows
        with patch("routes.submissions.get_db", return_value=db):
            columns = app.test_client().get("/tenders/T/submissions-kanban").json
        cards = {card["bid_id"]: card for column in columns.values() for card in column}
        self.assertEqual(cards["a"]["quotation_total_paise"], 1_321_600)   # not the ₹0 intake placeholder
        self.assertIsNone(cards["b"]["quotation_total_paise"])              # unknown stays unknown, not zero


if __name__ == "__main__":
    unittest.main()
