"""Summarize the voice-intelligence-final browser sessions (Chromium fake microphone, synthetic voices).

Latency uses the same definition as the earlier baseline (evaluation/summarize_live_voice.py): endpoint wait + server
pipeline + reply-received-to-speech-start, per supplier turn that produced speech. Also reports the per-stage
breakdown, gate coverage and outcomes. Reads test_data/results/logs/voice_intelligence_final/*_session.json.

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/voice-intelligence-final/summarize_browser_sessions.py
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOGS = HERE.parents[2] / "test_data" / "results" / "logs" / "voice_intelligence_final"
BASELINE = HERE.parent / "final-sprint" / "voice-live-sessions.json"


def pct(values, q):
    values = sorted(value for value in values if value is not None)
    if not values:
        return None
    k = (len(values) - 1) * q
    low, high = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[low] + (values[high] - values[low]) * (k - low), 1)


def main():
    sessions, turns = [], []
    for path in sorted(LOGS.glob("*_session.json")):
        session = json.loads(path.read_text(encoding="utf-8"))
        started = {row["response_id"]: row for row in session.get("speech_events") or [] if row.get("phase") == "started"}
        responses = session.get("responses") or []
        for response in responses:
            if response.get("turn") is None:
                continue
            turn = next((row for row in session["turns"] if row.get("n") == response["turn"]), {})
            timings = response.get("timings") or {}
            speech = started.get(response["response_id"]) or {}
            endpoint = float((turn.get("client") or {}).get("endpoint_ms") or 0) or None
            row = {"session": path.stem, "turn": response["turn"], "endpoint_ms": endpoint,
                   "transcription_ms": timings.get("transcription_ms"), "reasoning_ms": timings.get("reasoning_ms"),
                   "phrasing_ms": timings.get("phrasing_ms"), "checks_ms": timings.get("financial_validation_ms"),
                   "guard_ms": timings.get("guard_ms"), "server_total_ms": timings.get("server_total_ms"),
                   "tts_start_ms": speech.get("tts_start_ms"), "interpretation": (turn.get("interpretation") or {}).get("source")}
            if row["tts_start_ms"] is not None and endpoint is not None:
                row["response_ms"] = endpoint + (row["server_total_ms"] or 0) + row["tts_start_ms"]
            turns.append(row)
        gated = [row for row in responses]
        sessions.append({"session": path.stem, "language": session.get("language"), "supplier": session.get("supplier_id"),
                         "turns": len(session.get("turns") or []), "ignored_segments": len(session.get("ignored_segments") or []),
                         "replies": len(gated),
                         "replies_all_checks_and_guard": sum(1 for row in gated if row.get("approved") and (row.get("checks") or {}).get("guard", {}).get("status") == "safe"
                                                             and all((row.get("checks") or {}).get(key, {}).get("status") != "failed" for key in ("grounding", "financial", "policy", "authority"))),
                         "speech_hash_matches": f"{sum(1 for row in session.get('speech_events') or [] if row.get('phase') == 'ended' and row.get('hash_matches'))}/"
                                                f"{sum(1 for row in session.get('speech_events') or [] if row.get('phase') == 'ended')}",
                         "phrased_replies": sum(1 for row in gated if (row.get("phrasing") or {}).get("used")),
                         "outcome": session.get("outcome"), "revision": ((session.get("verification") or {}).get("revision") or {}).get("status")})
    keys = ("endpoint_ms", "transcription_ms", "reasoning_ms", "phrasing_ms", "checks_ms", "guard_ms", "server_total_ms",
            "tts_start_ms", "response_ms")
    summary = {key: {"median": pct([row[key] for row in turns if key in row], 0.5), "p95": pct([row[key] for row in turns if key in row], 0.95),
                     "n": sum(1 for row in turns if row.get(key) is not None)} for key in keys}
    baseline = None
    if BASELINE.exists():
        old = json.loads(BASELINE.read_text(encoding="utf-8"))
        baseline = (old.get("summary") or {}).get("response_ms_endpoint_to_speech")
    payload = {"method": "Real Chromium, fake microphone playing synthetic supplier speech; live SIE Whisper, live reasoning "
                         "(DeepSeek-V4.1-Flash on SIE), live phrasing (gpt-oss-120b on Groq), live SIE Qwen3Guard, browser "
                         "speechSynthesis. Not human speakers.",
               "latency_definition": "endpoint wait + server pipeline + reply-received-to-speech-start",
               "summary": summary, "baseline_fixed_template_architecture": baseline,
               "sessions": sessions, "turns": turns}
    (HERE / "browser-audio-sessions.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"summary": summary, "baseline": baseline, "sessions": sessions}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
