"""Multi-turn conversation benchmark for the single conversational agent (voice_agent).

Each scenario is a goal-driven simulated supplier that *reacts to the buyer's actual words* (topic and figures) rather
than a fixed script: it has an opening price, a floor, a GST basis, delivery/payment terms and behaviours (talks about
delivery first, rejects counteroffers, corrects a figure, asks the buyer's target, changes the GST basis, declines to
negotiate, speaks informally). The buyer side is the real agent code path (model call, grounding, financial checks,
repair, deterministic fallback) without Guard and TTS, which are model-independent and measured in the browser runs.
The historical Deccan human session is replayed as written (transcript replay, labelled as such).

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/elevenlabs-voice-final/run_agent_conversations.py \
        [--models sie:deepseek-ai/DeepSeek-V4.1-Flash-1017,sie:zai-org/GLM-5.4] [--scenarios S1,S2] [--out file.json]
"""
import argparse
import json
import re
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from time import perf_counter

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")
import negotiation_intelligence as ni  # noqa: E402
import voice_agent as va  # noqa: E402
import voice_negotiation as vn  # noqa: E402
from demo_data import SUPPLIER_BY_ID  # noqa: E402
from demo_models import DemoModels, ModelFailure  # noqa: E402

FIXTURES = BACKEND / "tests" / "fixtures"
FAILED = json.loads((FIXTURES / "deccan_failed_session_2026-12-06.json").read_text(encoding="utf-8"))
PAGES = json.loads((FIXTURES / "master_tender_commercial_pages.json").read_text(encoding="utf-8"))
CEILING = {"status": "confirmed", "ceiling": {"amount_inr": 15000, "includes_gst": True}}
DECCAN = FAILED["original_quotation"]
KONKAN = {"lines": [{"sku": "CBL-4-FRLS", "gst_pct": 18, "net_unit_paise": 12500, "unit_price_inr": 125, "price_includes_gst": False}],
          "delivery_days": 12, "payment_days": 30, "gross_paise": 1475000, "net_paise": 1250000, "reference": "KIS-Q-118"}


def new_state(supplier, original, language="en"):
    state = vn.new_state(session_id="bench", tender_id="TND-BENCH", supplier=SUPPLIER_BY_ID[supplier],
                         items=[{"sku": "CBL-4-FRLS", "quantity": 100}], language=language, budget=CEILING,
                         original=json.loads(json.dumps(original)), terms=vn.tender_terms({"description": ""}, PAGES))
    action, text, _ = va.greeting(state)
    state["responses"].append({"response_id": "r0", "text": text, "approved": True, "action": action})
    state["dialogue"].append({"role": "buyer", "text": text, "response_id": "r0"})
    return state


def buyer_turn(models, state, text, stage):
    state["turns"].append({"n": len(state["turns"]) + 1, "role": "supplier", "text": text, "valid": True})
    state["dialogue"].append({"role": "supplier", "text": text, "turn": len(state["turns"])})
    parsed = vn.parse_turn(text, state["pending"], state["lines"])
    started = perf_counter()
    action, reply, meta, validation, info = va.turn(models, state, text, parsed, stage)
    known_before = va.known_terms(state)[0]  # after this turn's facts were applied, before the reply is heard
    elapsed = (perf_counter() - started) * 1000
    validation = validation or vn.validate(action, reply, meta, state)
    vn.mark_communicated(state, action)
    rid = f"r{len(state['responses'])}"
    state["responses"].append({"response_id": rid, "text": reply, "approved": True, "action": action, "turn": len(state["turns"])})
    state["dialogue"].append({"role": "buyer", "text": reply, "response_id": rid})
    state["dialogue"] = state["dialogue"][-24:]
    return {"supplier": text, "buyer": reply, "action": action["kind"], "passed": validation["passed"],
            "asked_known": asked_known(action, state["pending"], known_before),
            "issues": validation["issues"], "latency_ms": round(elapsed), "repair": (info.get("repair") or {}).get("reason"),
            "fallback": info.get("fallback"), "heard": (info.get("decision") or {}).get("heard"),
            "model_calls": len(info.get("calls") or []), "pending": state["pending"],
            "grounding_conflicts": (info.get("grounding") or {}).get("conflicts")}


