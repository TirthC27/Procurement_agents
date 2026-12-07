"""Final-sprint voice transcription benchmark on the controlled synthetic dataset (live SIE calls).

Compares, on identical audio: SIE Whisper large-v3-turbo without a prompt, SIE Whisper with the same vocabulary
prompt the live negotiation sends (params.instruction), and SIE Parakeet TDT 0.6B v3. Each transcript is parsed by
the same deterministic parser the negotiation uses, and the commercial facts are compared with the labels.

The existing Vapi live transcriber (Deepgram Nova-3) cannot be called directly: no Deepgram key is configured, and
Vapi exposes it only inside a live call. It is reported as not measured on this dataset.

Usage (from backend): .venv/Scripts/python.exe -m evaluation.run_voice_stt [--limit N]
Writes evaluation/final-sprint/voice-stt-benchmark.json (new artifact; nothing existing is overwritten).
"""
import argparse
import json
import re
import statistics
from decimal import Decimal
from pathlib import Path
from time import perf_counter

from dotenv import load_dotenv

load_dotenv()

import voice_negotiation as vn  # noqa: E402
from demo_models import DemoModels, ModelFailure  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "test_data" / "voice_benchmark"
OUT = Path(__file__).resolve().parent / "final-sprint"
PROMPTS = {
    "en": "Konkan Industrial Supply. Deccan Copper Works. Cable 01, 4 sq mm FRLS cable, CBL-4-FRLS. 100 metres. Price in "
          "rupees per metre, including GST or excluding GST, 18 percent GST, delivery days, payment days, after accepted "
          "delivery and invoice.",
    "hinglish": "Konkan Industrial Supply. Cable 01, 4 sq mm FRLS cable. 100 metre. Rate rupaye per metre, GST alag ya GST "
                "ke saath, delivery din, payment din.",
    "hi": "कोंकण इंडस्ट्रियल सप्लाई। केबल 01, 4 वर्ग मिलीमीटर एफआरएलएस केबल। 100 मीटर। दाम रुपये प्रति मीटर, जीएसटी सहित या "
          "जीएसटी अलग, 18 प्रतिशत जीएसटी, डिलीवरी दिन, भुगतान दिन।",
}
CONFIGS = {
    "sie_whisper": {"model": "openai/whisper-large-v3-turbo", "prompt": False},
    "sie_whisper_prompt": {"model": "openai/whisper-large-v3-turbo", "prompt": True},
    "sie_parakeet": {"model": "nvidia/parakeet-tdt-0.6b-v3", "prompt": False},
}
PRICE_PER_MINUTE = {"openai/whisper-large-v3-turbo": 0.00276, "nvidia/parakeet-tdt-0.6b-v3": 0.00075}


def words(text):
    """Normalized word sequence with every spoken number replaced by its digits (fair WER across digit/word styles)."""
    out = []
    for clause in vn.clauses(text):
        toks = vn.tokens(clause.replace("₹", " rupees "))
        spans = {number["start"]: number for number in vn.numbers(toks)}
        index = 0
        while index < len(toks):
            if index in spans:
                out.append(format(spans[index]["value"].normalize(), "f"))
                index = spans[index]["end"]
                continue
            token = {"rs": "rupees", "rupee": "rupees", "%": "percent", "metres": "metre", "meters": "metre", "meter": "metre"}.get(toks[index], toks[index])
            if token not in {"/", "."}:
                out.append(token.strip("."))
            index += 1
    return [word for word in out if word]


def wer(reference, hypothesis):
    ref, hyp = words(reference), words(hypothesis)
    rows = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        previous, rows[0] = rows[:], i
        for j, h in enumerate(hyp, 1):
            rows[j] = min(previous[j] + 1, rows[j - 1] + 1, previous[j - 1] + (r != h))
    return rows[-1] / max(1, len(ref))


