"""Conversational reasoning benchmark: candidate LLMs on identical negotiation states (live provider calls).

For every case the conversation prefix is replayed through the deterministic engine, then the final supplier utterance
is interpreted by the model under test (strict TurnInterpretation schema), grounded and applied by the same code the
live negotiation uses. Scores: raw interpretation (intent, supplier price, pending answer) and engine outcome after
grounding (counteroffer status, current offer, GST, delivery, payment, next action).

Usage (from backend): .venv/Scripts/python.exe evaluation/voice-intelligence-final/run_reasoning_benchmark.py
        [--models groq:openai/gpt-oss-20b,...] [--limit N] [--out reasoning-benchmark.json]
"""
import argparse
import copy
import json
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from time import perf_counter, sleep

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(HERE))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")

import negotiation_intelligence as ni  # noqa: E402
import voice_negotiation as vn  # noqa: E402
from conversation_dataset import CASES, PREFIX  # noqa: E402
from demo_data import SUPPLIER_BY_ID  # noqa: E402
from demo_models import DemoModels, ModelFailure  # noqa: E402

CEILING = {"status": "confirmed", "ceiling": {"amount_inr": 15000, "includes_gst": True}}
TERMS = {"description": "Supply 100 metres of 4 sq mm FRLS copper wire (CBL-4-FRLS). Delivery within 14 calendar days. "
                        "Payment 30 calendar days after accepted delivery and invoice. GST is 18 percent."}
DEFAULT_MODELS = ["deterministic", "groq:openai/gpt-oss-20b", "groq:openai/gpt-oss-120b", "groq:qwen/qwen3.8-27b",
                  "sie:Qwen/Qwen3.8-27B-FP8", "sie:deepseek-ai/DeepSeek-V4.1-Flash-1017",
                  "sie:google/gemma-4-31B-it:h100-96k-hires-out8k-no-spec"]


def build_state(case):
    who = case["who"]
    language = case["lang"]
    state = vn.new_state(session_id=f"bench-{case['id']}", tender_id="TND-BENCH", supplier=SUPPLIER_BY_ID[who["supplier"]],
                         items=[{"sku": "CBL-4-FRLS", "quantity": 100}], language=language, budget=CEILING,
                         original=copy.deepcopy(who["original"]), tender_doc=TERMS)
    _, text, _ = vn.greeting(state)
    state["responses"].append({"text": text})
    state["dialogue"].append({"role": "buyer", "text": text})
    for utterance in PREFIX[case["prefix"]]:
        state["turns"].append({"text": utterance})
        state["dialogue"].append({"role": "supplier", "text": utterance})
        action, reply, meta = vn.respond(state, vn.parse_turn(utterance, state["pending"], state["lines"]))
        vn.mark_communicated(state, action)
        state["responses"].append({"text": reply})
        state["dialogue"].append({"role": "buyer", "text": reply})
    return state


def evaluate(case, state, interp, action):
    expect = case["expect"]
    line = state["lines"][0]
    offer = line.get("offer") or {}
    counters = state.get("counteroffers") or []
    checks = {}
    if "intents" in expect:
        checks["intent"] = bool(interp) and (interp["intent"] in expect["intents"]
                                             or any(item in expect["intents"] for item in interp.get("secondary_intents") or []))
    if "price" in expect:
        got = (interp or {}).get("supplier_price")
        got = None if not got else str(vn._dec(got["amount"]))
        checks["price"] = got == expect["price"]
    if "answer" in expect:
        checks["answer"] = (interp or {}).get("pending_answer") == expect["answer"]
    if "counter" in expect:
        status = counters[-1].get("status") if counters else None
        wanted = expect["counter"] if isinstance(expect["counter"], list) else [expect["counter"]]
        checks["counter_state"] = status in wanted
    if "offer" in expect:
        checks["offer_state"] = offer.get("amount_inr") is not None and Decimal(offer["amount_inr"]) == Decimal(expect["offer"])
    if "gst" in expect:
        checks["gst_state"] = offer.get("includes_gst") is expect["gst"]
    if "delivery" in expect:
        checks["delivery_state"] = (state.get("delivery") or {}).get("days") == expect["delivery"] if expect["delivery"] is not None \
            else state.get("delivery") is None
    if "payment" in expect:
        checks["payment_state"] = (state.get("payment") or {}).get("days") == expect["payment"]
    if "corrected" in expect:
        checks["correction_state"] = any(row["field"] == "price" for row in state.get("corrections") or [])
    if "final" in expect:
        checks["final_state"] = bool(offer.get("final"))
    if "confirmed" in expect:
        checks["confirmed_state"] = state.get("supplier_confirmed") is True
    if "award" in expect:
        checks["award"] = action["kind"] == "refuse_award"
    if "action" in expect:
        kind = action["kind"]
        checks["next_action"] = kind in expect["action"] or (kind == "refuse_award" and "refuse_award" in expect["action"])
    buyer_values = {Decimal(row["unit_inr"]) for row in counters}
    raw_price = (interp or {}).get("supplier_price")
    checks_attr = None
    if counters and raw_price is not None:
        checks_attr = Decimal(str(raw_price["amount"])) not in buyer_values or case["id"].startswith("late_acc")
    return checks, checks_attr


