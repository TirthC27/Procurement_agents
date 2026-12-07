"""Spreadsheet quotation benchmark and cross-format comparison (live SIE / Groq; synthetic data only).

Each fixture in test_data/expected_results/excel_quotations.expected.json is evaluated with the production engine
(`routes.demo.evaluate_run`) against a tender with a confirmed ₹15,000 GST-inclusive ceiling. Runs are stored in the
separate `spreadsheet_benchmark_runs` collection so they never appear as procurement activity.

Pass "fresh_no_cache" disables the inference cache, so every model stage is a fresh provider call. Pass "cached"
writes and reuses the shared cache and "cached_repeat" repeats it, so model stages are cache hits (the SIE guard check
on outgoing messages always runs fresh). Each trace entry records whether it was fresh ("completed") or "cached".

    backend/.venv/Scripts/python.exe backend/evaluation/run_spreadsheets.py
Writes backend/evaluation/spreadsheet-benchmark.json and SPREADSHEET_REPORT.md. Historical benchmarks are untouched.
"""
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("BIDTRUST_AGENT_SUPERVISOR", "0")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))

import spreadsheet  # noqa: E402
from database import client_for  # noqa: E402
from routes.demo import evaluate_run, file_source  # noqa: E402

TEST_DATA = ROOT / "test_data"
DATA = TEST_DATA / "quotations" / "excel"
WHATSAPP = TEST_DATA / "quotations" / "whatsapp"
PDF = TEST_DATA / "quotations" / "pdf" / "02_Deccan_Quotation.pdf"
EXPECTED = json.loads((TEST_DATA / "expected_results" / "excel_quotations.expected.json").read_text(encoding="utf-8"))
CEILING = {"amount_inr": 15000.0, "includes_gst": True}
LANGUAGE = {"05_Messy_Multilingual_Quotation.xlsx": "hinglish", "03_Konkan_Quotation.xlsx": "hi", "04_Konkan_Revised_Quotation.xlsx": "hi"}


def tender_for(expected):
    return {"id": "XLS-BENCH", "title": "Spreadsheet benchmark tender", "policy_id": "IN-DEMO-2026-01",
            "items": expected.get("tender_items") or [{"sku": "CBL-4-FRLS", "quantity": 100}],
            "mandatory_documents": ["quotation"], "gst_verification_required": True,
            "budget": ({"status": "none", "ceiling": None} if expected.get("no_ceiling") else
                       {"status": "confirmed", "ceiling": CEILING, "reason": "Benchmark tender ceiling."})}


def source_for(name):
    path = PDF if name == PDF.name else (WHATSAPP / name if name.endswith(".txt") else DATA / name)
    if path.suffix == ".txt":
        return {"id": "Q1", "format": "text", "language": LANGUAGE.get(name, "en"), "name": name,
                "text": path.read_text(encoding="utf-8")}
    kind = "pdf" if path.suffix == ".pdf" else "spreadsheet"
    return {"id": "Q1", "format": kind, "language": LANGUAGE.get(name, "en"), "name": name,
            **file_source(kind, path.read_bytes(), name)}


def parse_latency(name):
    if not name.endswith((".xlsx", ".xls", ".csv")):
        return None
    data = (DATA / name).read_bytes()
    samples = []
    for _ in range(5):
        started = time.perf_counter()
        spreadsheet.analyse(data, name, None)
        samples.append((time.perf_counter() - started) * 1000)
    return round(statistics.median(samples), 2)


