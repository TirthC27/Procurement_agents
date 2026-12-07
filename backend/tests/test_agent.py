"""Agent Mode: autonomous, idempotent, budget-gated stage progression that stops at the final human approval.

Uses a small in-memory MongoDB stand-in so conditional updates, unique idempotency keys and leases behave as they do
in MongoDB. Evaluations are written by the real `record_submission_evaluation`, so the agent reads the same
section results the evaluation engine stores.
"""
import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import agent
from demo_data import SUPPLIER_BY_ID
from procurement import rank_submissions, record_submission_evaluation
from server import app

MISSING = object()


# ------------------------------------------------------------------ in-memory MongoDB

def _get(doc, path):
    current = doc
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return MISSING
    return current


def _match(doc, query):
    for key, cond in (query or {}).items():
        if key == "$or":
            if not any(_match(doc, part) for part in cond):
                return False
            continue
        value = _get(doc, key)
        if isinstance(cond, dict) and cond and all(op.startswith("$") for op in cond):
            for op, arg in cond.items():
                if op == "$exists" and (value is not MISSING) != bool(arg):
                    return False
                if op == "$ne" and value is not MISSING and value == arg:
                    return False
                if op == "$in" and (value is MISSING or (value not in arg and not (
                        isinstance(value, list) and any(v in arg for v in value)))):
                    return False
                if op == "$lt" and (value is MISSING or not value < arg):
                    return False
                if op == "$gte" and (value is MISSING or not value >= arg):
                    return False
            continue
        if value is MISSING:
            if cond is None:
                continue
            return False
        if isinstance(value, list) and not isinstance(cond, list):
            if cond not in value:
                return False
        elif value != cond:
            return False
    return True


def _set(doc, path, value):
    parts = path.split(".")
    for part in parts[:-1]:
        doc = doc.setdefault(part, {})
    doc[parts[-1]] = value


def _unset(doc, path):
    parts = path.split(".")
    for part in parts[:-1]:
        doc = doc.get(part) or {}
    doc.pop(parts[-1], None)


def _apply(doc, update):
    for path, value in (update.get("$set") or {}).items():
        _set(doc, path, copy.deepcopy(value))
    for path in (update.get("$unset") or {}):
        _unset(doc, path)
    for path, value in (update.get("$push") or {}).items():
        current = _get(doc, path)
        _set(doc, path, (current if isinstance(current, list) else []) + [copy.deepcopy(value)])


class Result:
    def __init__(self, matched, modified=None):
        self.matched_count = matched
        self.modified_count = matched if modified is None else modified


class Cursor(list):
    def sort(self, key, direction=1):
        keys = key if isinstance(key, list) else [(key, direction)]
        for name, order in reversed(keys):
            super().sort(key=lambda row: str(_get(row, name)), reverse=order == -1)
        return self

    def limit(self, count):
        return Cursor(self[:count])


class Collection:
    def __init__(self):
        self.docs, self.unique = [], set()

    def create_index(self, keys, unique=False, **_):
        if unique and isinstance(keys, str):
            self.unique.add(keys)

    @staticmethod
    def _project(doc, projection):
        doc = copy.deepcopy(doc)
        if not projection:
            return doc
        included = {key.split(".")[0] for key, value in projection.items() if value and key != "_id"}
        if included:
            doc = {key: value for key, value in doc.items() if key in included or key == "_id"}
        for key, value in projection.items():
            if not value:
                doc.pop(key, None)
        return doc

    def insert_one(self, doc):
        doc.setdefault("_id", uuid4().hex)
        for field in self.unique:
            if field in doc and any(row.get(field) == doc[field] for row in self.docs):
                raise DuplicateKeyError(f"duplicate {field}")
        self.docs.append(copy.deepcopy(doc))

    def find(self, query=None, projection=None):
        return Cursor(self._project(row, projection) for row in self.docs if _match(row, query))

    def find_one(self, query=None, projection=None, sort=None):
        rows = self.find(query, projection)
        return rows[0] if rows else None

    def count_documents(self, query):
        return len(self.find(query))

    def update_one(self, query, update, upsert=False):
        for row in self.docs:
            if _match(row, query):
                _apply(row, update)
                return Result(1)
        return Result(0)

    def update_many(self, query, update):
        rows = [row for row in self.docs if _match(row, query)]
        for row in rows:
            _apply(row, update)
        return Result(len(rows))

    def find_one_and_update(self, query, update, return_document=ReturnDocument.BEFORE, projection=None):
        for row in self.docs:
            if _match(row, query):
                before = copy.deepcopy(row)
                _apply(row, update)
                return self._project(row if return_document == ReturnDocument.AFTER else before, projection)
        return None


