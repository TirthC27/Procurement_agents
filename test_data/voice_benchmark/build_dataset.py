"""Builds the controlled synthetic voice dataset (labels + audio) for the final-sprint transcription benchmark.

Speech comes from the Windows OneCore voices (en-IN Heera/Ravi, hi-IN Kalpana/Hemant) via synthesize.ps1; ffmpeg
derives speed, noise, pause and crosstalk variants. Labels are the commercial facts a buyer must get exactly right.
`definite: false` marks phrases that need clarification (unknown unit/total basis, colloquial or approximate amounts).

Usage (repository root): backend/.venv/Scripts/python.exe test_data/voice_benchmark/build_dataset.py
"""
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUDIO = HERE / "audio"
PARTS = HERE / "parts"
FFMPEG = "ffmpeg"

# id, language, voice, text, pending question, labels
BASE = [
    ("E01", "en", "Heera", "One hundred and twenty-five rupees per metre, GST extra.", "price", {"amount": "125", "basis": "unit", "includes_gst": False}),
    ("E02", "en", "Ravi", "One hundred and eight rupees per metre, excluding GST.", "price", {"amount": "108", "basis": "unit", "includes_gst": False}),
    ("E03", "en", "Heera", "Eighteen thousand including GST.", "price", {"amount": "18000", "basis": "unknown", "includes_gst": True, "definite": False}),
    ("E04", "en", "Ravi", "Twelve days delivery.", "delivery", {"delivery": ["12", "day"]}),
    ("E05", "en", "Heera", "Thirty days payment after delivery.", "payment", {"payment": "30"}),
    ("E06", "en", "Ravi", "One eighty.", "price", {"amount": "180", "basis": "unknown", "definite": False}),
    ("E07", "en", "Heera", "One lakh fifty thousand total.", "price", {"amount": "150000", "basis": "total"}),
    ("E08", "en", "Ravi", "The total is around twenty thousand rupees.", "price", {"amount": "20000", "basis": "total", "definite": False}),
    ("E09", "en", "Heera", "My best price is eighteen thousand.", "price", {"amount": "18000", "basis": "unknown", "definite": False}),
    ("E10", "en", "Ravi", "Final price is one hundred and eighty rupees per metre including GST.", "price", {"amount": "180", "basis": "unit", "includes_gst": True}),
    ("E11", "en", "Heera", "Delivery is one month.", "delivery", {"delivery": ["1", "month"]}),
    ("E12", "en", "Ravi", "Payment is required in fifteen days.", "payment", {"payment": "15"}),
    ("E13", "en", "Heera", "This is Konkan Industrial Supply, quoting for Cable 01, the four square millimetre FRLS cable.", "price",
     {"supplier": "konkan", "product": ["cable 01", "frls"]}),
    ("E14", "en", "Ravi", "We can deliver within twelve calendar days and accept payment thirty days after accepted delivery and invoice.",
     "delivery", {"delivery": ["12", "day"], "payment": "30"}),
    ("E15", "en", "Heera", "GST is eighteen percent.", "gst_rate", {"gst_pct": "18"}),
    ("E16", "en", "Ravi", "Our rate is one hundred and twelve rupees and fifty paise per metre plus GST.", "price",
     {"amount": "112.50", "basis": "unit", "includes_gst": False}),
    ("E17", "en", "Heera", "Yes, that's our final offer.", "summary", {"affirm": True}),
    ("E18", "en", "Ravi", "Deccan Copper Works here. Our rate is one hundred and twelve rupees per metre excluding GST, delivery in ten days.",
     "price", {"supplier": "deccan", "amount": "112", "basis": "unit", "includes_gst": False, "delivery": ["10", "day"]}),
    ("H01", "hi", "Kalpana", "एक सौ आठ रुपये प्रति मीटर, जीएसटी अलग।", "price", {"amount": "108", "basis": "unit", "includes_gst": False}),
    ("H02", "hi", "Hemant", "जीएसटी अलग है।", "gst_basis", {"includes_gst": False}),
    ("H03", "hi", "Kalpana", "कुल अठारह हज़ार रुपये है।", "price", {"amount": "18000", "basis": "total"}),
    ("H04", "hi", "Hemant", "डिलीवरी बारह दिन में होगी।", "delivery", {"delivery": ["12", "day"]}),
    ("H05", "hi", "Kalpana", "भुगतान डिलीवरी के तीस दिन बाद।", "payment", {"payment": "30"}),
    ("H06", "hi", "Hemant", "एक सौ पच्चीस रुपये प्रति मीटर, जीएसटी अलग।", "price", {"amount": "125", "basis": "unit", "includes_gst": False}),
    ("H07", "hi", "Kalpana", "हाँ, यह हमारा अंतिम दाम है।", "summary", {"affirm": True}),
    ("H08", "hi", "Hemant", "एक सौ अस्सी रुपये प्रति मीटर, जीएसटी सहित।", "price", {"amount": "180", "basis": "unit", "includes_gst": True}),
    ("G01", "hinglish", "Ravi", "Ek sau aath rupaye per metre.", "price", {"amount": "108", "basis": "unit"}),
    ("G02", "hinglish", "Heera", "GST alag hai.", "gst_basis", {"includes_gst": False}),
    ("G03", "hinglish", "Ravi", "Atharah hazaar total hai.", "price", {"amount": "18000", "basis": "total"}),
    ("G04", "hinglish", "Heera", "Delivery baarah din mein.", "delivery", {"delivery": ["12", "day"]}),
    ("G05", "hinglish", "Ravi", "Rate ek sau pachchees rupaye per metre, GST alag.", "price", {"amount": "125", "basis": "unit", "includes_gst": False}),
    ("G06", "hinglish", "Heera", "Payment tees din baad chalega.", "payment", {"payment": "30"}),
    ("G07", "hinglish", "Ravi", "Haan, final hai.", "summary", {"affirm": True}),
]
VARIANTS = ["E01", "E10", "E14", "H01", "G01", "G05"]
SPLITS = {"E01": ("One hundred and twenty-five rupees", "per metre, GST extra."),
          "E10": ("Final price is one hundred and eighty rupees", "per metre including GST."),
          "E14": ("We can deliver within twelve calendar days", "and accept payment thirty days after accepted delivery and invoice."),
          "H01": ("एक सौ आठ रुपये", "प्रति मीटर, जीएसटी अलग।"),
          "G01": ("Ek sau aath rupaye", "per metre."),
          "G05": ("Rate ek sau pachchees rupaye", "per metre, GST alag.")}


