"""Final-sprint benchmarks: serial vs parallel multi-agent evaluation, and selective vs full re-evaluation.

Both arms run the same agent code, inputs, tender (60-page master PDF index), policy, models and thresholds; only
`execution` differs ("serial" runs Supplier Validation, RFI, Technical and Financial one after another; "parallel"
runs RFI, Technical and Financial phase A concurrently after Supplier Validation). Arms alternate run by run so both
see the same provider conditions.

fresh   no inference-stage cache, catalogue embeddings recomputed, agent-result reuse off
cached  completed SIE/Groq stages reused from MongoDB (inference_cache), agent-result reuse off

Usage (from backend, live SIE/Groq): .venv/Scripts/python.exe -m evaluation.run_multi_agent --tender TND-2026-138 --reps 4
Writes evaluation/final-sprint/multi-agent-benchmark.json and selective-reevaluation.json (new artifacts).
"""
import argparse
import copy
import hashlib
import json
import statistics
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from dotenv import load_dotenv

load_dotenv()

import financial  # noqa: E402
import routes.demo as demo  # noqa: E402
from database import get_db as connect  # noqa: E402
from procurement_agents import max_concurrency  # noqa: E402
from demo_data import POLICY, SUPPLIER_BY_ID  # noqa: E402
from demo_models import DemoModels  # noqa: E402
from demo_workflow import evaluate_quote, quote_status  # noqa: E402
from procurement import procurement_tender, tender_document_state  # noqa: E402
from procurement_agents import AgentResultStore  # noqa: E402
from tender_evidence import policy_passages, tender_evaluation, tender_models  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "final-sprint"
SOURCES = [
    ("deccan_pdf", "SUP-01", "pdf", ROOT / "test_data/quotations/pdf/02_Deccan_Quotation.pdf",
     {"status": "eligible", "gross_paise": 1321600}),
    ("narmada_whatsapp", "SUP-04", "text", ROOT / "test_data/quotations/whatsapp/14_Narmada_WhatsApp.txt", {"status": "held"}),
    ("konkan_excel", "SUP-03", "spreadsheet", ROOT / "test_data/quotations/excel/03_Konkan_Quotation.xlsx",
     {"status": "eligible", "gross_paise": 1475000}),
]
MODEL_PROVIDERS = {"Superlinked SIE", "Groq"}


def source_for(kind, path, language="en"):
    record = {"id": "Q1", "format": kind, "language": language, "name": path.name}
    if kind == "text":
        record["text"] = path.read_text(encoding="utf-8")
    else:
        record.update(demo.file_source(kind, path.read_bytes(), path.name))
    return record


def summarize_trace(trace):
    model_entries = [entry for entry in trace if entry.get("provider") in MODEL_PROVIDERS]
    fresh = [entry for entry in model_entries if entry.get("status") == "completed"]
    cached = [entry for entry in model_entries if entry.get("status") == "cached"]
    errors = [entry for entry in model_entries if entry.get("status") == "error"]
    credits = sum(int((entry.get("usage") or {}).get("credits_charged") or 0) for entry in fresh if entry.get("provider") == "Superlinked SIE")
    groq_tokens = sum(int((entry.get("usage") or {}).get("total_tokens") or 0) for entry in fresh if entry.get("provider") == "Groq")
    cost = sum(entry.get("estimated_cost_usd") or 0 for entry in fresh)
    return {"requests": len(fresh), "cached_stages": len(cached), "provider_errors": len(errors), "sie_credits": credits,
            "groq_tokens": groq_tokens, "estimated_cost_usd": round(cost, 6),
            "sie_requests": sum(1 for entry in fresh if entry.get("provider") == "Superlinked SIE"),
            "groq_requests": sum(1 for entry in fresh if entry.get("provider") == "Groq")}