class FakeDB:
    def __init__(self):
        self.collections = {}

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self.collections.setdefault(name, Collection())

    __getitem__ = __getattr__


# ------------------------------------------------------------------ fixtures

CEILING = {"amount_inr": 15000.0, "includes_gst": True}
SPEC = {"id": "TND-2026-900", "items": [{"sku": "CBL-4-FRLS", "quantity": 100}], "mandatory_documents": ["quotation"],
        "budget": {"status": "confirmed", "ceiling": CEILING}}
CHECKS = ("GST verification", "Company registration", "Supplier delivery history", "Delivery deadline", "Payment terms",
          "Quote document")


def quote(supplier_id, reference, net_unit_paise, delivery=10, payment=30, flags=(), status="eligible", failed_checks=()):
    net = net_unit_paise * 100
    gst = net * 18 // 100
    return {"input_id": "Q1", "language": "en", "supplier": SUPPLIER_BY_ID[supplier_id], "flags": list(flags),
            "extracted": {"reference": reference, "supplier": SUPPLIER_BY_ID[supplier_id]["name"],
                          "delivery_days": delivery, "payment_days": payment, "charges": []},
            "lines": [{"sku": "CBL-4-FRLS", "quantity": 100.0, "unit": "m", "net_unit_paise": net_unit_paise,
                       "net_paise": net, "gst_paise": gst, "gross_paise": net + gst}],
            "checks": [{"rule": rule, "passed": rule not in failed_checks, "observed": None, "required": None} for rule in CHECKS],
            "gross_paise": net + gst, "net_paise": net, "gst_paise": gst, "status": status}


DECCAN = lambda: quote("SUP-01", "Q-DECCAN-001", 11200, delivery=10)
KONKAN = lambda: quote("SUP-03", "Q-KONKAN-001", 12500, delivery=12)
KONKAN_NEG = lambda: quote("SUP-03", "Q-KONKAN-001-NEG1", 10800, delivery=12)
NARMADA = lambda: quote("SUP-04", "Q-NARMADA-001", 8500, delivery=25, status="held", failed_checks=("Supplier delivery history", "Delivery deadline"),
                        flags=[{"code": "incompatible_substitution", "level": "hold", "message": "Ordinary PVC wire is not FRLS."},
                               {"code": "delivery_deadline", "level": "hold", "message": "Delivery exceeds 14 days."}])


class AgentTestCase(unittest.TestCase):
    def setUp(self):
        agent._indexes.clear()
        self.db = FakeDB()
        self.clock = datetime(2026, 5, 1, tzinfo=timezone.utc)
        self.db.tenders.insert_one({"_id": "t1", "tender_id": "TND-2026-900", "title": "FRLS wire", "stage": "live", "amount": 15000,
                                    "items": SPEC["items"], "budget_ceiling": CEILING, "procurement_mode": "agent",
                                    "attachments": [], "intelligence_documents": []})
        for module in ("routes.submissions", "routes.tenders", "routes.demo"):
            patcher = patch(f"{module}.get_db", return_value=self.db)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = app.test_client()

    def submit(self, supplier_id, evaluated, revision_of=None, minutes=0):
        bid_id = f"bid-{uuid4().hex[:8]}"
        run_id = uuid4().hex
        record = {"bid_id": bid_id, "tender_id": "TND-2026-900", "supplier_id": supplier_id,
                  "bidder_name": SUPPLIER_BY_ID[supplier_id]["name"], "current_stage": 0, "stage_history": [],
                  "attachments": [{"file_name": "q.pdf"}] if not revision_of else [],
                  "submitted_at": (self.clock + timedelta(minutes=minutes)).isoformat(),
                  "evaluation_run_id": run_id, "evaluation_state": "running"}
        if revision_of:
            record.update(revision_of=revision_of, revision_root=revision_of, revision_number=1)
        self.db.submissions.insert_one(record)
        self.evaluate(bid_id, run_id, supplier_id, evaluated)
        return bid_id

    def evaluate(self, bid_id, run_id, supplier_id, evaluated):
        evaluated.update(input_id="Q1")
        decision = {"status": "ready_for_approval" if evaluated["status"] == "eligible" else evaluated["status"],
                    "quotes": [evaluated], "failed_inputs": [],
                    "recommendation": {"input_id": "Q1", "supplier_id": supplier_id, "total_paise": evaluated["gross_paise"],
                                       "quotation_net_paise": evaluated["net_paise"], "gst_paise": evaluated["gst_paise"],
                                       "quote_reference": evaluated["extracted"]["reference"]} if evaluated["status"] == "eligible" else None}
        run = {"_id": run_id, "state": "completed", "submission": bid_id, "linked_tender": "TND-2026-900", "supplier_id": supplier_id,
               "tender_spec": SPEC, "tender_snapshot": [], "submission_attachments": [{"file_name": "q.pdf"}], "decision": decision}
        self.db.demo_runs.insert_one(copy.deepcopy(run))
        self.db.submissions.update_one({"bid_id": bid_id}, {"$set": {"evaluation_run_id": run_id, "evaluation_state": "running"}})
        record_submission_evaluation(self.db, run)

    def sub(self, bid_id):
        return self.db.submissions.find_one({"bid_id": bid_id})

    def events(self, kind=None, bid_id=None):
        return [row for row in agent.timeline(self.db, "TND-2026-900") if (kind is None or row["type"] == kind)
                and (bid_id is None or row["bid_id"] == bid_id)]

    def tick(self):
        return agent.run_tender(self.db, "TND-2026-900")


