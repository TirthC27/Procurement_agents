"""Existing live STT (Deepgram Nova-3 via Vapi) vs SIE Whisper on identical audio, from recorded browser calls.

Each completed Vapi browser call stored the live Vapi transcript (Deepgram, both speakers) and the post-call SIE
Whisper transcript of the supplier-only recording. No new inference runs. The supplier ("User") lines of the live
transcript are compared with the SIE transcript on every critical number (amounts, percentages, day counts).
There are no independent labels for these calls, so this reports agreement, not accuracy.

Usage (from backend): .venv/Scripts/python.exe -m evaluation.compare_live_stt
"""
import json
import re
from pathlib import Path

import voice_negotiation as vn
from database import get_db

OUT = Path(__file__).resolve().parent / "final-sprint" / "live-stt-agreement.json"


def main():
    db = get_db()
    rows = []
    for run in db.demo_runs.find({"voice.mode": "vapi-web-call", "state": "completed"},
                                 {"voice": 1, "created_at": 1, "trace": 1}):
        voice = run.get("voice") or {}
        live = (voice.get("call") or {}).get("vapi_transcript") or ""
        supplier_live = " ".join(re.sub(r"^\s*(?:User|Customer)\s*:\s*", "", line) for line in live.splitlines()
                                 if re.match(r"^\s*(?:User|Customer)\s*:", line))
        sie = (voice.get("supplier_transcript") or {}).get("text") or ""
        whisper = next((entry for entry in run.get("trace") or [] if entry.get("stage") == "SIE Whisper · supplier track"
                        and entry.get("status") in ("completed", "cached")), {})
        a, b = vn.critical_numbers([supplier_live]), vn.critical_numbers([sie])
        differences = {key: {"live_only": sorted(set(a[key]) - set(b[key])), "sie_only": sorted(set(b[key]) - set(a[key]))}
                       for key in ("amounts", "percent", "days") if set(a[key]) != set(b[key])}
        rows.append({"run_id": run["_id"], "created_at": run.get("created_at"), "call_id": voice.get("call_id"),
                     "live_transcriber": voice.get("live_transcriber"), "sie_model": whisper.get("model"),
                     "sie_duration_ms": whisper.get("duration_ms"), "live_supplier_text": supplier_live[:1500],
                     "sie_supplier_text": sie[:1500], "live_numbers": a, "sie_numbers": b, "agree": not differences,
                     "differences": differences})
    payload = {"method": __doc__, "calls": len(rows), "agreeing_calls": sum(1 for row in rows if row["agree"]), "rows": rows}
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({key: payload[key] for key in ("calls", "agreeing_calls")}), [row["differences"] for row in rows])


if __name__ == "__main__":
    main()
