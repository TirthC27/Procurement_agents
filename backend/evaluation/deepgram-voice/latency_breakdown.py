"""Per-turn latency breakdown of a stored browser session export (test_data/results/logs/deepgram_voice/*_session.json).
Usage (from backend): .venv/Scripts/python.exe evaluation/deepgram-voice/latency_breakdown.py <session.json> [...]
"""
import json
import sys
from datetime import datetime


def at(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def main():
    for name in sys.argv[1:]:
        session = json.load(open(name, encoding="utf-8"))
        print(f"== {name}")
        tts = {row.get("response_id"): row for row in session.get("tts_events") or [] if row.get("phase") in ("completed", "aborted")}
        started = {row["response_id"]: row for row in session.get("speech_events") or [] if row.get("phase") == "started"}
        for response in session.get("responses") or []:
            timing = response.get("timings") or {}
            if not timing:
                continue
            turn = next((row for row in session["turns"] if row.get("n") == response.get("turn")), {})
            event = started.get(response["response_id"]) or {}
            synth = tts.get(response["response_id"]) or {}
            spec = timing.get("speculative") or {}
            print(f"turn {response.get('turn')}: total {event.get('response_latency_ms')} ms | eot {turn.get('stt', {}).get('eot_ms')}"
                  f" | server {timing.get('server_total_ms')} (agent {timing.get('reasoning_ms')}, guard {timing.get('guard_ms')})"
                  f" | draft {spec.get('used')} head {spec.get('head_start_ms')} wait {spec.get('wait_ms')} {spec.get('discarded') or ''}"
                  f" | tts first byte {synth.get('first_byte_ms')} | browser first audio {event.get('first_audio_ms')}"
                  f" | {turn.get('text', '')[:60]!r}")


if __name__ == "__main__":
    main()
