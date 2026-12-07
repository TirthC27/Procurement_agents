"""Four specialized procurement agents: independent execution, real concurrency, dependencies, reuse and gates.

Model calls are replaced by local stubs (clearly mocks): `resolve_with_sie` and the tender-clause review sleep to stand
in for network latency so that overlap can be measured with real thread timestamps.
"""
import copy
import time
import unittest
from unittest.mock import MagicMock, patch

import procurement_agents as pa
from agent import stage_gates
from demo_workflow import compare_quotes, evaluate_quote

TENDER = {"id": "TND-AG", "items": [{"sku": "CBL-4-FRLS", "quantity": 100}], "mandatory_documents": ["quotation"],
          "budget": {"status": "confirmed", "ceiling": {"amount_inr": 15000, "includes_gst": True}}}


def extracted(supplier="Konkan Industrial Supply", price=125, product="4 sq mm FRLS copper wire", includes=False,
              delivery=12, payment=30, total=14750, quantity=100):
    return {"supplier": supplier, "reference": "Q-KONKAN-001", "currency": "INR",
            "lines": [{"product": product, "quantity": quantity, "unit": "m", "unit_price_inr": price, "gst_pct": 18,
                       "price_includes_gst": includes}],
            "total_inr": total, "delivery_days": delivery, "payment_days": payment, "documents": ["quotation"],
            "evidence": [], "charges": [], "freight_included": True}


def matcher(delay=0.0, calls=None):
    def resolve(text, *_):
        if calls is not None:
            calls.append(text)
        time.sleep(delay)
        sku = "CBL-4-FRLS" if "4" in text else None
        return {"query": text, "selected": sku, "reason": "match" if sku else "no match",
                "candidates": [{"sku": "CBL-4-FRLS", "embedding_cosine": 0.81, "rerank_score": 0.93}], "margin": 0.4}
    return resolve


class MemoryStore:
    def __init__(self):
        self.rows = {}

    def get(self, agent, input_hash):
        return copy.deepcopy(self.rows.get(f"{agent}:{input_hash}"))

    def put(self, agent, input_hash, result):
        self.rows.setdefault(f"{agent}:{input_hash}", {"result": copy.deepcopy(result), "source_run": "run-1",
                                                     "created_at": "t"})


def review(delay=0.0, calls=None):
    def run():
        if calls is not None:
            calls.append(1)
        time.sleep(delay)
        return {"findings": [], "coverage": "partial", "needs_review": False, "reviewer": {"model": "stub-reasoner"}}
    return run


def run_quote(values, *, store=None, execution=None, delay=0.0, review_delay=0.0, tender=TENDER, submission=None,
              snapshot=("doc-1",), calls=None, review_calls=None, quotation_id="run-1:Q1"):
    context = {"store": store, "execution": execution, "quotation_id": quotation_id, "submission": submission,
               "tender_review": review(review_delay, review_calls),
               "review_key": {"snapshot": list(snapshot), "fingerprint": "file-sha", "delivery_days": values["delivery_days"]}}
    with patch("demo_workflow.resolve_with_sie", side_effect=matcher(delay, calls)):
        quote = evaluate_quote(values, tender, MagicMock(), lambda: {}, "Q1", agent_context=context)
    quote["input_id"] = "Q1"
    return quote


def agents(quote):
    return {row["agent"]: row for row in quote["agents"]["agents"]}


