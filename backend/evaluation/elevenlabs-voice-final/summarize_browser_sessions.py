"""End-to-end latency and provider usage of the browser negotiation runs (test_data/results/logs/elevenlabs_voice_final).

Per supplier turn: supplier stops speaking (capture end minus the endpoint silence) -> endpoint -> upload + server
(transcription, agent reasoning, checks, Guard) -> ElevenLabs first audio -> browser playback start. The definition matches
the earlier baselines (endpoint wait + server pipeline + reply-to-speech start).

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/elevenlabs-voice-final/summarize_browser_sessions.py
"""
import json
import statistics
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOGS = HERE.parents[2] / "test_data" / "results" / "logs" / "elevenlabs_voice_final"


def iso(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None


def pct(values, q):
    values = sorted(values)
    if not values:
        return None
    k = (len(values) - 1) * q
    low, high = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[low] + (values[high] - values[low]) * (k - low))


rows, sessions = [], {}
for path in sorted(LOGS.glob("*_session.json")):
    session = json.loads(path.read_text(encoding="utf-8"))
    name = path.stem.replace("_session", "")
    responses = {row["response_id"]: row for row in session.get("responses") or []}
    by_turn = {row.get("turn"): row for row in session.get("responses") or [] if row.get("turn")}
    started = {row["response_id"]: row for row in session.get("speech_events") or [] if row.get("phase") == "started"}
    tts = {}
    for row in session.get("tts_events") or []:
        if row.get("phase") in ("completed", "aborted"):
            tts[row["response_id"]] = row
    for turn in session.get("turns") or []:
        response = by_turn.get(turn["n"])
        client = turn.get("client") or {}
        if not response or not client.get("capture_ended_at"):
            continue
        event = started.get(response["response_id"])
        stop = iso(client["capture_ended_at"])
        endpoint = float(client.get("endpoint_ms") or 0)
        timings = response.get("timings") or {}
        row = {"run": name, "turn": turn["n"], "endpoint_ms": endpoint,
               "transcription_ms": timings.get("transcription_ms"), "reasoning_ms": timings.get("reasoning_ms"),
               "guard_ms": timings.get("guard_ms"), "server_ms": timings.get("server_total_ms"),
               "tts_first_byte_ms": (tts.get(response["response_id"]) or {}).get("first_byte_ms"),
               "agent_calls": len(((turn.get("interpretation") or {}).get("calls")) or []), "action": (response.get("action") or {}).get("kind")}
        if event and event.get("started_at"):
            row["supplier_stop_to_buyer_audio_ms"] = round((iso(event["started_at"]) - stop).total_seconds() * 1000 + endpoint)
        rows.append(row)
    chars = sum(row.get("chars") or 0 for row in session.get("tts_events") or [] if row.get("phase") == "requested")
    sessions[name] = {"turns": len(session.get("turns") or []), "replies": len(responses), "tts_requests": sum(
        1 for row in session.get("tts_events") or [] if row.get("phase") == "requested"), "tts_characters": chars,
                      "tts_models": sorted({row.get("model") for row in session.get("tts_events") or [] if row.get("model")}),
                      "tts_voices": sorted({row.get("voice_id") for row in session.get("tts_events") or [] if row.get("voice_id")}),
                      "stt": sorted({(turn.get("stt") or {}).get("model") or "" for turn in session.get("turns") or []}),
                      "agent_models": sorted({(turn.get("interpretation") or {}).get("model") or (turn.get("interpretation") or {}).get("source")
                                              for turn in session.get("turns") or []}),
                      "outcome": session.get("outcome"), "revision": (session.get("verification") or {}).get("revision", {}).get("status")}

metrics = {}
for key in ("supplier_stop_to_buyer_audio_ms", "endpoint_ms", "transcription_ms", "reasoning_ms", "guard_ms", "server_ms", "tts_first_byte_ms"):
    values = [row[key] for row in rows if row.get(key) is not None]
    metrics[key] = {"n": len(values), "median": pct(values, 0.5), "p95": pct(values, 0.95)}
out = {"definition": __doc__, "metrics": metrics, "sessions": sessions, "turns": rows,
       "baselines": {"fixed_template_median_ms": 3900, "deepseek_plus_gpt_oss_wording_median_ms": 6700}}
(HERE / "browser-latency.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
print(json.dumps(metrics, indent=1))
print(json.dumps(sessions, indent=1))
