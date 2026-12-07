"""Phrasing benchmark: natural wording of approved buyer actions (live provider calls).

For each distinct (action, language) produced by the deterministic engine on the conversation dataset, every candidate
model rewords the template; the rewording is accepted only if routes.negotiation_voice.check_phrasing passes (exact
commercial phrases kept verbatim, no other numbers, one question, correct script, no budget/award/other-supplier
wording, and every pre-speech check in voice_negotiation.validate). Measures acceptance rate and latency, and keeps
the texts for review.

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/voice-intelligence-final/run_phrasing_benchmark.py
"""
import argparse
import json
import statistics
import sys
from pathlib import Path
from time import perf_counter, sleep

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))

import run_reasoning_benchmark as rb  # noqa: E402  (loads .env)
import negotiation_intelligence as ni  # noqa: E402
import voice_negotiation as vn  # noqa: E402
from demo_models import DemoModels  # noqa: E402
from routes.negotiation_voice import PHRASED_ACTIONS, check_phrasing  # noqa: E402

MODELS = ["sie:deepseek-ai/DeepSeek-V4.1-Flash-1017", "groq-compact:openai/gpt-oss-120b",
          "sie:google/gemma-4-31B-it:h100-96k-hires-out8k-no-spec"]


def samples():
    seen, out = set(), []
    for case in rb.CASES:
        state = rb.build_state(case)
        state["turns"].append({"text": case["text"]})
        state["dialogue"].append({"role": "supplier", "text": case["text"]})
        action, template, meta = vn.respond(state, vn.parse_turn(case["text"], state["pending"], state["lines"]))
        key = (action["kind"], case["lang"])
        if action["kind"] in PHRASED_ACTIONS and key not in seen:
            seen.add(key)
            out.append((case["id"], state, action, template, meta))
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", default=",".join(MODELS))
    parser.add_argument("--out", default="phrasing-benchmark.json")
    args = parser.parse_args()
    models = DemoModels(lambda entry: None)
    items = samples()
    rows = []
    for spec in args.models.split(","):
        for case_id, state, action, template, meta in items:
            started = perf_counter()
            for _ in range(10):
                text, info = ni.phrase(models, state, action, template, meta.get("phrases") or [], meta["allowed"],
                                       f"phrasing bench · {case_id}", specs=[spec])
                if text is None and "rate limited" in str(info.get("error")):
                    sleep(6)
                    continue
                break
            ok, reasons = check_phrasing(text, action, meta, state, template) if text else (False, [info.get("error", "no output")])
            rows.append({"model": spec, "case": case_id, "language": state["language"], "action": action["kind"],
                         "template": template, "phrased": text, "accepted": ok, "reasons": reasons,
                         "latency_ms": info.get("latency_ms") or round((perf_counter() - started) * 1000, 1)})
        mine = [row for row in rows if row["model"] == spec]
        print(spec, f"{sum(row['accepted'] for row in mine)}/{len(mine)} accepted", flush=True)
    summary = {}
    for spec in args.models.split(","):
        mine = [row for row in rows if row["model"] == spec]
        latencies = sorted(row["latency_ms"] for row in mine if row["phrased"])
        summary[spec] = {"actions": len(mine), "accepted": f"{sum(row['accepted'] for row in mine)}/{len(mine)}",
                         "by_language": {lang: f"{sum(r['accepted'] for r in mine if r['language'] == lang)}/"
                                               f"{sum(1 for r in mine if r['language'] == lang)}" for lang in ("en", "hi", "hinglish")},
                         "median_latency_ms": statistics.median(latencies) if latencies else None,
                         "p95_latency_ms": latencies[int(0.95 * (len(latencies) - 1))] if latencies else None,
                         "rejection_reasons": sorted({reason[:90] for row in mine for reason in row["reasons"]})[:8]}
    payload = {"method": "One rewording per distinct (action, language) from the conversation dataset; accepted only if "
                         "check_phrasing passes. Rejected wordings fall back to the deterministic template in the live system.",
               "summary": summary, "results": rows}
    (HERE / args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