class AutonomousProgressionTest(AgentTestCase):
    def test_eligible_quotation_completes_every_stage_and_stops_before_award(self):
        deccan = self.submit("SUP-01", DECCAN())
        self.assertEqual(self.tick(), "awaiting_final_approval")
        sub = self.sub(deccan)
        self.assertEqual(sub["current_stage"], 5)
        self.assertEqual([(row["from"], row["to"], row["by"]) for row in sub["stage_history"]],
                         [(0, 3, agent.AGENT), (3, 4, agent.AGENT), (4, 5, agent.AGENT)])
        self.assertEqual((sub["pricing"]["total_paise"], sub["pricing"]["actor_type"], sub["pricing"]["commits_funds"]),
                         (1_321_600, "agent", False))
        kinds = [row["type"] for row in self.events(bid_id=deccan) if row["actor_type"] == "agent"]
        self.assertEqual(kinds, ["validation_completed", "rfi_completed", "technical_completed", "financial_completed",
                                 "pricing_finalized", "final_review_completed", "awaiting_final_approval"])
        awaiting = self.events("awaiting_final_approval")
        self.assertEqual(len(awaiting), 1)
        self.assertEqual(awaiting[0]["evidence"]["recommendation"]["total_paise"], 1_321_600)
        # No award, receipt, simulated purchase order or stage 6.
        tender = self.db.tenders.find_one({"tender_id": "TND-2026-900"})
        self.assertNotIn("award", tender)
        self.assertEqual(tender["agent"]["state"], "awaiting_final_approval")
        self.assertFalse(any(run.get("receipt") or run.get("review") for run in self.db.demo_runs.find({})))
        self.assertNotIn("award", sub)

    def test_repeated_and_resumed_ticks_change_nothing(self):
        deccan = self.submit("SUP-01", DECCAN())
        self.tick()
        before = (copy.deepcopy(self.sub(deccan)), len(self.events()))
        for _ in range(3):
            self.tick()
        self.assertEqual((self.sub(deccan), len(self.events())), before)

    def test_held_quotation_does_not_progress(self):
        narmada = self.submit("SUP-04", NARMADA())
        self.assertEqual(self.tick(), "no_eligible_quotation")
        sub = self.sub(narmada)
        self.assertEqual((sub["current_stage"], sub.get("pricing"), sub["stage_history"]), (0, None, []))
        held = self.events("quotation_held", narmada)
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0]["result"], "held")
        self.assertIn("On-time delivery at least 75% (history 58%)", held[0]["reasons"])
        failing = {gate["stage"] for gate in held[0]["evidence"]["gates"] if not gate["passed"]}
        self.assertEqual(failing, {"rfi", "technical", "final_review"})
        self.assertEqual(sub["agent"]["state"], "held")

    def test_provider_pending_quotation_waits(self):
        pending = quote("SUP-01", "Q-DECCAN-001", 11200, status="awaiting_provider",
                        flags=[{"code": "provider", "level": "provider", "message": "SIE timed out."}])
        bid = self.submit("SUP-01", pending)
        self.tick()
        self.assertEqual(self.sub(bid)["current_stage"], 0)
        self.assertEqual(self.events("provider_pending", bid)[0]["result"], "provider_pending")

    def test_running_evaluation_blocks_the_final_approval_state(self):
        self.submit("SUP-01", DECCAN())
        self.db.submissions.insert_one({"bid_id": "bid-run", "tender_id": "TND-2026-900", "supplier_id": "SUP-03",
                                        "current_stage": 0, "evaluation_state": "running", "submitted_at": "2026-05-02"})
        self.assertEqual(self.tick(), "evaluating")
        self.assertEqual(self.events("awaiting_final_approval"), [])

    def test_unresolved_budget_pauses_progression(self):
        deccan = self.submit("SUP-01", DECCAN())
        paused = {"status": "unresolved", "ceiling": None, "reason": "The tender document states a mandatory ceiling."}
        with patch("procurement.tender_budget", return_value=paused):
            self.assertEqual(self.tick(), "paused_budget")
            self.tick()
        self.assertEqual(self.sub(deccan)["current_stage"], 0)
        self.assertEqual(len(self.events("budget_paused")), 1)
        self.assertEqual(self.tick(), "awaiting_final_approval")  # resumes once the ceiling is confirmed

    def test_resolved_budget_triggers_one_reevaluation(self):
        unresolved = quote("SUP-01", "Q-DECCAN-001", 11200, status="needs_clarification",
                           flags=[{"code": "budget_ceiling_unresolved", "level": "clarify", "message": "Confirm the ceiling."}])
        bid = self.submit("SUP-01", unresolved)
        with patch("routes.demo.start_submission_evaluation") as start:
            with app.app_context():
                self.tick()
                self.tick()
        start.assert_called_once_with(self.db, bid)
        self.assertEqual(len(self.events("reevaluation_requested", bid)), 1)

    def test_tightened_ceiling_invalidates_prepared_pricing(self):
        deccan = self.submit("SUP-01", DECCAN())
        self.tick()
        self.db.tenders.update_one({"tender_id": "TND-2026-900"}, {"$set": {"budget_ceiling": {"amount_inr": 13000.0, "includes_gst": True}}})
        self.tick()
        sub = self.sub(deccan)
        self.assertEqual((sub["current_stage"], sub.get("pricing")), (2, None))
        self.assertEqual(sub["pricing_history"][0]["total_paise"], 1_321_600)  # archived, not destroyed
        self.assertEqual(len(self.events("preparation_invalidated", deccan)), 1)
        self.assertEqual(self.db.tenders.find_one({"tender_id": "TND-2026-900"})["agent"]["state"], "no_eligible_quotation")