def run_one(db, name, expected, use_cache=True):
    collection = db.spreadsheet_benchmark_runs
    run_id = uuid4().hex
    source = source_for(name)
    collection.insert_one({"_id": run_id, "state": "queued", "trace": [], "outbox": [], "fixture": name,
                           "created_at": datetime.now(timezone.utc).isoformat(), "simulated": True,
                           "sources": [{key: value for key, value in source.items() if key != "content"}]})
    started = time.perf_counter()
    # db=None disables the inference cache for this run, so every model stage is a fresh provider call.
    evaluate_run(collection, run_id, tender_for(expected), [source], db if use_cache else None)
    elapsed = round((time.perf_counter() - started) * 1000)
    run = collection.find_one({"_id": run_id})
    trace = [entry for entry in run.get("trace", []) if entry.get("status") in ("completed", "cached", "error")]
    models = [entry for entry in trace if entry.get("provider") not in ("Deterministic", "Local", "Pipeline", None)]
    quote = ((run.get("decision") or {}).get("quotes") or [None])[0]
    return {"run_id": run_id, "end_to_end_ms": elapsed, "state": run.get("state"), "error": run.get("error"),
            "failed_inputs": (run.get("decision") or {}).get("failed_inputs"),
            "fresh_calls": sum(entry["status"] == "completed" for entry in models),
            "cached_calls": sum(entry["status"] == "cached" for entry in models),
            "errors": [entry.get("stage") for entry in models if entry["status"] == "error"],
            "sie_ms": sum(entry.get("duration_ms") or 0 for entry in models
                          if entry["status"] == "completed" and entry.get("provider") == "Superlinked SIE"),
            "model_ms": sum(entry.get("duration_ms") or 0 for entry in models if entry["status"] == "completed"),
            "estimated_cost_usd": round(sum(entry.get("estimated_cost_usd") or 0 for entry in models
                                            if entry["status"] == "completed"), 6),
            "stages": [{"stage": entry["stage"], "provider": entry.get("provider"), "model": entry.get("model"),
                        "status": entry["status"], "duration_ms": entry.get("duration_ms"),
                        "estimated_cost_usd": entry.get("estimated_cost_usd")} for entry in models],
            "quote": summarise(quote) if quote else None}


def summarise(quote):
    extracted = quote["extracted"]
    matches = iter(quote.get("matches") or [])
    lines = []
    for line in extracted["lines"]:
        match = next(matches, {}) if line.get("product") else {}
        lines.append({"product": line.get("product"), "sku": (match or {}).get("selected"), "quantity": line.get("quantity"),
                      "unit": line.get("unit"), "unit_price_inr": line.get("unit_price_inr"), "gst_pct": line.get("gst_pct"),
                      "price_includes_gst": line.get("price_includes_gst")})
    document = quote.get("document") or {}
    return {"status": quote["status"], "supplier_id": (quote.get("supplier") or {}).get("id"),
            "identity": {key: (quote.get("identity") or {}).get(key) for key in ("method", "score")},
            "reference": extracted.get("reference"), "currency": extracted.get("currency"),
            "delivery_days": extracted.get("delivery_days"), "payment_days": extracted.get("payment_days"),
            "validity_days": extracted.get("validity_days"), "stated_total_inr": extracted.get("total_inr"),
            "lines": lines, "charges": extracted.get("charges") or [],
            "net_paise": quote.get("net_paise"), "gst_paise": quote.get("gst_paise"), "gross_paise": quote.get("gross_paise"),
            "flags": [{"code": flag["code"], "level": flag["level"]} for flag in quote["flags"]],
            "cell_refs": {key: [item["ref"] for item in value] for key, value in (document.get("cell_refs") or {}).items()},
            "page_refs": document.get("page_refs"), "parse_ms": document.get("parse_ms"),
            "semantic_header_calls": document.get("semantic_header_calls"),
            "formula_issues": [{key: issue[key] for key in ("cell", "status", "affects_evaluation")}
                               for issue in document.get("formula_issues") or []],
            "stated_lines": document.get("stated_lines")}


FIELDS = ("supplier_id", "reference", "delivery_days", "payment_days", "validity_days")
LINE_FIELDS = ("quantity", "unit_price_inr", "gst_pct", "price_includes_gst")


def score(expected, quote):
    """Field-level comparison with the labelled expectations. Only fields the fixture labels are counted."""
    result = {"extraction": [], "financial": [], "catalogue": [], "decision": None}
    if quote is None:
        return result
    for field in FIELDS:
        if field in expected:
            result["extraction"].append({"field": field, "expected": expected[field], "actual": quote.get(field),
                                         "ok": expected[field] == quote.get(field)})
    for index, line in enumerate(expected.get("lines") or []):
        actual = quote["lines"][index] if index < len(quote["lines"]) else {}
        for field in LINE_FIELDS:
            result["financial" if field != "price_includes_gst" else "extraction"].append(
                {"field": f"lines.{index}.{field}", "expected": line[field], "actual": actual.get(field),
                 "ok": actual.get(field) is not None and float(actual[field]) == float(line[field]) if field != "price_includes_gst"
                 else actual.get(field) == line[field]})
        result["catalogue"].append({"field": f"lines.{index}.sku", "expected": line["sku"], "actual": actual.get("sku"),
                                    "ok": actual.get("sku") == line["sku"]})
    if "gross_paise" in expected and expected.get("status") not in ("needs_clarification",):
        for key in ("net_paise", "gst_paise", "gross_paise"):
            result["financial"].append({"field": key, "expected": expected[key], "actual": quote.get(key),
                                        "ok": quote.get(key) == expected[key]})
    status = expected.get("status")
    codes = {flag["code"] for flag in quote["flags"]}
    flags_ok = all(code in codes for code in expected.get("expected_flags", []))
    if status == "eligible_or_clarification":
        ok = quote["status"] in ("eligible", "needs_clarification")
    elif status == "computed":
        ok = quote["gross_paise"] == expected["gross_paise"]
    else:
        ok = quote["status"] == status
    result["decision"] = {"expected": status, "actual": quote["status"], "expected_flags": expected.get("expected_flags", []),
                          "ok": ok and flags_ok}
    return result