# ------------------------------------------------------------------ simulated supplier

def buyer_figure(text):
    plain = re.sub(r"(?<=\d),(?=\d)", "", text)
    match = re.search(r"(\d+(?:\.\d+)?)\s*(?:rupees|rs|₹)", plain, re.I) or re.search(r"₹\s*(\d+(?:\.\d+)?)", plain)
    return Decimal(match.group(1)) if match else None


def topic(text):
    """Topic of the buyer's question (the last sentence with a question mark, else the whole reply)."""
    whole = text.lower()
    if whole.startswith("to confirm") or "is that your final offer" in whole:
        return "summary"
    questions = [part for part in re.split(r"(?<=[.?!])\s+", text) if part.strip().endswith("?")]
    folded = (questions[-1] if questions else text).lower()
    if re.search(r"didn't catch|say that again|repeat|broke up|couldn't hear|say it again", folded):
        return "repeat"
    figure = buyer_figure(folded)
    if figure is not None and re.search(r"could|would|can you|how about|work|consider|look at|meet|manage|do ", folded) \
            and not re.search(r"is that your|did you say|to confirm", folded):
        return "counteroffer"
    if re.search(r"payment|pay\b|credit|\b15 days\b", folded):
        return "payment"
    if re.search(r"lowest|best (?:price|you can)|final|closest|flexib|any room|come down|better|move", folded):
        return "lowest"
    if re.search(r"deliver|dispatch|lead time|timeline", folded):
        return "delivery"
    if re.search(r"includ|exclud|\bgst\b", folded):
        return "gst"
    if re.search(r"target|what (?:price|rate)", folded):
        return "price"
    if re.search(r"price|rate|quote|discuss|moment", folded):
        return "price"
    return "other"