class NegotiatedRevisionTest(AgentTestCase):
    def test_revision_supersedes_original_and_updates_ranking(self):
        deccan = self.submit("SUP-01", DECCAN())
        narmada = self.submit("SUP-04", NARMADA(), minutes=1)
        konkan = self.submit("SUP-03", KONKAN(), minutes=2)
        self.tick()
        self.assertEqual((self.sub(deccan)["current_stage"], self.sub(konkan)["current_stage"],
                          self.sub(narmada)["current_stage"]), (5, 5, 0))
        konkan_pricing = self.sub(konkan)["pricing"]["pricing_id"]
        revision = self.submit("SUP-03", KONKAN_NEG(), revision_of=konkan, minutes=10)
        self.assertEqual(self.tick(), "awaiting_final_approval")
        original = self.sub(konkan)
        self.assertEqual((original["current_stage"], original.get("pricing")), (2, None))
        self.assertEqual(original["pricing_history"][0]["pricing_id"], konkan_pricing)
        self.assertEqual(original["evaluation"]["quotation"]["gross_paise"], 1_475_000)  # original quotation preserved
        self.assertEqual((self.sub(revision)["current_stage"], self.sub(revision)["pricing"]["total_paise"]), (5, 1_274_400))
        from procurement import tender_budget
        budget = tender_budget(self.db, self.db.tenders.find_one({"tender_id": "TND-2026-900"}))
        self.assertEqual((budget["status"], budget["ceiling"]), ("confirmed", CEILING))
        ranking = rank_submissions(list(self.db.submissions.find({})), budget)
        self.assertEqual({bid: row["policy_score"] for bid, row in ranking.items()}, {deccan: 88.75, revision: 87.53})
        state = self.db.tenders.find_one({"tender_id": "TND-2026-900"})["agent"]
        self.assertEqual((state["recommendation"]["submission_id"], state["recommendation"]["policy_score"]), (deccan, 88.75))
        self.assertEqual([(row["supplier_name"], row["policy_score"]) for row in state["ranking"]],
                         [("Deccan Copper Works", 88.75), ("Konkan Industrial Supply", 87.53)])
        self.assertEqual(len(self.events("awaiting_final_approval")), 2)  # one per distinct recommendation state

    def test_award_of_superseded_version_is_refused(self):
        from routes.demo import award_checks
        konkan = self.submit("SUP-03", KONKAN())
        self.tick()
        self.submit("SUP-03", KONKAN_NEG(), revision_of=konkan, minutes=10)
        self.tick()
        run = self.db.demo_runs.find_one({"submission": konkan})
        with self.assertRaisesRegex(ValueError, "newer|pricing|final review"):
            award_checks(self.db, run)


