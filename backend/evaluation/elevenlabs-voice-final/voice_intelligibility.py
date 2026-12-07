"""Objective intelligibility check of the ElevenLabs voice samples: each WAV is transcribed by ElevenLabs Scribe and
SIE Whisper, and the commercial figures (127, 100, 108, GST, per metre) are compared with the text that was spoken.
This measures whether a listener (or recognizer) gets the numbers right; it does not replace listening tests.

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/elevenlabs-voice-final/voice_intelligibility.py
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")
import elevenlabs_voice as el  # noqa: E402
import voice_negotiation as vn  # noqa: E402
from demo_models import DemoModels, ModelFailure  # noqa: E402

EXPECTED = {"en": {"numbers": {"127", "100", "1"}, "words": ["gst", "per metre"]},
            "hi": {"numbers": {"108"}, "words": ["जीएसटी"]}}
names = {row["voice_id"]: row["name"] for row in json.loads((HERE / "provider-capabilities.json").read_text(encoding="utf-8"))["elevenlabs"]["voices"]}
models = DemoModels(lambda entry: None)
rows = []
for path in sorted((HERE / "audio-samples").glob("*.wav")):
    model, voice, language = path.stem.split("__")
    audio = path.read_bytes()
    row = {"sample": path.name, "tts_model": model, "voice_id": voice, "voice": names.get(voice), "language": language}
    for label, call in (("scribe_v3", lambda: el.transcribe(audio, language=language, keyterms=False)["text"]),
                        ("sie_whisper", lambda: models.transcribe(audio, "wav", "intelligibility", cached=False)["text"])):
        try:
            text = call()
        except (el.ElevenLabsError, ModelFailure) as error:
            row[label] = {"error": str(error)[:200]}
            continue
        said = {str(value) for value in vn.spoken_numbers(text)}
        folded = vn.fold(text).replace("meter", "metre")
        expected = EXPECTED[language]
        row[label] = {"text": text, "numbers_found": sorted(said),
                      "numbers_ok": expected["numbers"] - {"1"} <= said,
                      "terms_ok": all(word in folded for word in expected["words"])}
    rows.append(row)
    print(json.dumps({key: row[key] for key in ("sample", "voice")}, ensure_ascii=False),
          {key: (row[key].get("numbers_ok"), row[key].get("terms_ok"), row[key].get("text", row[key].get("error"))[:110])
           for key in ("scribe_v3", "sie_whisper")})
(HERE / "voice-intelligibility.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