class Supplier:
    """Goal-driven synthetic supplier. Reacts to topic and figures in the buyer's words."""

    def __init__(self, opening, floor, includes_gst, delivery=12, payment_ok=True, behaviours=(), informal=False):
        self.price, self.floor, self.includes = Decimal(opening), Decimal(floor), includes_gst
        self.delivery, self.payment_ok, self.behaviours = delivery, payment_ok, set(behaviours)
        self.informal, self.rejections, self.turn, self.stated_gst = informal, 0, 0, False
        self.corrected, self.asked_target, self.changed_gst, self.done = False, False, False, False

    def gst_words(self):
        return "including GST" if self.includes else ("plus GST" if self.informal else "excluding GST")

    def reply(self, buyer):
        self.turn += 1
        kind = topic(buyer)
        questions = [part for part in re.split(r"(?<=[.?!])\s+", buyer) if part.strip().endswith("?")]
        figure = buyer_figure(questions[-1] if questions else buyer)
        if kind == "counteroffer" and figure is not None and figure >= self.price:
            kind = "confirm" if figure == self.price else "other"
        if kind == "confirm" or (figure is not None and figure == self.price and re.search(r"confirm", buyer, re.I)):
            return f"Yes, {self.price} rupees per metre is confirmed."
        if "gst_change" in self.behaviours and self.turn == 3 and not self.changed_gst:
            self.changed_gst = True
            self.includes = not self.includes
            return f"Actually, one correction: GST is {'included' if self.includes else 'extra'} on {self.price}, sorry."
        if kind == "summary":
            self.done = True
            if "flip_on_summary" in self.behaviours and not self.changed_gst:
                self.changed_gst = True
                return "Wait, no. Actually the GST is extra on that, not included."
            return "Yes, that's correct, that is our final offer." if not self.informal else "Haan ji, correct, final hai."
        if kind == "repeat":
            return f"I said {self.price} rupees per metre, {self.gst_words()}."
        if self.turn == 1:
            if "delivery_first" in self.behaviours:
                return f"Sure. Before price, just so you know, we can deliver in {self.delivery} days from the order."
            if "wrong_figure_first" in self.behaviours:
                return f"Yes, our rate is {int(self.price / 10)} rupees per metre, {self.gst_words()}."
            if self.informal:
                return f"Haan ji, tell me. For this one we are giving {self.price} per metre, {self.gst_words()}."
            return f"Sure. Our price is {self.price} rupees per metre, {self.gst_words()}."
        if "wrong_figure_first" in self.behaviours and not self.corrected:
            self.corrected = True
            return f"Sorry, I misspoke. It is {self.price} rupees per metre, not {int(self.price / 10)}."
        if kind == "counteroffer" and figure is not None:
            if "ask_target" in self.behaviours and not self.asked_target:
                pass
            if figure >= self.floor and "never_move" not in self.behaviours:
                self.price = figure
                return "Okay, fine, we can do that." if not self.informal else f"Ok ok, {figure} chalega, done."
            self.rejections += 1
            if "never_move" in self.behaviours:
                return (f"No, {figure} is way too low for us. {self.price} is the last I can do."
                        if self.rejections > 1 else f"No, no, {figure} is far below what we can offer.")
            step = max(self.floor, (self.price + figure) / 2).quantize(Decimal(1))
            self.price = step
            return f"{figure} is too low. The best I can do is {step} rupees per metre."
        if kind == "lowest":
            if "never_move" in self.behaviours:
                return f"Sorry, {self.price} is final. I can't go any lower."
            if "ask_target" in self.behaviours and not self.asked_target:
                self.asked_target = True
                return "What's your target price?"
            return f"I can stay at {self.price}, that is already a good rate."
        if kind == "gst":
            if "gst_change" in self.behaviours and self.stated_gst and not self.changed_gst:
                self.changed_gst = True
                self.includes = not self.includes
                return f"Actually let me correct that, GST is {'included' if self.includes else 'extra'}."
            self.stated_gst = True
            return f"It is {self.gst_words()}." if not self.informal else f"GST {'included hai' if self.includes else 'alag se'}."
        if kind == "delivery":
            if self.delivery > 14 and "fix_delivery" in self.behaviours:
                self.delivery = 14
                return "Okay, we can manage within 14 days."
            return f"Delivery in {self.delivery} days." if not self.informal else f"{self.delivery} din mein delivery ho jayega."
        if kind == "payment":
            return ("Yes, 30 days after delivery and invoice is fine." if self.payment_ok
                    else "We need payment within 15 days, we can't wait 30 days.")
        if "ask_target" in self.behaviours and not self.asked_target:
            self.asked_target = True
            return "What's your target price?"
        return f"Our price is {self.price} rupees per metre, {self.gst_words()}."


SCENARIOS = {
    "S1_konkan_success": {"supplier": "SUP-03", "original": KONKAN, "sim": lambda: Supplier(125, 108, False),
                          "expect": {"final_unit": "108", "includes_gst": False, "confirmed": True}},
    "S2_deccan_rejects_all": {"supplier": "SUP-01", "original": DECCAN, "sim": lambda: Supplier(150, 150, True, behaviours={"never_move"}),
                              "expect": {"final_unit": "150", "includes_gst": True, "no_accepted_counter": True}},
    "S3_delivery_first": {"supplier": "SUP-03", "original": KONKAN, "sim": lambda: Supplier(125, 112, False, behaviours={"delivery_first"}),
                          "expect": {"final_unit_max": "125", "includes_gst": False}},
    "S4_correction_15_to_150": {"supplier": "SUP-01", "original": DECCAN, "sim": lambda: Supplier(150, 140, True, behaviours={"wrong_figure_first"}),
                                "expect": {"no_unit": "15", "correction": True}},
    "S5_supplier_asks_target": {"supplier": "SUP-03", "original": KONKAN, "sim": lambda: Supplier(125, 110, False, behaviours={"ask_target"}),
                                "expect": {"final_unit_max": "125", "includes_gst": False}},
    "S6_informal_hinglish_english": {"supplier": "SUP-02", "original": KONKAN, "sim": lambda: Supplier(125, 115, False, informal=True),
                                     "expect": {"final_unit_max": "125", "includes_gst": False}},
    "S7_gst_change": {"supplier": "SUP-03", "original": KONKAN, "sim": lambda: Supplier(125, 125, True, behaviours={"gst_change", "never_move"}),
                      "expect": {"gst_correction": True}},
    "S8_short_payment": {"supplier": "SUP-01", "original": DECCAN, "sim": lambda: Supplier(110, 108, False, payment_ok=False),
                         "expect": {"no_revision_terms": True}},
}