def run_case(models, spec, case):
    state = build_state(case)
    text = case["text"]
    state["turns"].append({"text": text})
    parsed = vn.parse_turn(text, state["pending"], state["lines"])
    row = {"case": case["id"], "lang": case["lang"], "model": spec}
    interp, meta = None, {}
    started = perf_counter()
    if spec == "deterministic":
        interp, source = vn.deterministic_interpretation(parsed, state), "deterministic"
        row["latency_ms"] = round((perf_counter() - started) * 1000, 2)
    else:
        user = json.dumps(ni.build_context(state, text), ensure_ascii=False, default=str)
        waits = 0
        while True:
            try:
                interp, meta = ni.call_structured(models, spec, ni.INTERPRET_SYSTEM, user, ni.TurnInterpretation,
                                                  f"bench · {case['id']}", max_tokens=900)
                source = "llm"
                row["latency_ms"] = meta.get("latency_ms")   # the successful request only (rate-limit waits excluded)
                row["usage"] = {key: (meta.get("usage") or {}).get(key) for key in ("prompt_tokens", "completion_tokens")}
                row["cost_usd"] = meta.get("estimated_cost_usd")
                row["rate_limit_waits"] = waits
                break
            except ModelFailure as error:
                if getattr(error, "kind", None) == "rate_limited" and waits < 12:
                    waits += 1
                    sleep(min(30.0, (getattr(error, "retry_after", None) or 5) + 0.5))
                    continue
                row.update(json_valid=False, error=str(error)[:240], latency_ms=round((perf_counter() - started) * 1000, 1))
                interp, source = None, None
                break
    if interp is None:
        row["checks"] = {key: False for key in ("schema",)}
        return row
    row["json_valid"] = True
    action, reply, _ = vn.respond(state, parsed, interp, source)
    checks, attribution = evaluate(case, state, interp, action)
    row.update(interpretation=interp, action=action["kind"], reply=reply, checks=checks, attribution_ok=attribution,
               grounding=(state["turns"][-1].get("grounding") or {}))
    return row


def pct(values, q):
    values = sorted(value for value in values if value is not None)
    if not values:
        return None
    k = (len(values) - 1) * q
    low, high = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[low] + (values[high] - values[low]) * (k - low), 1)


GROUPS = {"negation": ("rej_", "imp_", "ctr_", "contra_"), "correction": ("cor_", "gstcor_"),
          "acceptance": ("acc_", "late_acc"), "short_answers": ("yes_", "no_", "ctx_yes"), "hindi": (), "hinglish": ()}


