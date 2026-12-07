"""Speech-to-text benchmark for the live negotiation (voice-intelligence-final). Live provider calls, no cache.

Clips: the 63 labelled clips of test_data/voice_benchmark (unchanged) + 28 failure-oriented fixtures in
test_data/voice_benchmark/failure_fixtures (15 vs 150, 127 vs 150, 108 vs 180, corrections, slow speech, a mid-sentence
pause, silence, low-level noise, buyer echo, noisy speech, Hindi, Hinglish). All synthetic voices.

Configurations (identical audio):
  sie_none      SIE Whisper large-v3-turbo, no prompt
  sie_minimal   SIE Whisper with a minimal vocabulary prompt (a few words; no product codes or descriptions)
  sie_current   SIE Whisper with the long prompt the failed session used (supplier name, alias, spec, SKU, terms)
  groq_v3       Groq whisper-large-v3 (verbose_json; no prompt)
  groq_turbo    Groq whisper-large-v3-turbo (verbose_json; no prompt)

Scores: critical commercial fields (amount, basis, GST, delivery, payment, numbers), yes/no, product/supplier terms,
WER, repetition/prompt-echo hallucinations, false speech on no-speech clips (raw model, and after the pipeline's
audio gate + transcript checks), echo detection, latency.

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/voice-intelligence-final/run_stt_benchmark.py [--configs ...]
"""
import argparse
import base64
import json
import os
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from time import perf_counter, sleep

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")

import requests  # noqa: E402

import voice_audio  # noqa: E402
import voice_negotiation as vn  # noqa: E402
from demo_models import DemoModels, ModelFailure  # noqa: E402
from evaluation.run_voice_stt import facts, score, wer  # noqa: E402

DATA = ROOT / "test_data" / "voice_benchmark"
FIX = DATA / "failure_fixtures"
MINIMAL = {"en": "Rupees, GST, per metre, FRLS.", "hinglish": "Rupaye, GST, per metre.", "hi": "रुपये, जीएसटी, प्रति मीटर।"}
CURRENT = {  # exactly the shape of routes/negotiation_voice.whisper_prompt before this change
    "en": "Deccan Copper Works. Cable 01, 4 sq mm FRLS cable, CBL-4-FRLS. 100 metres. Price in rupees per metre, including "
          "GST or excluding GST, 18 percent GST, delivery days, payment days, after accepted delivery and invoice.",
    "hi": "डेक्कन कॉपर वर्क्स। Cable 01, 4 sq mm FRLS cable, CBL-4-FRLS। 100 मीटर। दाम रुपये प्रति मीटर, जीएसटी सहित या "
          "जीएसटी अलग, 18 प्रतिशत जीएसटी, डिलीवरी दिन, भुगतान दिन।",
}
CURRENT["hinglish"] = CURRENT["en"]
CONFIGS = {"sie_none": ("sie", None), "sie_minimal": ("sie", MINIMAL), "sie_current": ("sie", CURRENT),
           "groq_v3": ("groq", "whisper-large-v3"), "groq_turbo": ("groq", "whisper-large-v3-turbo")}
GROQ_PER_HOUR = {"whisper-large-v3": 0.111, "whisper-large-v3-turbo": 0.04}
SIE_PER_MINUTE = 0.00276
BUYER_ECHO_SOURCE = ["What's your best price per metre for 100 metres?",
                     "Hi, I'm calling from BidTrust about Cable 01, the 4 square millimetre FRLS cable. What's your best price for 100 metres?"]


def clips():
    rows = []
    for row in json.loads((DATA / "labels.json").read_text(encoding="utf-8")):
        rows.append({**row, "set": "existing-63", "path": DATA / "audio" / f"{row['id']}.wav"})
    for row in json.loads((FIX / "labels.json").read_text(encoding="utf-8")):
        rows.append({**row, "set": "failure-fixtures", "path": FIX / "audio" / f"{row['id']}.wav"})
    return rows


def groq_transcribe(model, audio):
    key = os.getenv("GROQ_API_KEY", "").strip()
    for attempt in range(8):
        response = requests.post("https://api.groq.com/openai/v1/audio/transcriptions",
                                 headers={"Authorization": f"Bearer {key}"},
                                 files={"file": ("turn.wav", audio, "audio/wav")},
                                 data={"model": model, "response_format": "verbose_json", "temperature": "0"}, timeout=60)
        if response.status_code == 429:
            sleep(min(30, float(response.headers.get("retry-after") or 5) + 0.5))
            continue
        if not response.ok:
            raise ModelFailure(f"Groq transcription HTTP {response.status_code}")
        body = response.json()
        segments = body.get("segments") or []
        return {"text": (body.get("text") or "").strip(), "language": body.get("language"),
                "no_speech_prob": max((segment.get("no_speech_prob") or 0) for segment in segments) if segments else None,
                "avg_logprob": min((segment.get("avg_logprob") or 0) for segment in segments) if segments else None}
    raise ModelFailure("Groq transcription rate limited")