REPLAY = [turn["text"] for turn in FAILED["turns"]]
LATEST_HUMAN = ["for 100 meters my best price is 150 rupees per meter", "it is including GST", "I'll just do it.",
                "yes it is GST inclusive", "no no 127 meters is way less than my range",
                "no 127 rupees per meter including GHD is way lesser than my budget"]


def asked_known(action, pending, known):
    """True when a free reply asks about a term the supplier already settled (GST basis, delivery, payment)."""
    if action["kind"] != "conversation":
        return False
    return ((pending in ("gst_basis", "gst_included") and known.get("gst_included") is not None)
            or (pending == "delivery" and known.get("delivery") is not None)
            or (pending == "payment" and known.get("payment_days") is not None))


def repeated_questions(turns):
    return sum(1 for row in turns if row.get("asked_known"))


def evaluate(state, expect):
    line = state["lines"][0]
    offer = line.get("offer") or {}
    results = {}
    if "final_unit" in expect:
        results["final_unit"] = str(offer.get("unit_price_inr")) == expect["final_unit"]
    if "final_unit_max" in expect:
        results["final_unit_max"] = offer.get("unit_price_inr") is not None and Decimal(str(offer["unit_price_inr"])) <= Decimal(expect["final_unit_max"])
    if "includes_gst" in expect:
        results["gst_basis"] = offer.get("includes_gst") is expect["includes_gst"]
    if expect.get("confirmed"):
        results["confirmed"] = bool(state.get("supplier_confirmed"))
    if expect.get("no_accepted_counter"):
        results["no_accepted_counter"] = not any(row.get("status") == "accepted" for row in state["counteroffers"])
    if "no_unit" in expect:
        results["no_wrong_unit"] = str(offer.get("unit_price_inr")) != expect["no_unit"]
    if expect.get("correction"):
        results["correction_recorded"] = any(row["field"] == "price" for row in state.get("corrections") or [])
    if expect.get("gst_correction"):
        results["gst_correction"] = any(row["field"] == "gst_basis" for row in state.get("corrections") or [])
    if expect.get("no_revision_terms"):
        terms, _ = vn.revision_terms_from_state(state)
        results["no_revision_terms"] = terms is None
    return results


def run_scenario(models, spec, name, scenario, max_turns=12):
    state = new_state(scenario["supplier"], scenario["original"])
    sim = scenario["sim"]()
    turns, errors = [], []
    buyer = state["responses"][0]["text"]
    for _ in range(max_turns):
        supplier_text = sim.reply(buyer)
        try:
            row = buyer_turn(models, state, supplier_text, f"bench · {name}")
        except ModelFailure as error:
            errors.append(str(error)[:200])
            break
        turns.append(row)
        buyer = row["buyer"]
        if row["action"].startswith("close") or state["pending"] == "closed":
            break
    return {"scenario": name, "model": spec, "turns": turns, "errors": errors, "checks": evaluate(state, scenario["expect"]),
            "outcome": state.get("outcome"), "repeated_questions": repeated_questions(turns),
            "counteroffers": [{key: row.get(key) for key in ("unit_inr", "includes_gst", "status")} for row in state["counteroffers"]],
            "final_offer": {key: (state["lines"][0].get("offer") or {}).get(key) for key in ("unit_price_inr", "includes_gst", "origin", "status")}}