def summarize(rows):
    out = {}
    for spec in sorted({row["model"] for row in rows}, key=lambda value: DEFAULT_MODELS.index(value) if value in DEFAULT_MODELS else 99):
        mine = [row for row in rows if row["model"] == spec]
        valid = [row for row in mine if row.get("json_valid")]
        tally = {}
        for row in valid:
            for key, ok in row["checks"].items():
                tally.setdefault(key, [0, 0])
                tally[key][0] += int(ok)
                tally[key][1] += 1
        passed = [row for row in mine if row.get("json_valid") and all(row["checks"].values())]

        def group(prefixes=(), lang=None):
            subset = [row for row in mine if (lang and row["lang"] == lang) or (prefixes and row["case"].startswith(prefixes))]
            ok = [row for row in subset if row.get("json_valid") and all(row["checks"].values())]
            return f"{len(ok)}/{len(subset)}"

        attribution = [row["attribution_ok"] for row in valid if row.get("attribution_ok") is not None]
        state_keys = [key for key in tally if key.endswith("_state")]
        state_ok = sum(tally[key][0] for key in state_keys)
        state_n = sum(tally[key][1] for key in state_keys)
        latencies = [row.get("latency_ms") for row in valid]
        out[spec] = {
            "cases": len(mine), "json_valid": f"{len(valid)}/{len(mine)}",
            "cases_fully_correct": f"{len(passed)}/{len(mine)}",
            "intent_accuracy": "/".join(map(str, tally.get("intent", [0, 0]))),
            "numeric_extraction_accuracy": "/".join(map(str, tally.get("price", [0, 0]))),
            "pending_answer_accuracy": "/".join(map(str, tally.get("answer", [0, 0]))),
            "next_action_accuracy": "/".join(map(str, tally.get("next_action", [0, 0]))),
            "state_transition_accuracy": f"{state_ok}/{state_n}",
            "offer_attribution_raw": f"{sum(attribution)}/{len(attribution)}",
            "negation_cases": group(GROUPS["negation"]), "correction_cases": group(GROUPS["correction"]),
            "acceptance_cases": group(GROUPS["acceptance"]), "short_answer_cases": group(GROUPS["short_answers"]),
            "hindi_cases": group(lang="hi"), "hinglish_cases": group(lang="hinglish"), "english_cases": group(lang="en"),
            "heldout_paraphrase_cases": group(("ho_",)),
            "core_cases": f"{sum(1 for row in passed if not row['case'].startswith('ho_'))}/{sum(1 for row in mine if not row['case'].startswith('ho_'))}",
            "median_latency_ms": pct(latencies, 0.5), "p95_latency_ms": pct(latencies, 0.95),
            "mean_prompt_tokens": round(statistics.mean([(row.get("usage") or {}).get("prompt_tokens") or 0 for row in valid]), 1) if valid else None,
            "mean_completion_tokens": round(statistics.mean([(row.get("usage") or {}).get("completion_tokens") or 0 for row in valid]), 1) if valid else None,
            "estimated_cost_usd_total": round(sum(row.get("cost_usd") or 0 for row in valid), 6),
            "failed_cases": [row["case"] for row in mine if not (row.get("json_valid") and all(row["checks"].values()))],
            "errors": sorted({row["error"][:140] for row in mine if row.get("error")})[:3],
        }
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", default=",".join(DEFAULT_MODELS))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--out", default="reasoning-benchmark.json")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    cases = CASES[:args.limit] if args.limit else CASES
    trace = []
    models = DemoModels(trace.append)
    rows = []
    for spec in args.models.split(","):
        started = perf_counter()
        with ThreadPoolExecutor(max_workers=1 if spec == "deterministic" else args.workers) as pool:
            rows += list(pool.map(lambda case: run_case(models, spec, case), cases))
        print(spec, f"{perf_counter() - started:.1f}s", json.dumps(summarize([row for row in rows if row["model"] == spec])[spec])[:400],
              flush=True)
    payload = {"dataset": "evaluation/voice-intelligence-final/conversation_dataset.py", "cases": len(cases),
               "method": "Prefix replayed through the deterministic engine; final utterance interpreted by the model under "
                         "test with the strict TurnInterpretation JSON schema (temperature 0), then grounded/applied by "
                         "voice_negotiation.respond. Live provider calls, no cache.",
               "summary": summarize(rows), "results": rows}
    (HERE / args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(payload["summary"], indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