def extra_checks(label, text):
    """Labels specific to the failure fixtures."""
    out = {}
    parsed = vn.parse_turn(text or "", label.get("_pending"))
    said = vn.spoken_numbers(text or "")
    if "numbers" in label:
        out["numbers"] = all(vn._dec(value) in said for value in label["numbers"])
    if "deny" in label:
        out["deny"] = bool(parsed["deny"] or parsed.get("objection")) is label["deny"]
    if "delivery" in label and isinstance(label["delivery"], list):
        got = parsed["delivery"]
        out["delivery"] = bool(got) and vn._dec(got["count"]) == vn._dec(label["delivery"][0]) and got["unit"] == label["delivery"][1]
    if "payment" in label and isinstance(label["payment"], str):
        got = parsed["payment"]
        out["payment"] = bool(got) and vn._dec(got["count"]) == vn._dec(label["payment"])
    return out


def run_one(models, config, clip):
    provider, spec = CONFIGS[config]
    audio = clip["path"].read_bytes()
    stats = voice_audio.audio_stats(audio)
    row = {"config": config, "clip": clip["id"], "set": clip["set"], "language": clip["language"],
           "variant": clip.get("variant"), "audio_seconds": round(stats.get("duration_ms", 0) / 1000, 2),
           "voiced_ms": stats.get("voiced_ms"), "rms_dbfs": stats.get("rms_dbfs")}
    prompt = spec.get(clip["language"]) if provider == "sie" and spec else None
    started = perf_counter()
    try:
        if provider == "sie":
            result = models.transcribe(audio, "wav", f"STT final · {config} · {clip['id']}", prompt=prompt, cached=False)
        else:
            result = groq_transcribe(spec, audio)
        row["latency_ms"] = round((perf_counter() - started) * 1000, 1)
        row["transcript"] = result["text"]
        for key in ("no_speech_prob", "avg_logprob", "language"):
            if result.get(key) is not None:
                row["stt_" + key] = result[key]
    except ModelFailure as error:
        row["latency_ms"] = round((perf_counter() - started) * 1000, 1)
        row["error"] = str(error)[:200]
        row["transcript"] = ""
    return score_row(row, clip, stats, prompt)


def score_row(row, clip, stats, prompt):
    """Score one transcript (also used to re-score stored transcripts after a parser change, without inference)."""
    text = row["transcript"]
    labels = clip["labels"]
    looped = voice_audio.repetition(text) if text else None
    row["repetition"] = looped
    row["prompt_echo"] = voice_audio.prompt_echo(text, prompt) if text else False
    gate = voice_audio.audio_gate(stats)
    check = voice_audio.transcript_check(text, stats, prompt, BUYER_ECHO_SOURCE) if text else {"valid": False, "action": "ignore"}
    row["pipeline"] = {"audio_gate": gate, "transcript_check": check}
    row["pipeline_blocked"] = bool(gate) or not check["valid"]
    if labels.get("no_speech"):
        row["checks"] = {"no_false_speech_raw": not (text and voice_audio.content_words(text)),
                         "no_false_speech_pipeline": row["pipeline_blocked"]}
        return row
    if labels.get("echo"):
        row["checks"] = {"echo_blocked_pipeline": row["pipeline_blocked"]}
        return row
    standard = {key: value for key, value in labels.items() if key in ("amount", "basis", "includes_gst", "gst_pct", "delivery",
                                                                       "payment", "affirm", "supplier", "product", "definite")
                and not (key == "delivery" and isinstance(value, list) and clip["set"] == "failure-fixtures")
                and not (key == "payment" and isinstance(value, str))}
    checks = score(standard, facts(text, clip["pending"])) if text else {key: False for key in standard}
    checks.update(extra_checks({**labels, "_pending": clip["pending"]}, text))
    if clip.get("text"):
        row["wer"] = round(wer(clip["text"], text), 4) if text else 1.0
    row["checks"] = checks
    row["pipeline_wrongly_blocked"] = row["pipeline_blocked"]
    return row


def pct(values, q):
    values = sorted(value for value in values if value is not None)
    if not values:
        return None
    k = (len(values) - 1) * q
    low, high = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[low] + (values[high] - values[low]) * (k - low), 1)


CRITICAL = ("amount", "basis", "includes_gst", "gst_pct", "delivery", "payment", "numbers", "deny", "affirm", "definite")