def run(*args):
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", *args], check=True)


def main():
    AUDIO.mkdir(exist_ok=True)
    PARTS.mkdir(exist_ok=True)
    manifest, labels = [], []
    for clip_id, language, voice, text, pending, label in BASE:
        manifest.append({"id": clip_id, "voice": voice, "text": text})
        labels.append({"id": clip_id, "base": clip_id, "language": language, "voice": voice, "variant": "clean",
                       "text": text, "pending": pending, "labels": {"definite": True, **label}})
        if clip_id in VARIANTS:
            manifest.append({"id": f"{clip_id}_fast", "voice": voice, "text": text, "rate": 1.4})
            manifest.append({"id": f"{clip_id}_slow", "voice": voice, "text": text, "rate": 0.75})
            first, second = SPLITS[clip_id]
            manifest.append({"id": f"{clip_id}_p1", "voice": voice, "text": first})
            manifest.append({"id": f"{clip_id}_p2", "voice": voice, "text": second})
            for variant in ("fast", "slow", "noise", "pause", "crosstalk"):
                labels.append({"id": f"{clip_id}_{variant}", "base": clip_id, "language": language, "voice": voice,
                               "variant": variant, "text": text, "pending": pending, "labels": {"definite": True, **label}})
    manifest.append({"id": "BUYER_X", "voice": "Zira", "text": "Could you offer a better rate for the cable?"})
    (PARTS / "clips.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    subprocess.run(["powershell", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "synthesize.ps1"),
                    "-Manifest", str(PARTS / "clips.json"), "-Out", str(PARTS)], check=True)
    for clip_id, *_ in BASE:
        run("-i", str(PARTS / f"{clip_id}.wav"), "-ar", "16000", "-ac", "1", str(AUDIO / f"{clip_id}.wav"))
        if clip_id not in VARIANTS:
            continue
        for variant in ("fast", "slow"):
            run("-i", str(PARTS / f"{clip_id}_{variant}.wav"), "-ar", "16000", "-ac", "1", str(AUDIO / f"{clip_id}_{variant}.wav"))
        # Background noise: pink noise at roughly 12 dB below speech.
        run("-i", str(AUDIO / f"{clip_id}.wav"), "-f", "lavfi", "-i", "anoisesrc=color=pink:amplitude=0.06:sample_rate=16000",
            "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first:normalize=0", "-ar", "16000", "-ac", "1",
            str(AUDIO / f"{clip_id}_noise.wav"))
        # Hesitation: the two halves with a 900 ms pause.
        run("-i", str(PARTS / f"{clip_id}_p1.wav"), "-f", "lavfi", "-t", "0.9", "-i", "anullsrc=r=16000:cl=mono",
            "-i", str(PARTS / f"{clip_id}_p2.wav"), "-filter_complex",
            "[0:a]aresample=16000,aformat=channel_layouts=mono[a];[2:a]aresample=16000,aformat=channel_layouts=mono[c];[a][1:a][c]concat=n=3:v=0:a=1",
            "-ar", "16000", "-ac", "1", str(AUDIO / f"{clip_id}_pause.wav"))
        # Interruption/crosstalk: the buyer's voice overlapping the first second at a lower level (echo or barge-in).
        run("-i", str(AUDIO / f"{clip_id}.wav"), "-i", str(PARTS / "BUYER_X.wav"), "-filter_complex",
            "[1:a]aresample=16000,aformat=channel_layouts=mono,volume=0.35,atrim=0:1.4[b];[0:a][b]amix=inputs=2:duration=first:normalize=0",
            "-ar", "16000", "-ac", "1", str(AUDIO / f"{clip_id}_crosstalk.wav"))
    (HERE / "labels.json").write_text(json.dumps(labels, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(labels)} labelled clips in {AUDIO}")


if __name__ == "__main__":
    main()