def facts(text, pending):
    parsed = vn.parse_turn(text, pending)
    amount = parsed["amounts"][-1] if parsed["amounts"] else None
    folded = vn.fold(text)
    return {
        "amount": format(amount["value"].normalize(), "f") if amount else None,
        "basis": amount["basis"] if amount else None,
        "definite": bool(amount and amount["basis"] in ("unit", "total") and not amount["colloquial"] and not amount["approximate"])
        if amount else None,
        "includes_gst": parsed["includes_gst"], "gst_pct": format(parsed["gst_pct"].normalize(), "f") if parsed["gst_pct"] is not None else None,
        "delivery": [format(Decimal(parsed["delivery"]["count"]).normalize(), "f"), parsed["delivery"]["unit"]] if parsed["delivery"] else None,
        "payment": format(Decimal(parsed["payment"]["count"]).normalize(), "f") if parsed["payment"] else None,
        "affirm": parsed["affirm"],
        "supplier_names": [name for name in ("konkan", "deccan") if name in folded],
        "product_terms": [term for term in ("cable 01", "frls") if term in folded.replace("cable 1", "cable 01")],
    }


FIELDS = ("amount", "basis", "includes_gst", "gst_pct", "delivery", "payment", "affirm", "supplier", "product", "definite")


def score(label, got):
    checks = {}
    for field in FIELDS:
        if field not in label:
            continue
        expected = label[field]
        if field == "amount":
            checks[field] = got["amount"] is not None and Decimal(got["amount"]) == Decimal(expected)
        elif field == "supplier":
            checks[field] = expected in got["supplier_names"]
        elif field == "product":
            checks[field] = all(term in got["product_terms"] for term in expected)
        elif field == "definite":
            if "amount" in label:
                checks[field] = got["definite"] is expected
        else:
            checks[field] = got[field] == expected
    return checks


def percentile(values, q):
    values = sorted(values)
    if not values:
        return None
    k = (len(values) - 1) * q
    lower, upper = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[lower] + (values[upper] - values[lower]) * (k - lower), 1)


def rescore(source, target):
    """Re-parse the transcripts of an earlier run with the current parser (no new inference; latencies unchanged)."""
    payload = json.loads(source.read_text(encoding="utf-8"))
    labels = {row["id"]: row for row in json.loads((DATA / "labels.json").read_text(encoding="utf-8"))}
    for row in payload["results"]:
        if "transcript" in row:
            clip = labels[row["clip"]]
            row["facts"] = facts(row["transcript"], clip["pending"])
            row["checks"] = score(clip["labels"], row["facts"])
            row["wer"] = round(wer(clip["text"], row["transcript"]), 4)
    payload["summary"] = summaries(payload["results"], list(payload["summary"]))
    payload["rescored_from"] = source.name
    payload["note"] = "Same audio and transcripts as the source run; only the deterministic parser changed."
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(payload["summary"], indent=1, ensure_ascii=False))