class IndividualAgentTest(unittest.TestCase):
    def setUp(self):
        self.data = pa.build_context(extracted(), TENDER, quotation_id="q1")["data"]

    def test_supplier_validation_is_independently_callable_and_reports_similarity_not_probability(self):
        result = pa.run_supplier_validation(self.data)
        self.assertEqual(result["output"]["supplier_id"], "SUP-03")
        match = result["output"]["identity_match"]
        self.assertEqual((match["score_type"], match["is_probability"]), ("string_similarity", False))
        self.assertEqual(pa._decision(result["flags"]), "passed")
        self.assertTrue(any("full GSTIN verification is not claimed" in text or "No GSTIN" in text for text in result["findings"]))

    def test_supplier_validation_detects_a_conflicting_printed_code(self):
        data = pa.build_context({**extracted(), "supplier": "Konkan Industrial Supply | SUP-01"}, TENDER)["data"]
        result = pa.run_supplier_validation(data)
        self.assertIn("supplier_code", {flag["code"] for flag in result["flags"]})
        self.assertEqual(pa._decision(result["flags"]), "held")

    def test_supplier_validation_holds_a_quotation_from_another_supplier_than_the_bidder(self):
        data = pa.build_context(extracted(), TENDER, submission={"bid_id": "b1", "supplier_id": "SUP-01"})["data"]
        result = pa.run_supplier_validation(data)
        self.assertEqual([flag["code"] for flag in result["flags"]], ["supplier_identity"])

    def test_rfi_holds_the_cheapest_supplier_with_poor_delivery_history(self):
        data = pa.build_context(extracted(supplier="Narmada Budget Materials", price=85, total=10030), TENDER)["data"]
        validation = pa.run_supplier_validation(data)
        result = pa.run_rfi(data, validation)
        flag = next(flag for flag in result["flags"] if flag["code"] == "historical_delivery")
        self.assertEqual((flag["level"], flag["evidence"]), ("hold", {"actual_pct": 58, "minimum_pct": 75}))

    def test_supervised_alternative_sizes_set_the_technical_decision(self):
        # Defect found in the live E2E run: the line-level hold was applied but the Technical decision said "passed".
        quote = run_quote(extracted(product="100 metre 4 or 6 sq mm FRLS copper wire"))
        rows = agents(quote)
        self.assertEqual(rows["technical"]["decision"], "clarification")
        self.assertIn("product_ambiguity", [flag["code"] for flag in rows["technical"]["deferred_flags"]])
        self.assertEqual(rows["financial"]["decision"], "passed")
        missing_price = run_quote({**extracted(), "lines": [{**extracted()["lines"][0], "unit_price_inr": None}]})
        self.assertEqual(agents(missing_price)["financial"]["decision"], "clarification")
        self.assertEqual(agents(missing_price)["technical"]["decision"], "passed")

    def test_technical_requests_clarification_for_alternative_sizes(self):
        data = pa.build_context(extracted(product="100 metre 4 or 6 sq mm FRLS copper wire"), TENDER)["data"]
        with patch("demo_workflow.resolve_with_sie", side_effect=matcher()):
            result = pa.run_technical(data, MagicMock(), lambda: {})
        self.assertTrue(result["output"]["lines"][0]["alternative_spec"])
        self.assertIsNone(result["output"]["lines"][0]["selected"])

    def test_financial_phases_use_the_shared_engine(self):
        phase_a = pa.run_financial_independent(self.data)
        self.assertEqual(phase_a["output"]["lines"][0]["missing"], [])
        phase_b = pa.run_financial_dependent(self.data, phase_a, [(1, "CBL-4-FRLS")])
        out = phase_b["output"]
        self.assertEqual((out["net_paise"], out["gst_paise"], out["gross_paise"]), (1250000, 225000, 1475000))
        self.assertEqual(out["budget_check"]["status"], "within")


