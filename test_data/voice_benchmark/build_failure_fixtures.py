"""Failure-oriented speech-to-text fixtures for the voice-intelligence-final benchmark.

Synthetic speech (Windows OneCore voices: en-IN Heera/Ravi, hi-IN Kalpana/Hemant) plus ffmpeg variants that reproduce
the failure modes of the Dec 2026 human Deccan session: 15 vs 150, 127 vs 150, 108 vs 180, corrections, a slow
speaker, a mid-sentence pause, digital silence, ~2 s of low-level noise (the 65,580-byte uploads that produced
"CBL-4-FRLS cable" x40), the buyer's own question picked up as echo, and noisy speech.

All clips are written as 16 kHz mono PCM16 WAV (what the browser uploads). Labels are in labels.json.
These are synthetic voices, not human recordings.
Usage (repository root): backend/.venv/Scripts/python.exe test_data/voice_benchmark/failure_fixtures/build_failure_fixtures.py
"""
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARTS = HERE / "parts"
AUDIO = HERE / "audio"
SYNTH = HERE.parent / "synthesize.ps1"

SPEECH = [
    # id, voice, language, text, rate, pending, labels
    ("F01", "Ravi", "en", "It's fifteen rupees per metre.", 1.0, "price", {"amount": "15", "basis": "unit"}),
    ("F02", "Ravi", "en", "It's one hundred and fifty rupees per metre.", 1.0, "price", {"amount": "150", "basis": "unit"}),
    ("F03", "Heera", "en", "Sorry, I want to correct it. It's one hundred and fifty rupees per metre.", 1.0, "confirm_amount",
     {"amount": "150", "basis": "unit"}),
    ("F04", "Ravi", "en", "No, one hundred and twenty-seven rupees per metre is way too low.", 1.0, "counter",
     {"numbers": ["127"], "deny": True}),
    ("F05", "Heera", "en", "One fifty is the last that I can do.", 1.0, "final_price", {"numbers": ["150"]}),
    ("F06", "Ravi", "en", "One hundred and eight rupees per metre, excluding GST.", 1.0, "price",
     {"amount": "108", "basis": "unit", "includes_gst": False}),
    ("F07", "Ravi", "en", "One hundred and eighty rupees per metre, including GST.", 1.0, "price",
     {"amount": "180", "basis": "unit", "includes_gst": True}),
    ("F08", "Heera", "en", "Fifteen hundred rupees in total.", 1.0, "price", {"amount": "1500", "basis": "total"}),
    ("F09", "Heera", "en", "Fifteen thousand rupees in total, including GST.", 1.0, "price",
     {"amount": "15000", "basis": "total", "includes_gst": True}),
    ("F10", "Ravi", "en", "It is including GST.", 1.0, "gst_basis", {"includes_gst": True}),
    ("F11", "Ravi", "en", "It is excluding GST.", 1.0, "gst_basis", {"includes_gst": False}),
    ("F12", "Heera", "en", "Cable zero one, the four square millimetre FRLS cable.", 1.0, "price", {"product": ["frls"]}),
    ("F13", "Ravi", "en", "One hundred and fifty rupees per metre.", 0.6, "price", {"amount": "150", "basis": "unit"}),
    ("F19", "Kalpana", "hi", "एक सौ पचास रुपये प्रति मीटर, जीएसटी सहित।", 1.0, "price",
     {"amount": "150", "basis": "unit", "includes_gst": True}),
    ("F20", "Hemant", "hi", "पंद्रह नहीं, एक सौ पचास रुपये प्रति मीटर।", 1.0, "confirm_amount", {"amount": "150", "basis": "unit"}),
    ("F21", "Kalpana", "hi", "एक सौ सत्ताईस बहुत कम है।", 1.0, "counter", {"numbers": ["127"]}),
    ("F22", "Heera", "hinglish", "Pandrah nahi, ek sau pachaas rupaye per metre.", 1.0, "confirm_amount",
     {"amount": "150", "basis": "unit"}),
    ("F23", "Ravi", "hinglish", "Ek sau aath rupaye per metre, GST alag.", 1.0, "price",
     {"amount": "108", "basis": "unit", "includes_gst": False}),
    ("F24", "Heera", "hinglish", "Barah din mein delivery kar denge.", 1.0, "delivery", {"delivery": ["12", "day"]}),
    ("F25", "Ravi", "en", "Payment thirty days after delivery is fine.", 1.0, "payment", {"payment": "30"}),
    ("F26", "Heera", "en", "Yes.", 1.0, "delivery", {"affirm": True}),
    ("F27", "Ravi", "en", "No.", 1.0, "counter", {"deny": True}),
    ("F28", "Heera", "en", "Delivery will take twelve days, not ten.", 1.0, "delivery", {"delivery": ["12", "day"]}),
    # parts used by derived clips
    ("P14a", "Ravi", "en", "It's one hundred", 1.0, None, None),
    ("P14b", "Ravi", "en", "and fifty rupees per metre.", 1.0, None, None),
    ("P17", "Heera", "en", "What's your best price per metre for 100 metres?", 1.0, None, None),
]