def summaries(results, configs):
    summary = {}
    for config in configs:
        rows = [row for row in results if row["config"] == config and "checks" in row]
        failures = [row for row in results if row["config"] == config and "error" in row]
        field_totals = {}
        for row in rows:
            for field, ok in row["checks"].items():
                total = field_totals.setdefault(field, [0, 0])
                total[0] += int(ok)
                total[1] += 1
        audio_minutes = sum(row["audio_seconds"] for row in rows) / 60
        by_language = {}
        for language in ("en", "hi", "hinglish"):
            subset = [row for row in rows if row["language"] == language]
            if subset:
                by_language[language] = {"clips": len(subset), "all_facts_correct": sum(1 for row in subset if all(row["checks"].values())),
                                         "median_wer": round(statistics.median(row["wer"] for row in subset), 4)}
        critical = [ok for row in rows for field, ok in row["checks"].items()
                    if field in ("amount", "basis", "includes_gst", "gst_pct", "delivery", "payment")]
        summary[config] = {
            "model": CONFIGS[config]["model"], "prompt": CONFIGS[config]["prompt"], "clips": len(rows), "provider_failures": len(failures),
            "clips_with_every_labelled_fact_correct": sum(1 for row in rows if all(row["checks"].values())),
            "critical_commercial_fields_correct": f"{sum(critical)}/{len(critical)}",
            "field_accuracy": {field: f"{ok}/{n}" for field, (ok, n) in field_totals.items()},
            "median_wer": round(statistics.median(row["wer"] for row in rows), 4) if rows else None,
            "median_latency_ms": percentile([row["latency_ms"] for row in rows], 0.5),
            "p95_latency_ms": percentile([row["latency_ms"] for row in rows], 0.95),
            "audio_minutes": round(audio_minutes, 3),
            "sie_credits": sum(int((row.get("usage") or {}).get("credits_charged") or 0) for row in rows),
            "estimated_cost_usd_list_price": round(audio_minutes * PRICE_PER_MINUTE[CONFIGS[config]["model"]], 5),
            "by_language": by_language,
            "errors": sorted({row["error"][:160] for row in failures})[:3],
        }
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int)
    parser.add_argument("--configs", default=",".join(CONFIGS))
    parser.add_argument("--rescore")
    args = parser.parse_args()
    if args.rescore:
        rescore(OUT / args.rescore, OUT / args.rescore.replace(".json", "-rescored.json"))
        return
    labels = json.loads((DATA / "labels.json").read_text(encoding="utf-8"))[:args.limit]
    trace = []
    models = DemoModels(trace.append)
    results = []
    for config in args.configs.split(","):
        spec = CONFIGS[config]
        unavailable = None
        for clip in labels:
            audio = (DATA / "audio" / f"{clip['id']}.wav").read_bytes()
            seconds = (len(audio) - 44) / 32000
            prompt = PROMPTS[clip["language"]] if spec["prompt"] else None
            started = perf_counter()
            row = {"config": config, "model": spec["model"], "clip": clip["id"], "language": clip["language"],
                   "variant": clip["variant"], "audio_seconds": round(seconds, 2)}
            if unavailable:
                row.update(error=unavailable)
                results.append(row)
                continue
            try:
                before = len(trace)
                transcript = models.transcribe(audio, "wav", f"STT benchmark · {config} · {clip['id']}", prompt=prompt,
                                               model=spec["model"], cached=False)
                row["latency_ms"] = round((perf_counter() - started) * 1000, 1)
                entry = next((item for item in trace[before:] if item.get("status") == "completed"), {})
                row["request_id"] = entry.get("request_id")
                row["usage"] = entry.get("usage")
                row["transcript"] = transcript["text"]
                got = facts(transcript["text"], clip["pending"])
                row["facts"] = got
                row["checks"] = score(clip["labels"], got)
                row["wer"] = round(wer(clip["text"], transcript["text"]), 4)
            except ModelFailure as error:
                row.update(error=str(error), latency_ms=round((perf_counter() - started) * 1000, 1))
                if "HTTP 4" in str(error) and clip is labels[0]:
                    unavailable = f"Model unavailable on SIE: {error}"
            results.append(row)
            print(config, clip["id"], row.get("latency_ms"), (row.get("transcript") or row.get("error") or "")[:90])
    summary = summaries(results, args.configs.split(","))
    OUT.mkdir(exist_ok=True)
    payload = {"dataset": "test_data/voice_benchmark (Windows OneCore en-IN/hi-IN synthetic speech, ffmpeg variants)",
               "clips": len(labels), "method": "One SIE /v1/extract request per clip, sequential, no cache. Facts parsed by "
                                                "voice_negotiation.parse_turn with the clip's pending question.",
               "not_measured": {"deepgram_nova3_via_vapi": "No Deepgram key; Vapi runs it only inside a live call."},
               "summary": summary, "results": results}
    (OUT / "voice-stt-benchmark.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