class HumanApprovalAndModeTest(AgentTestCase):
    def test_final_human_approval_creates_the_purchase_order(self):
        deccan = self.submit("SUP-01", DECCAN())
        self.tick()
        run_id = self.sub(deccan)["evaluation_run_id"]
        with patch("routes.demo.guarded_notice", return_value={"status": "dispatched"}):
            response = self.client.post(f"/demo-api/runs/{run_id}/review",
                                        json={"action": "approve", "confirmed": True, "reviewer": "Human reviewer"})
        self.assertEqual(response.status_code, 200, response.json)
        tender = self.db.tenders.find_one({"tender_id": "TND-2026-900"})
        self.assertEqual((tender["award"]["amount_paise"], tender["award"]["reviewer"]), (1_321_600, "Human reviewer"))
        self.assertEqual(response.json["receipt"]["total_paise"], 1_321_600)
        self.assertEqual(self.sub(deccan)["current_stage"], 6)
        approved = self.events("final_award_approved")
        self.assertEqual((approved[0]["actor_type"], approved[0]["actor"]), ("human", "Human reviewer"))
        self.assertEqual(self.tick(), "awarded")  # the agent leaves an awarded tender alone
        self.assertEqual(self.sub(deccan)["current_stage"], 6)
        self.assertEqual(self.client.put("/tenders/TND-2026-900/procurement-mode",
                                         json={"mode": "manual", "actor": "R"}).status_code, 409)

    def test_award_before_agent_preparation_is_refused_in_agent_mode(self):
        from routes.demo import award_checks
        deccan = self.submit("SUP-01", DECCAN())
        run = self.db.demo_runs.find_one({"submission": deccan})
        with self.assertRaisesRegex(ValueError, "Agent Mode"):
            award_checks(self.db, run)

    def test_manual_controls_are_refused_in_agent_mode_and_work_in_manual_mode(self):
        deccan = self.submit("SUP-01", DECCAN())
        self.assertEqual(self.client.post(f"/submissions/{deccan}/update_stage", json={"reviewer": "R"}).status_code, 409)
        self.assertEqual(self.client.post(f"/submissions/{deccan}/pricing", json={"reviewer": "R"}).status_code, 409)
        response = self.client.put("/tenders/TND-2026-900/procurement-mode", json={"mode": "manual", "actor": "R"})
        self.assertEqual(response.json["procurement_mode"], "manual")
        self.assertEqual(self.tick(), "manual")
        self.assertEqual(self.sub(deccan)["current_stage"], 0)  # the agent does nothing in Manual Mode
        self.assertEqual(self.client.post(f"/submissions/{deccan}/update_stage", json={"reviewer": "R"}).status_code, 200)
        self.assertEqual(self.sub(deccan)["stage_history"][-1]["by"], "R")
        human = self.events("stage_approved", deccan)[0]
        self.assertEqual((human["actor_type"], human["actor"]), ("human", "R"))

    def test_switching_back_to_agent_mode_resumes_without_repeating_work(self):
        deccan = self.submit("SUP-01", DECCAN())
        self.client.put("/tenders/TND-2026-900/procurement-mode", json={"mode": "manual", "actor": "R"})
        self.client.post(f"/submissions/{deccan}/update_stage", json={"reviewer": "R"})   # human: 0 -> 3
        self.client.put("/tenders/TND-2026-900/procurement-mode", json={"mode": "agent", "actor": "R"})
        self.tick()
        sub = self.sub(deccan)
        self.assertEqual([row["by"] for row in sub["stage_history"]], ["R", agent.AGENT, agent.AGENT])
        self.assertEqual(self.events("rfi_completed", deccan), [])     # the human's RFI approval is not redone
        modes = self.db.tenders.find_one({"tender_id": "TND-2026-900"})["mode_history"]
        self.assertEqual([row["to"] for row in modes], ["manual", "agent"])

    def test_mode_persistence_defaults_and_refusals(self):
        response = self.client.post("/tenders", json={"title": "New", "stage": "draft"})
        created = self.db.tenders.find_one({"tender_id": response.json["tender_id"]})
        self.assertEqual(created["procurement_mode"], "agent")                 # new tenders default to Agent Mode
        self.db.tenders.insert_one({"tender_id": "TND-OLD", "title": "Old", "stage": "live"})
        self.assertEqual(self.client.get("/tenders/TND-OLD").json["procurement_mode"], "manual")  # existing tenders
        self.assertEqual(self.client.put("/tenders/TND-OLD/procurement-mode", json={"mode": "x", "actor": "R"}).status_code, 400)
        self.assertEqual(self.client.put("/tenders/TND-OLD/procurement-mode", json={"mode": "agent"}).status_code, 400)
        self.db.tenders.update_one({"tender_id": "TND-OLD"}, {"$set": {"award": {"award_id": "A"}}})
        self.assertEqual(self.client.put("/tenders/TND-OLD/procurement-mode", json={"mode": "agent", "actor": "R"}).status_code, 409)
        self.assertEqual(self.client.put("/tenders/TND-2026-900", json={"procurement_mode": "manual"}).status_code, 400)

    def test_activity_endpoint_distinguishes_agent_and_human_actions(self):
        deccan = self.submit("SUP-01", DECCAN())
        self.tick()
        body = self.client.get("/tenders/TND-2026-900/activity").json
        self.assertEqual(body["agent"]["state"], "awaiting_final_approval")
        actors = {row["type"]: row["actor_type"] for row in body["events"]}
        self.assertEqual((actors["evaluation_completed"], actors["rfi_completed"]), ("system", "agent"))
        self.assertTrue(all(row["at"] for row in body["events"]))
        self.assertEqual(body["events"][-1]["type"], "awaiting_final_approval")
        self.assertTrue(any(row["bid_id"] == deccan for row in body["events"]))