DERIVED = {
    "F14": {"language": "en", "pending": "price", "text": "It's one hundred ... and fifty rupees per metre.",
            "labels": {"amount": "150", "basis": "unit"}, "variant": "mid-sentence pause (1.3 s)"},
    "F15": {"language": "en", "pending": "price", "text": "", "labels": {"no_speech": True}, "variant": "digital silence 2.0 s"},
    "F16": {"language": "en", "pending": "counter", "text": "", "labels": {"no_speech": True},
            "variant": "low-level noise 2.05 s at about -58 dBFS (size of the 65,580-byte hallucination uploads)"},
    "F17": {"language": "en", "pending": "price", "text": "What's your best price per metre for 100 metres?",
            "labels": {"echo": True}, "variant": "buyer speech echo: -18 dB, room reverb, noise"},
    "F18": {"language": "en", "pending": "price", "text": "It's one hundred and fifty rupees per metre.",
            "labels": {"amount": "150", "basis": "unit"}, "variant": "speech with background noise (about 10 dB SNR)"},
}


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def to_16k(source, target):
    ffmpeg("-i", str(source), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(target))


def main():
    PARTS.mkdir(parents=True, exist_ok=True)
    AUDIO.mkdir(parents=True, exist_ok=True)
    manifest = [{"id": clip, "voice": voice, "text": text, **({"rate": rate} if rate != 1.0 else {})}
                for clip, voice, _, text, rate, _, _ in SPEECH]
    (PARTS / "clips.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    subprocess.run(["powershell", "-ExecutionPolicy", "Bypass", "-File", str(SYNTH), "-Manifest", str(PARTS / "clips.json"),
                    "-Out", str(PARTS)], check=True)
    labels = []
    for clip, voice, language, text, rate, pending, label in SPEECH:
        if label is None:
            continue
        to_16k(PARTS / f"{clip}.wav", AUDIO / f"{clip}.wav")
        labels.append({"id": clip, "language": language, "voice": voice, "variant": "slow (rate 0.6)" if rate != 1.0 else "clean",
                       "text": text, "pending": pending, "labels": label})
    # F14: one utterance with a 1.3 s mid-sentence pause.
    ffmpeg("-i", str(PARTS / "P14a.wav"), "-f", "lavfi", "-t", "1.3", "-i", "anullsrc=r=16000:cl=mono", "-i", str(PARTS / "P14b.wav"),
           "-filter_complex", "[0:a]aresample=16000,aformat=channel_layouts=mono[a];[2:a]aresample=16000,aformat=channel_layouts=mono[b];"
           "[a][1:a][b]concat=n=3:v=0:a=1[out]", "-map", "[out]", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(AUDIO / "F14.wav"))
    # F15: digital silence. F16: 2.05 s of very quiet pink noise.
    ffmpeg("-f", "lavfi", "-t", "2.0", "-i", "anullsrc=r=16000:cl=mono", "-c:a", "pcm_s16le", str(AUDIO / "F15.wav"))
    ffmpeg("-f", "lavfi", "-t", "2.05", "-i", "anoisesrc=r=16000:color=pink:amplitude=0.0015:seed=7", "-ac", "1",
           "-c:a", "pcm_s16le", str(AUDIO / "F16.wav"))
    # F17: the buyer's question as heard back from a laptop speaker: attenuated, reverberant, with room noise.
    ffmpeg("-i", str(PARTS / "P17.wav"), "-f", "lavfi", "-t", "6", "-i", "anoisesrc=r=16000:color=brown:amplitude=0.004:seed=3",
           "-filter_complex", "[0:a]aresample=16000,aformat=channel_layouts=mono,volume=-18dB,aecho=0.8:0.6:40|90:0.4|0.25[e];"
           "[e][1:a]amix=inputs=2:duration=first[out]", "-map", "[out]", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
           str(AUDIO / "F17.wav"))
    # F18: speech with noise (about 10 dB SNR).
    ffmpeg("-i", str(PARTS / "F02.wav"), "-f", "lavfi", "-t", "6", "-i", "anoisesrc=r=16000:color=white:amplitude=0.03:seed=11",
           "-filter_complex", "[0:a]aresample=16000,aformat=channel_layouts=mono[s];[s][1:a]amix=inputs=2:duration=first:normalize=0[out]",
           "-map", "[out]", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(AUDIO / "F18.wav"))
    for clip, spec in DERIVED.items():
        labels.append({"id": clip, "language": spec["language"], "voice": "derived", "variant": spec["variant"],
                       "text": spec["text"], "pending": spec["pending"], "labels": spec["labels"]})
    labels.sort(key=lambda row: row["id"])
    (HERE / "labels.json").write_text(json.dumps(labels, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(labels), "clips")


if __name__ == "__main__":
    main()
