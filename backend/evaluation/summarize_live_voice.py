"""Live-audio voice sessions (Chromium fake microphone) of the final sprint: latency, gate coverage and outcomes.

Reads the stored negotiation sessions; no inference runs. Turn timings are measured by the server (SIE Whisper, parse,
policy, financial validation, SIE Qwen3Guard) and by the browser (endpoint wait, speech start after the reply).

Usage (from backend): .venv/Scripts/python.exe -m evaluation.summarize_live_voice <session_id> [...]
Writes evaluation/final-sprint/voice-live-sessions.json.
"""
import json
import sys
from pathlib import Path

from database import get_db

OUT = Path(__file__).resolve().parent / "final-sprint" / "voice-live-sessions.json"


def pct(values, q):
    values = sorted(value for value in values if value is not None)
    if not values:
        return None
    k = (len(values) - 1) * q
    return round(values[int(k)] + (values[min(int(k) + 1, len(values) - 1)] - values[int(k)]) * (k - int(k)), 1)


def main(ids):
    db = get_db()
    sessions, turns = [], []
    for session_id in ids:
        session = db.negotiation_sessions.find_one({"_id": session_id})
        responses = session.get("responses") or []
        speech = [row for row in session.get("speech_events") or [] if row.get("phase") == "started"]
        for response in responses:
            if not response.get("turn"):
                continue
            turn = next(row for row in session["turns"] if row["n"] == response["turn"])
            started = next((row for row in speech if row["response_id"] == response["response_id"]), {})
            timings = response.get("timings") or {}
            turns.append({"session": session_id, "language": session["language"], "turn": response["turn"],
                          "endpoint_ms": float((turn.get("client") or {}).get("endpoint_ms") or 0) or None,
                          "transcription_ms": timings.get("transcription_ms"), "financial_validation_ms": timings.get("financial_validation_ms"),
                          "guard_ms": timings.get("guard_ms"), "server_total_ms": timings.get("server_total_ms"),
                          "tts_start_ms": started.get("tts_start_ms")})
        verification = session.get("verification") or {}
        sessions.append({"session_id": session_id, "tender_id": session["tender_id"], "supplier_id": session["supplier_id"],
                         "language": session["language"], "mode": session.get("mode"), "turns": len(session["turns"]),
                         "buyer_replies": len(responses),
                         "replies_approved_by_gate": sum(1 for row in responses if row.get("approved") and (row.get("guard") or {}).get("allowed")),
                         "fail_closed_replies": sum(1 for row in responses if row.get("fail_closed")),
                         "speech_hash_matches": sum(1 for row in speech if row.get("hash_matches")), "speech_started": len(speech),
                         "outcome": session.get("outcome"), "supplier_confirmed": session.get("supplier_confirmed"),
                         "counteroffers": [row["unit_inr"] for row in session.get("counteroffers") or []],
                         "reconciliation_agree": (verification.get("reconciliation") or {}).get("agree"),
                         "reconciliation_differences": (verification.get("reconciliation") or {}).get("differences"),
                         "revision": (verification.get("revision") or {}).get("status"),
                         "final_offer": verification.get("final_offer"),
                         "independent_transcription_ms": verification.get("sie_transcription_ms"),
                         "supplier_transcripts": [row["text"] for row in session["turns"]],
                         "buyer_replies_text": [row["text"] for row in responses]})
    keys = ("endpoint_ms", "transcription_ms", "financial_validation_ms", "guard_ms", "server_total_ms", "tts_start_ms")
    summary = {key: {"median": pct([row[key] for row in turns], 0.5), "p95": pct([row[key] for row in turns], 0.95),
                     "n": sum(1 for row in turns if row[key] is not None)} for key in keys}
    summary["response_ms_endpoint_to_speech"] = {
        "median": pct([sum(row[key] or 0 for key in ("endpoint_ms", "server_total_ms", "tts_start_ms")) for row in turns
                       if row["tts_start_ms"] is not None], 0.5),
        "p95": pct([sum(row[key] or 0 for key in ("endpoint_ms", "server_total_ms", "tts_start_ms")) for row in turns
                    if row["tts_start_ms"] is not None], 0.95),
        "note": "endpoint wait + server pipeline + reply-received-to-speech-start (upload time is inside tts_start_ms)"}
    summary["replies"] = sum(row["buyer_replies"] for row in sessions)
    summary["replies_through_gate"] = sum(row["replies_approved_by_gate"] for row in sessions)
    OUT.write_text(json.dumps({"method": __doc__, "summary": summary, "sessions": sessions, "turns": turns},
                              ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    ids = sys.argv[1:]
    if ids[:1] == ["--tenders"]:
        rows = get_db().negotiation_sessions.find({"tender_id": {"$in": ids[1:]}, "mode": "live_audio"}, {"_id": 1, "created_at": 1})
        ids = [row["_id"] for row in sorted(rows, key=lambda row: row["created_at"])]
    main(ids)