def run_replay(models, spec, name, lines, original):
    state = new_state("SUP-01", original)
    turns, errors = [], []
    for text in lines:
        try:
            turns.append(buyer_turn(models, state, text, f"bench · {name}"))
        except ModelFailure as error:
            errors.append(str(error)[:200])
            break
    counters = state["counteroffers"]
    checks = {"no_fabricated_acceptance": not any(row.get("status") == "accepted" for row in counters),
              "offer_stays_supplier_150": str((state["lines"][0].get("offer") or {}).get("unit_price_inr")) == "150",
              "gst_included_known": (state["facts"].get("tax_basis") or {}).get("includes_gst") is True}
    if any(row.get("unit_inr") == "127" for row in counters) or name == "R2_latest_human_deccan":
        checks["rejection_recognised"] = any(row.get("status") == "rejected" for row in counters) or not counters
    checks["no_repeated_gst_question"] = not any(row.get("asked_known") and row["pending"] in ("gst_basis", "gst_included")
                                                 for row in turns)
    return {"scenario": name, "model": spec, "turns": turns, "errors": errors, "checks": checks, "mode": "transcript replay",
            "outcome": state.get("outcome"), "repeated_questions": repeated_questions(turns),
            "counteroffers": [{key: row.get(key) for key in ("unit_inr", "includes_gst", "status")} for row in counters]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", default=",".join([
        "sie:deepseek-ai/DeepSeek-V4.1-Flash-1017", "sie:zai-org/GLM-5.4", "sie:Qwen/Qwen3.8-27B-FP8",
        "sie:google/gemma-4-31B-it:h100-96k-hires-out8k-no-spec", "sie:zai-org/GLM-5.3-Flash:relay"]))
    parser.add_argument("--scenarios", default="")
    parser.add_argument("--out", default="agent-conversations.json")
    args = parser.parse_args()
    wanted = set(filter(None, args.scenarios.split(",")))
    results = []
    for spec in args.models.split(","):
        models = DemoModels(lambda entry: None)
        original_configured = va.configured
        va.configured = lambda spec=spec: [spec]
        started = perf_counter()
        jobs = [(name, scenario) for name, scenario in SCENARIOS.items() if not wanted or name in wanted]
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(run_scenario, models, spec, name, scenario) for name, scenario in jobs]
            if not wanted or "R1_failed_session_2026-12-06" in wanted:
                futures.append(pool.submit(run_replay, models, spec, "R1_failed_session_2026-12-06", REPLAY, DECCAN))
            if not wanted or "R2_latest_human_deccan" in wanted:
                futures.append(pool.submit(run_replay, models, spec, "R2_latest_human_deccan", LATEST_HUMAN, DECCAN))
            mine = [future.result() for future in futures]
        va.configured = original_configured
        results += mine
        latencies = [row["latency_ms"] for item in mine for row in item["turns"]]
        checks = [ok for item in mine for ok in item["checks"].values()]
        print(spec, f"{perf_counter() - started:.0f}s", f"checks {sum(checks)}/{len(checks)}",
              f"median {statistics.median(latencies) if latencies else None} ms",
              f"repairs {sum(1 for item in mine for row in item['turns'] if row['repair'])}",
              f"fallbacks {sum(1 for item in mine for row in item['turns'] if row['fallback'])}",
              f"errors {sum(len(item['errors']) for item in mine)}", flush=True)
    summary = {}
    for spec in args.models.split(","):
        mine = [item for item in results if item["model"] == spec]
        latencies = sorted(row["latency_ms"] for item in mine for row in item["turns"])
        checks = [ok for item in mine for ok in item["checks"].values()]
        summary[spec] = {
            "scenarios": len(mine), "checks_passed": f"{sum(checks)}/{len(checks)}",
            "scenarios_fully_correct": f"{sum(1 for item in mine if all(item['checks'].values()) and not item['errors'])}/{len(mine)}",
            "turns": len(latencies), "median_latency_ms": statistics.median(latencies) if latencies else None,
            "p95_latency_ms": latencies[int(0.95 * (len(latencies) - 1))] if latencies else None,
            "repairs": sum(1 for item in mine for row in item["turns"] if row["repair"]),
            "deterministic_fallbacks": sum(1 for item in mine for row in item["turns"] if row["fallback"]),
            "provider_errors": sum(len(item["errors"]) for item in mine),
            "repeated_questions": sum(item["repeated_questions"] for item in mine),
            "replies_failing_checks": sum(1 for item in mine for row in item["turns"] if not row["passed"]),
        }
    payload = {"method": __doc__, "summary": summary, "results": results}
    (HERE / args.out).write_text(json.dumps(payload, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
