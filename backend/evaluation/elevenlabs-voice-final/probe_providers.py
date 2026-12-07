"""Account capability probe (no secrets are printed or stored): ElevenLabs plan/quota, TTS models, voices, and the
Superlinked SIE model catalogue visible to the configured account. Writes provider-capabilities.json.

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/elevenlabs-voice-final/probe_providers.py
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")
import elevenlabs_voice as el  # noqa: E402
from demo_models import DemoModels  # noqa: E402

out = {"elevenlabs": {}, "sie": {}}
for name, call in (("account", el.account), ("models", el.models), ("voices", el.voices)):
    try:
        out["elevenlabs"][name] = call()
    except el.ElevenLabsError as error:
        out["elevenlabs"][name] = {"error": error.to_dict()}
out["elevenlabs"]["configured_model"] = el.tts_model()
out["elevenlabs"]["configured_voice_id"] = el.voice_id()

models = DemoModels(lambda entry: None)
try:
    import requests
    response = requests.get(f"{models.base}/v1/models", headers={"Authorization": f"Bearer {models.sie_key}"}, timeout=30)
    out["sie"]["status"] = response.status_code
    body = response.json() if response.ok else {}
    rows = body.get("data") if isinstance(body, dict) else body
    out["sie"]["models"] = [{key: row.get(key) for key in ("id", "object", "owned_by", "capabilities", "type", "task",
                                                             "context_length", "pricing") if key in row}
                            for row in rows or []]
except Exception as error:  # noqa: BLE001 - probe only
    out["sie"]["error"] = type(error).__name__

(HERE / "provider-capabilities.json").write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
el_acc = out["elevenlabs"].get("account")
print("ElevenLabs account:", json.dumps(el_acc)[:400])
print("ElevenLabs TTS models:", [row["model_id"] for row in out["elevenlabs"].get("models") or [] if isinstance(row, dict) and "model_id" in row])
print("Configured TTS model:", out["elevenlabs"]["configured_model"])
voices = out["elevenlabs"].get("voices")
if isinstance(voices, list):
    for row in voices:
        print("  voice", row["voice_id"], row["name"], row["category"], json.dumps(row.get("labels"))[:120],
              [f"{v.get('language')}/{v.get('accent')}" for v in row.get("verified_languages") or []][:6])
print("SIE status:", out["sie"].get("status"), "models:", len(out["sie"].get("models") or []))
for row in out["sie"].get("models") or []:
    print("  sie", json.dumps(row)[:200])