class SupervisorTest(unittest.TestCase):
    def test_konkan_quote_is_eligible_with_four_passed_agents(self):
        quote = run_quote(extracted())
        rows = agents(quote)
        self.assertEqual(list(rows), list(pa.ORDER))
        self.assertTrue(all(row["decision"] == "passed" and row["status"] == "completed" for row in rows.values()))
        self.assertEqual(quote["gross_paise"], 1475000)
        self.assertEqual(compare_quotes([quote], TENDER)["status"], "ready_for_approval")
        for row in rows.values():
            self.assertEqual(row["quotation_id"], "run-1:Q1")
            self.assertTrue(row["started_at"] <= row["finished_at"])

    def test_independent_agents_overlap_in_real_time(self):
        quote = run_quote(extracted(), delay=0.35, review_delay=0.35)
        execution = quote["agents"]["execution"]
        self.assertEqual(execution["mode"], "parallel")
        self.assertGreaterEqual(execution["peak_concurrency"], 2)
        self.assertGreater(execution["overlap_ms"], 250)
        self.assertLess(execution["wall_ms"], 650)
        serial = run_quote(extracted(), delay=0.35, review_delay=0.35, execution="serial")
        self.assertEqual(serial["agents"]["execution"]["mode"], "serial")
        self.assertGreaterEqual(serial["agents"]["execution"]["wall_ms"], 690)
        self.assertEqual(serial["agents"]["execution"]["overlap_ms"], 0)
        self.assertEqual([flag["code"] for flag in serial["flags"]], [flag["code"] for flag in quote["flags"]])
        self.assertEqual(serial["gross_paise"], quote["gross_paise"])

    def test_financial_dependent_phase_starts_after_technical(self):
        quote = run_quote(extracted(), delay=0.2)
        timeline = {(row["agent"], row["phase"]): row for row in quote["agents"]["execution"]["timeline"]}
        self.assertGreaterEqual(timeline[("financial", "dependent")]["start_ms"], timeline[("technical", "main")]["end_ms"])
        validation_end = timeline[("supplier_validation", "main")]["end_ms"]
        for name in ("rfi", "technical", "financial"):
            self.assertGreaterEqual(timeline[(name, "main")]["start_ms"], validation_end)

    def test_conflicting_agent_decisions_hold_the_quote_despite_lowest_price(self):
        quote = run_quote(extracted(supplier="Narmada Budget Materials", price=85, total=10030))
        rows = agents(quote)
        self.assertEqual((rows["rfi"]["decision"], rows["financial"]["decision"]), ("held", "passed"))
        self.assertEqual(compare_quotes([quote], TENDER)["status"], "held")

    def test_over_budget_quote_is_held_by_the_financial_agent(self):
        quote = run_quote(extracted(price=180, includes=True, total=18000))
        rows = agents(quote)
        self.assertEqual(rows["financial"]["decision"], "held")
        self.assertIn("budget_ceiling", {flag["code"] for flag in quote["flags"]})
        self.assertEqual(quote["gross_paise"], 1800000)

    def test_agent_failure_is_raised_after_every_agent_finished(self):
        def failing(*_):
            from demo_models import ProviderFailure
            raise ProviderFailure("Superlinked SIE", "rate_limited", "SIE returned HTTP 429.")
        calls = []
        context = {"tender_review": review(0.1, calls), "review_key": {"snapshot": ["d"]}}
        from demo_models import ProviderFailure
        with patch("demo_workflow.resolve_with_sie", side_effect=failing), self.assertRaises(ProviderFailure):
            evaluate_quote(extracted(), TENDER, MagicMock(), lambda: {}, "Q1", agent_context=context)
        self.assertEqual(calls, [1])