def one_run(db, spec, snapshot, name, supplier_id, kind, path, mode, fresh):
    collection = db.final_sprint_runs
    run_id = uuid4().hex
    collection.insert_one({"_id": run_id, "scenario": "final-sprint-benchmark", "state": "queued", "trace": [], "mode": mode,
                           "fresh": fresh, "source": name})
    source = source_for(kind, path, "hinglish" if supplier_id == "SUP-03" else "en")
    submission = {"bid_id": f"bench-{run_id[:8]}", "supplier_id": supplier_id, "bidder_name": SUPPLIER_BY_ID[supplier_id]["name"]}
    context = {"execution": mode, "reuse": False, "submission_doc": submission}
    if fresh:
        demo.catalogue_cache.clear()
    started = perf_counter()
    with patch.object(demo, "stage_cache", (lambda database: None) if fresh else demo.stage_cache):
        demo.evaluate_run(collection, run_id, spec, [source], db, snapshot, None, context)
    total_ms = round((perf_counter() - started) * 1000, 1)
    run = collection.find_one({"_id": run_id})
    quote = ((run.get("decision") or {}).get("quotes") or [{}])[0]
    block = quote.get("agents") or {}
    agents = {row["agent"]: row["duration_ms"] for row in block.get("agents") or []}
    return {"run_id": run_id, "source": name, "mode": mode, "fresh": fresh, "state": run.get("state"),
            "total_ms": total_ms, "agent_wall_ms": (block.get("execution") or {}).get("wall_ms"),
            "agent_sum_ms": (block.get("execution") or {}).get("sum_agent_ms"),
            "overlap_ms": (block.get("execution") or {}).get("overlap_ms"),
            "peak_concurrency": (block.get("execution") or {}).get("peak_concurrency"),
            "agents_ms": agents, "status": quote.get("status"), "gross_paise": quote.get("gross_paise"),
            "flags": [flag["code"] for flag in quote.get("flags") or []], **summarize_trace(run.get("trace") or [])}


def stats(values):
    values = sorted(value for value in values if value is not None)
    if not values:
        return None
    k = (len(values) - 1) * 0.95
    p95 = values[int(k)] + (values[min(int(k) + 1, len(values) - 1)] - values[int(k)]) * (k - int(k))
    return {"n": len(values), "median": round(statistics.median(values), 1), "p95": round(p95, 1),
            "mean": round(statistics.mean(values), 1)}


def summarize(rows, expected):
    out = {}
    for fresh in (True, False):
        for mode in ("serial", "parallel"):
            subset = [row for row in rows if row["fresh"] is fresh and row["mode"] == mode]
            if not subset:
                continue
            correct = sum(1 for row in subset if row["status"] == expected[row["source"]]["status"]
                          and expected[row["source"]].get("gross_paise", row["gross_paise"]) == row["gross_paise"])
            out[f"{'fresh' if fresh else 'cached'}_{mode}"] = {
                "runs": len(subset), "end_to_end_ms": stats([row["total_ms"] for row in subset]),
                "agent_phase_ms": stats([row["agent_wall_ms"] for row in subset]),
                **{f"{name}_ms": stats([row["agents_ms"].get(name) for row in subset])
                   for name in ("supplier_validation", "rfi", "technical", "financial")},
                "overlap_ms": stats([row["overlap_ms"] for row in subset]),
                "peak_concurrency": max(row["peak_concurrency"] or 0 for row in subset),
                "inference_requests": sum(row["requests"] for row in subset), "cached_stages": sum(row["cached_stages"] for row in subset),
                "sie_credits": sum(row["sie_credits"] for row in subset), "groq_tokens": sum(row["groq_tokens"] for row in subset),
                "estimated_cost_usd": round(sum(row["estimated_cost_usd"] for row in subset), 6),
                "provider_errors": sum(row["provider_errors"] for row in subset),
                "decision_accuracy": f"{correct}/{len(subset)}"}
    for condition in ("fresh", "cached"):
        serial, parallel = out.get(f"{condition}_serial"), out.get(f"{condition}_parallel")
        if serial and parallel:
            for scope in ("end_to_end_ms", "agent_phase_ms"):
                s, p = serial[scope]["median"], parallel[scope]["median"]
                out[f"{condition}_{scope}_speedup"] = {"speedup": round(s / p, 3) if p else None,
                                                       "time_reduction_pct": round((s - p) / s * 100, 1) if s else None,
                                                       "serial_median_ms": s, "parallel_median_ms": p}
    return out


