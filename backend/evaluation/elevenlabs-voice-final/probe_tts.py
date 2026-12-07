"""ElevenLabs TTS model/voice probe: which models and voices this account can actually synthesize with, time to first
audio byte (server side), and saved WAV samples for listening. No secret is printed or stored.

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/elevenlabs-voice-final/probe_tts.py [--voices id,id]
"""
import argparse
import json
import sys
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")
import elevenlabs_voice as el  # noqa: E402
import speech_text  # noqa: E402

SAMPLES = HERE / "audio-samples"
SENTENCES = {
    "en": "Thanks, Deccan. Could you consider one hundred and twenty-seven rupees per metre, including G S T, for one hundred metres of Cable 01?",
    "hi": "धन्यवाद। क्या आप एक सौ आठ रुपये प्रति मीटर, जीएसटी अलग, पर विचार कर सकते हैं?",
}

parser = argparse.ArgumentParser()
parser.add_argument("--voices", default="")
parser.add_argument("--models", default="eleven_v4_turbo,eleven_flash_v2_5,eleven_turbo_v2_5,eleven_multilingual_v2")
parser.add_argument("--languages", default="en")
args = parser.parse_args()
SAMPLES.mkdir(exist_ok=True)

info = {}
try:
    info["shared_indian"] = el._get("/v1/shared-voices?page_size=30&accent=indian&language=en")  # noqa: SLF001
    info["shared_indian"] = [{key: row.get(key) for key in ("voice_id", "name", "accent", "gender", "age", "descriptive",
                                                            "use_case", "language", "category", "free_users_allowed",
                                                            "cloned_by_count", "rate")}
                             for row in info["shared_indian"].get("voices") or []]
except el.ElevenLabsError as error:
    info["shared_indian"] = {"error": error.to_dict()}
configured = el.voice_id()
try:
    detail = el._get(f"/v1/voices/{configured}")  # noqa: SLF001
    info["configured_voice"] = {key: detail.get(key) for key in ("voice_id", "name", "category", "labels", "sharing")}
    info["configured_voice"]["sharing"] = None
except el.ElevenLabsError as error:
    info["configured_voice"] = {"voice_id": configured, "error": error.to_dict()}

voices = [configured] + [value for value in args.voices.split(",") if value]
results = []
for voice in dict.fromkeys(voices):
    for model in args.models.split(","):
        for language in args.languages.split(","):
            text = speech_text.for_speech(SENTENCES[language], language) if language == "en" else SENTENCES[language]
            row = {"voice_id": voice, "model": model, "language": language, "chars": len(text)}
            try:
                chunks, meta = el.stream_speech(text, language=language, model=model, voice=voice)
                pcm = b"".join(chunks)
                row.update(ok=True, bytes=len(pcm), audio_s=round(len(pcm) / 2 / el.PCM_RATE, 2),
                           first_byte_ms=meta.get("first_byte_ms"), total_ms=meta.get("total_ms"),
                           character_cost=meta.get("character_cost"), request_id=meta.get("request_id"))
                path = SAMPLES / f"{model}__{voice}__{language}.wav"
                with wave.open(str(path), "wb") as handle:
                    handle.setnchannels(1)
                    handle.setsampwidth(2)
                    handle.setframerate(el.PCM_RATE)
                    handle.writeframes(pcm)
                row["sample"] = str(path.relative_to(HERE))
            except el.ElevenLabsError as error:
                row.update(ok=False, error=error.to_dict())
            results.append(row)
            print(json.dumps(row, ensure_ascii=False))
info["tts"] = results
out = HERE / "tts-probe.json"
previous = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"runs": []}
previous["runs"].append(info)
out.write_text(json.dumps(previous, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
print("configured voice:", json.dumps(info["configured_voice"], ensure_ascii=False)[:300])
shared = info["shared_indian"]
if isinstance(shared, list):
    for row in shared:
        print("  shared", json.dumps(row, ensure_ascii=False)[:260])
else:
    print("shared voices:", shared)