class ReuseTest(unittest.TestCase):
    def test_price_only_revision_reruns_only_the_financial_agent(self):
        store = MemoryStore()
        technical, reviews = [], []
        run_quote(extracted(), store=store, calls=technical, review_calls=reviews)
        revised = run_quote({**extracted(price=108, total=None), "reference": "Q-KONKAN-001-NEG1"}, store=store,
                            calls=technical, review_calls=reviews, quotation_id="run-2:Q1")
        rows = agents(revised)
        self.assertEqual({name: row["reused"] for name, row in rows.items()},
                         {"supplier_validation": True, "rfi": True, "technical": True, "financial": False})
        self.assertEqual((len(technical), len(reviews)), (1, 1))
        self.assertEqual((revised["net_paise"], revised["gst_paise"], revised["gross_paise"]), (1080000, 194400, 1274400))
        self.assertTrue(all(row["quotation_id"] == "run-2:Q1" for row in rows.values()))
        self.assertEqual(revised["agents"]["execution"]["executed"], ["financial"])

    def test_specification_change_reruns_technical(self):
        store = MemoryStore()
        calls = []
        run_quote(extracted(), store=store, calls=calls)
        changed = run_quote(extracted(product="4 sq mm FRLS copper cable, 1100 V"), store=store, calls=calls)
        self.assertFalse(agents(changed)["technical"]["reused"])
        self.assertEqual(len(calls), 2)

    def test_supplier_change_invalidates_supplier_dependent_results(self):
        store = MemoryStore()
        run_quote(extracted(), store=store)
        other = run_quote(extracted(supplier="Deccan Copper Works"), store=store)
        rows = agents(other)
        self.assertFalse(rows["supplier_validation"]["reused"])
        self.assertFalse(rows["rfi"]["reused"])
        self.assertTrue(rows["technical"]["reused"])

    def test_tender_document_change_invalidates_the_rfi_review(self):
        store = MemoryStore()
        reviews = []
        run_quote(extracted(), store=store, review_calls=reviews)
        changed = run_quote(extracted(), store=store, review_calls=reviews, snapshot=("doc-2",))
        self.assertFalse(agents(changed)["rfi"]["reused"])
        self.assertEqual(len(reviews), 2)

    def test_budget_change_recomputes_financial_eligibility(self):
        store = MemoryStore()
        run_quote(extracted(), store=store)
        tight = {**TENDER, "budget": {"status": "confirmed", "ceiling": {"amount_inr": 14000, "includes_gst": True}}}
        quote = run_quote(extracted(), store=store, tender=tight)
        rows = agents(quote)
        self.assertEqual(rows["financial"]["decision"], "held")
        self.assertTrue(rows["technical"]["reused"])

    def test_provider_pending_results_are_never_stored(self):
        store = MemoryStore()
        context = {"store": store, "tender_review": lambda: {"findings": [], "coverage": "unavailable", "needs_review": True,
                                                           "provider_failure": {"message": "429", "temporary": True}},
                   "review_key": {"snapshot": ["d"]}}
        with patch("demo_workflow.resolve_with_sie", side_effect=matcher()):
            quote = evaluate_quote(extracted(), TENDER, MagicMock(), lambda: {}, "Q1", agent_context=context)
        self.assertIn("tender_review_unavailable", {flag["code"] for flag in quote["flags"]})
        self.assertEqual(agents(quote)["rfi"]["decision"], "provider_pending")
        self.assertFalse(any(key.startswith("rfi:") for key in store.rows))
        self.assertTrue(any(key.startswith("technical:") for key in store.rows))


class GateTest(unittest.TestCase):
    def evaluation(self, rows, quotation_id="run-1:Q1"):
        checks = lambda: [{"check": "x", "passed": True}]
        return {"submission_id": "b", "supplier_id": "SUP-03", "current_stage": 2, "evaluation": {
            "evaluation_id": "run-1", "status": "eligible", "flags": [],
            "verification": {"items": checks()}, "eligibility": {"items": [{"requirement": "x", "met": True}]},
            "technical": {"score": 100, "skus": [], "checklist": []},
            "financial": {"score": 100, "checklist": []}, "legal": {"items": [{"requirement": "x", "met": True}]},
            "quotation": {"quotation_id": quotation_id, "gross_paise": 1475000, "delivery_days": 12, "payment_days": 30},
            "agents": {"agents": rows}}}

    def rows(self, **override):
        rows = [{"agent": name, "label": pa.AGENTS[name]["label"], "status": "completed", "decision": "passed",
                 "quotation_id": "run-1:Q1", "flags": []} for name in pa.ORDER]
        for row in rows:
            row.update(override.get(row["agent"], {}))
        return rows

    def gates(self, sub):
        return {gate["stage"]: gate for gate in stage_gates(sub, {"status": "none"}, [], {"active": True})}

    def test_all_agents_passed_opens_every_gate(self):
        gates = self.gates(self.evaluation(self.rows()))
        self.assertTrue(all(gate["passed"] for gate in gates.values()), {k: g["reasons"] for k, g in gates.items()})
        self.assertEqual(gates["technical"]["evidence"]["agent"]["agent"], "technical")

    def test_missing_failed_or_stale_agent_blocks_its_stage(self):
        missing = [row for row in self.rows() if row["agent"] != "rfi"]
        self.assertFalse(self.gates(self.evaluation(missing))["rfi"]["passed"])
        stale = self.rows(technical={"quotation_id": "run-0:Q1"})
        gate = self.gates(self.evaluation(stale))["technical"]
        self.assertFalse(gate["passed"])
        self.assertTrue(any("stale" in reason for reason in gate["reasons"]))
        clarifying = self.rows(financial={"decision": "clarification",
                                          "flags": [{"code": "commercial_terms", "level": "clarify", "message": "Confirm"}]})
        self.assertFalse(self.gates(self.evaluation(clarifying))["financial"]["passed"])


if __name__ == "__main__":
    unittest.main()