def selective(db, spec, snapshot, reps):
    """Konkan price-only revision (₹125 → ₹108 excl. GST): full re-evaluation vs reuse of unchanged agent results."""
    name, supplier_id, kind, path, _ = SOURCES[2]
    store = AgentResultStore(db.final_sprint_agent_results, "selective-benchmark")
    collection = db.final_sprint_runs
    run_id = uuid4().hex
    collection.insert_one({"_id": run_id, "scenario": "final-sprint-selective-original", "state": "queued", "trace": []})
    source = source_for(kind, path, "hinglish")
    submission = {"bid_id": "bench-konkan", "supplier_id": supplier_id, "bidder_name": SUPPLIER_BY_ID[supplier_id]["name"]}
    demo.evaluate_run(collection, run_id, spec, [source], db, snapshot, None, {"submission_doc": submission, "reuse": False})
    original = collection.find_one({"_id": run_id})["decision"]["quotes"][0]
    revised = copy.deepcopy(original["extracted"])
    revised["lines"][0]["unit_price_inr"] = 108
    revised["total_inr"] = None
    revised["reference"] = f"{original['extracted']['reference']}-NEG1"
    rows = []

    def evaluate(arm):
        trace = []
        models = DemoModels(trace.append)
        evidence_models = tender_models(trace.append)
        demo.catalogue_cache.clear()
        vectors = {}

        def get_catalogue():
            if "value" not in vectors:
                vectors["value"] = demo.catalogue(models)
            return vectors["value"]

        review = lambda: tender_evaluation(evidence_models, policy_passages(db, evidence_models, snapshot),
                                           original["source_text"], revised["delivery_days"])
        review_key = {"snapshot": list(snapshot), "fingerprint": original["fingerprint"], "delivery_days": revised["delivery_days"],
                      "reasoning": [evidence_models.groq_model, evidence_models.reasoning_model], "supplied": False}
        if arm == "selective":
            # Seed the store with the original evaluation's agent inputs (same as the production original run).
            seeded = AgentResultStore(db.final_sprint_agent_results, "seed")
            evaluate_quote(original["extracted"], spec, models, get_catalogue, "Q1", derive_total=False,
                           agent_context={"submission": submission, "tender_review": review, "review_key": review_key,
                                          "store": seeded, "quotation_id": "seed:Q1"})
            trace.clear()
        started = perf_counter()
        quote = evaluate_quote(revised, spec, models, get_catalogue, "Q1", derive_total=True, agent_context={
            "submission": submission, "tender_review": review, "review_key": review_key,
            "store": store if arm == "selective" else None, "quotation_id": f"{arm}:Q1",
            "revision": {"number": 1, "negotiation": "benchmark"}})
        elapsed = round((perf_counter() - started) * 1000, 1)
        quote["status"] = quote_status(quote)  # the same status rule compare_quotes applies
        execution = quote["agents"]["execution"]
        scores = financial.score_population([
            {"key": "deccan", "gross_paise": 1321600, "on_time_pct": 97, "delivery_days": 10, "payment_days": 30, "supplier_id": "SUP-01"},
            {"key": "konkan", "gross_paise": quote["gross_paise"], "on_time_pct": 86, "delivery_days": 12, "payment_days": 30,
             "supplier_id": "SUP-03"}], POLICY["ranking"], POLICY["max_delivery_days"]) if quote["status"] == "eligible" else {}
        return {"arm": arm, "elapsed_ms": elapsed, "executed": execution["executed"], "reused": execution["reused"],
                "status": quote["status"], "net_paise": quote["net_paise"], "gst_paise": quote["gst_paise"],
                "gross_paise": quote["gross_paise"],
                "ranking": {key: {"rank": value["rank"], "policy_score": value["policy_score"]} for key, value in scores.items()},
                **summarize_trace(trace)}

    for rep in range(reps):
        for arm in (("full", "selective") if rep % 2 == 0 else ("selective", "full")):
            rows.append(evaluate(arm))
            print("selective", rep, arm, rows[-1]["elapsed_ms"], rows[-1]["executed"], rows[-1]["gross_paise"])
    result = {}
    for arm in ("full", "selective"):
        subset = [row for row in rows if row["arm"] == arm]
        result[arm] = {"runs": len(subset), "elapsed_ms": stats([row["elapsed_ms"] for row in subset]),
                       "agents_executed": subset[0]["executed"], "agents_reused": subset[0]["reused"],
                       "inference_requests": sum(row["requests"] for row in subset) / len(subset),
                       "sie_credits_per_run": sum(row["sie_credits"] for row in subset) / len(subset),
                       "groq_tokens_per_run": sum(row["groq_tokens"] for row in subset) / len(subset),
                       "financial_result": {key: subset[0][key] for key in ("net_paise", "gst_paise", "gross_paise")},
                       "decision": sorted({row["status"] for row in subset}),
                       "ranking": subset[0]["ranking"]}
    result["ranking_consistent"] = all(row["ranking"] == rows[0]["ranking"] for row in rows)
    result["financial_consistent"] = len({(row["net_paise"], row["gst_paise"], row["gross_paise"]) for row in rows}) == 1
    full, sel = result["full"]["elapsed_ms"]["median"], result["selective"]["elapsed_ms"]["median"]
    result["time_reduction_pct"] = round((full - sel) / full * 100, 1) if full else None
    return {"summary": result, "runs": rows, "original_run": run_id}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tender", default="TND-2026-138")
    parser.add_argument("--reps", type=int, default=4)
    parser.add_argument("--cached-reps", type=int, default=4)
    parser.add_argument("--selective-reps", type=int, default=3)
    parser.add_argument("--skip", default="")
    args = parser.parse_args()
    db = connect()
    tender_doc = db.tenders.find_one({"tender_id": args.tender})
    spec = procurement_tender(tender_doc, db)
    snapshot, _ = tender_document_state(db, tender_doc)
    expected = {name: wanted for name, _, _, _, wanted in SOURCES}
    OUT.mkdir(exist_ok=True)
    if "agents" not in args.skip:
        rows = []
        plan = [(True, rep) for rep in range(args.reps)] + [(False, rep) for rep in range(args.cached_reps)]
        if args.cached_reps:
            for name, supplier_id, kind, path, _ in SOURCES:  # warm the stage cache once (not measured)
                one_run(db, spec, snapshot, name, supplier_id, kind, path, "parallel", False)
        for fresh, rep in plan:
            for name, supplier_id, kind, path, _ in SOURCES:
                for mode in (("serial", "parallel") if rep % 2 == 0 else ("parallel", "serial")):
                    rows.append(one_run(db, spec, snapshot, name, supplier_id, kind, path, mode, fresh))
                    row = rows[-1]
                    print("agents", "fresh" if fresh else "cached", rep, name, mode, row["total_ms"], row["agent_wall_ms"],
                          row["status"], row["provider_errors"])
        payload = {"tender": args.tender, "document_snapshot": snapshot, "policy": POLICY["id"],
                   "agent_max_concurrency": max_concurrency(),
                   "method": __doc__, "summary": summarize(rows, expected), "runs": rows}
        (OUT / "multi-agent-benchmark.json").write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")
        print(json.dumps(payload["summary"], indent=1))
    if "selective" not in args.skip:
        result = selective(db, spec, snapshot, args.selective_reps)
        (OUT / "selective-reevaluation.json").write_text(json.dumps({"tender": args.tender, **result}, indent=1, default=str),
                                                         encoding="utf-8")
        print(json.dumps(result["summary"], indent=1))


if __name__ == "__main__":
    main()