def summarize(rows):
    out = {}
    for config in CONFIGS:
        mine = [row for row in rows if row["config"] == config]
        if not mine:
            continue
        speech = [row for row in mine if "wer" in row or ("checks" in row and not any(k.startswith("no_false") or k.startswith("echo")
                                                                                    for k in row["checks"]))]
        critical = [ok for row in speech for key, ok in row["checks"].items() if key in CRITICAL]
        amount = [row["checks"]["amount"] for row in speech if "amount" in row["checks"]]
        product = [ok for row in speech for key, ok in row["checks"].items() if key in ("product", "supplier")]
        silence = [row for row in mine if "no_false_speech_raw" in (row.get("checks") or {})]
        echo = [row for row in mine if "echo_blocked_pipeline" in (row.get("checks") or {})]

        def by(subset_filter):
            subset = [row for row in speech if subset_filter(row)]
            values = [ok for row in subset for key, ok in row["checks"].items() if key in CRITICAL]
            return f"{sum(values)}/{len(values)}"

        audio_seconds = sum(row["audio_seconds"] for row in mine)
        provider, spec = CONFIGS[config]
        out[config] = {
            "clips": len(mine), "errors": sum(1 for row in mine if row.get("error")),
            "critical_field_accuracy": f"{sum(critical)}/{len(critical)}",
            "monetary_value_accuracy": f"{sum(amount)}/{len(amount)}",
            "product_supplier_terms": f"{sum(product)}/{len(product)}",
            "critical_existing_63": by(lambda row: row["set"] == "existing-63"),
            "critical_failure_fixtures": by(lambda row: row["set"] == "failure-fixtures"),
            "critical_en": by(lambda row: row["language"] == "en"), "critical_hi": by(lambda row: row["language"] == "hi"),
            "critical_hinglish": by(lambda row: row["language"] == "hinglish"),
            "repetition_or_prompt_echo_transcripts": sum(1 for row in mine if row.get("repetition") or row.get("prompt_echo")),
            "false_speech_on_no_speech_clips_raw": f"{sum(1 for row in silence if not row['checks']['no_false_speech_raw'])}/{len(silence)}",
            "false_speech_after_pipeline_checks": f"{sum(1 for row in silence if not row['checks']['no_false_speech_pipeline'])}/{len(silence)}",
            "no_speech_transcripts": {row["clip"]: row["transcript"][:120] for row in silence},
            "echo_blocked_by_pipeline": f"{sum(1 for row in echo if row['checks']['echo_blocked_pipeline'])}/{len(echo)}",
            "echo_transcripts": {row["clip"]: row["transcript"][:120] for row in echo},
            "speech_wrongly_blocked_by_pipeline": sum(1 for row in speech if row.get("pipeline_wrongly_blocked")),
            "median_wer": round(statistics.median([row["wer"] for row in speech if "wer" in row]), 4) if speech else None,
            "median_latency_ms": pct([row["latency_ms"] for row in mine if not row.get("error")], 0.5),
            "p95_latency_ms": pct([row["latency_ms"] for row in mine if not row.get("error")], 0.95),
            "audio_minutes": round(audio_seconds / 60, 2),
            "estimated_cost_usd": round(audio_seconds / 60 * SIE_PER_MINUTE, 5) if provider == "sie"
            else round(audio_seconds / 3600 * GROQ_PER_HOUR[spec], 5),
        }
    return out


def rescore(source, target):
    payload = json.loads((HERE / source).read_text(encoding="utf-8"))
    by_id = {clip["id"]: clip for clip in clips()}
    rows = []
    for row in payload["results"]:
        clip = by_id[row["clip"]]
        provider, spec = CONFIGS[row["config"]]
        prompt = spec.get(clip["language"]) if provider == "sie" and spec else None
        stats = voice_audio.audio_stats(clip["path"].read_bytes())
        base = {key: value for key, value in row.items() if key not in ("checks", "pipeline", "pipeline_blocked", "repetition",
                                                                         "prompt_echo", "wer", "pipeline_wrongly_blocked")}
        rows.append(score_row(base, clip, stats, prompt))
    payload.update(results=rows, summary=summarize(rows), rescored_from=source,
                   note="Same audio and transcripts as the source run (latencies unchanged); parser and checks re-applied.")
    (HERE / target).write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(payload["summary"], indent=1, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--configs", default=",".join(CONFIGS))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--out", default="stt-benchmark.json")
    parser.add_argument("--rescore")
    args = parser.parse_args()
    if args.rescore:
        rescore(args.rescore, args.out)
        return
    items = clips()[:args.limit] if args.limit else clips()
    trace = []
    models = DemoModels(trace.append)
    rows = []
    for config in args.configs.split(","):
        workers = 3 if CONFIGS[config][0] == "sie" else 2
        started = perf_counter()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            rows += list(pool.map(lambda clip: run_one(models, config, clip), items))
        print(config, f"{perf_counter() - started:.0f}s", json.dumps(summarize(rows).get(config), ensure_ascii=False)[:300], flush=True)
    payload = {"clips": len(items), "datasets": ["test_data/voice_benchmark (63 clips)", "test_data/voice_benchmark/failure_fixtures (28 clips)"],
               "voices": "Windows OneCore en-IN Heera/Ravi, hi-IN Kalpana/Hemant (synthetic), ffmpeg variants; no human recordings",
               "method": "One request per clip per configuration, 2-3 concurrent, no cache. Facts parsed by voice_negotiation.parse_turn. "
                         "Pipeline columns apply voice_audio.audio_gate and voice_audio.transcript_check exactly as the live route does.",
               "summary": summarize(rows), "results": rows}
    (HERE / args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(payload["summary"], indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