class ConcurrencyTest(AgentTestCase):
    def test_lease_held_by_another_worker_blocks_the_pass(self):
        deccan = self.submit("SUP-01", DECCAN())
        self.db.tenders.update_one({"tender_id": "TND-2026-900"}, {"$set": {"agent_lease": {
            "owner": "other", "until": datetime.now(timezone.utc) + timedelta(seconds=60)}}})
        self.assertIsNone(self.tick())
        self.assertEqual(self.sub(deccan)["current_stage"], 0)
        self.db.tenders.update_one({"tender_id": "TND-2026-900"}, {"$set": {"agent_lease.until": datetime.now(timezone.utc) - timedelta(seconds=1)}})
        self.assertEqual(self.tick(), "awaiting_final_approval")  # an expired lease (crashed worker) is taken over
        self.assertNotIn("agent_lease", self.db.tenders.find_one({"tender_id": "TND-2026-900"}))

    def test_stage_move_is_conditional_on_the_state_it_was_derived_from(self):
        deccan = self.submit("SUP-01", DECCAN())
        stale = self.sub(deccan)
        self.db.submissions.update_one({"bid_id": deccan}, {"$set": {"current_stage": 3}})
        self.assertIsNone(agent._move(self.db, stale, 3, "agent: RFI completed", stale["evaluation"]["evaluation_id"]))
        self.assertIsNone(agent._move(self.db, self.sub(deccan), 4, "x", "other-evaluation"))

    def test_supervisor_is_disabled_under_the_test_runner(self):
        self.assertFalse(agent.supervisor_enabled())


if __name__ == "__main__":
    unittest.main()