def accuracy(rows, key):
    items = [item for row in rows for item in row["score"][key]]
    return {"correct": sum(item["ok"] for item in items), "total": len(items)}


def main():
    db = client_for()["db"]
    names = list(EXPECTED)
    passes = {}
    for label, use_cache in (("fresh_no_cache", False), ("cached", True), ("cached_repeat", True)):
        rows = []
        for name in names:
            expected = EXPECTED[name]
            outcome = run_one(db, name, expected, use_cache)
            outcome.update(fixture=name, parse_ms=parse_latency(name), score=score(expected, outcome["quote"]))
            rows.append(outcome)
            print(label, name, outcome["state"], (outcome["quote"] or {}).get("status"), outcome["end_to_end_ms"], "ms",
                  "fresh", outcome["fresh_calls"], "cached", outcome["cached_calls"], flush=True)
        passes[label] = rows
    cross = {}
    for name in ("01_Deccan_Quotation.xlsx", "11_Deccan_Quotation_legacy.xls", "12_Deccan_Quotation.csv", "13_Deccan_WhatsApp.txt",
                 PDF.name):
        outcome = run_one(db, name, EXPECTED["01_Deccan_Quotation.xlsx"])
        quote = outcome["quote"] or {}
        cross[name] = {"status": quote.get("status"), "supplier_id": quote.get("supplier_id"),
                       "net_paise": quote.get("net_paise"), "gst_paise": quote.get("gst_paise"),
                       "gross_paise": quote.get("gross_paise"), "delivery_days": quote.get("delivery_days"),
                       "payment_days": quote.get("payment_days"), "sku": [line["sku"] for line in quote.get("lines", [])],
                       "evidence": "cells" if quote.get("cell_refs") else "pages" if quote.get("page_refs") else "text",
                       "end_to_end_ms": outcome["end_to_end_ms"], "fresh_calls": outcome["fresh_calls"],
                       "cached_calls": outcome["cached_calls"], "run_id": outcome["run_id"]}
    keys = ("status", "supplier_id", "net_paise", "gst_paise", "gross_paise", "delivery_days", "payment_days", "sku")
    equivalent = len({json.dumps([row[key] for key in keys]) for row in cross.values()}) == 1
    result = {"generated_at": datetime.now(timezone.utc).isoformat(), "fixtures": names, "passes": passes,
              "cross_format": {"rows": cross, "equivalent": equivalent, "compared": list(keys)},
              "summary": {label: {"extraction": accuracy(rows, "extraction"), "financial": accuracy(rows, "financial"),
                                  "catalogue": accuracy(rows, "catalogue"),
                                  "decisions": {"correct": sum(bool(row["score"]["decision"] and row["score"]["decision"]["ok"]) for row in rows),
                                                "total": len(rows)},
                                  "median_parse_ms": statistics.median([row["parse_ms"] for row in rows if row["parse_ms"] is not None]),
                                  "median_end_to_end_ms": statistics.median([row["end_to_end_ms"] for row in rows]),
                                  "fresh_calls": sum(row["fresh_calls"] for row in rows),
                                  "cached_calls": sum(row["cached_calls"] for row in rows),
                                  "sie_ms": sum(row["sie_ms"] for row in rows),
                                  "estimated_cost_usd": round(sum(row["estimated_cost_usd"] for row in rows), 6)}
                          for label, rows in passes.items()}}
    (HERE / "spreadsheet-benchmark.json").write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print(json.dumps(result["summary"], indent=1))
    print("cross-format equivalent:", equivalent)


if __name__ == "__main__":
    main()
