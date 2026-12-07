"""Supplier-side conversation recordings for the real-browser negotiation tests (Chromium fake microphone).

Each file is the supplier's speech only (Windows OneCore voices), with silences long enough for the buyer's
validated reply to be generated and spoken. Chromium plays it as microphone input
(--use-file-for-fake-audio-capture=<file>%noloop); the app hears it through getUserMedia exactly like a live mic.

Usage (repository root): backend/.venv/Scripts/python.exe test_data/voice_benchmark/build_conversations.py
"""
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARTS = HERE / "parts" / "conversations"
OUT = HERE / "conversations"
CONVERSATIONS = {
    # (lead silence before the first utterance, [(utterance, silence after)])
    "konkan_en": ("Heera", 9, [("One hundred and twenty five rupees per metre, GST extra.", 13), ("Yes.", 11),
                               ("Yes, we can.", 11), ("Yes.", 20), ("Yes, that's our final offer.", 25)]),
    # Run 1 used a bare "हाँ।" for each answer; SIE Whisper transcribed it as "Huh?" and the buyer (correctly) asked
    # again. Run 2 uses fuller, natural affirmations; the run 1 file is kept as konkan_hi_short.wav.
    "konkan_hi": ("Kalpana", 13, [("एक सौ पच्चीस रुपये प्रति मीटर, जीएसटी अलग।", 14), ("हाँ जी, एक सौ आठ रुपये चलेगा।", 13),
                                  ("हाँ जी, बारह दिन में डिलीवरी कर देंगे।", 13), ("हाँ जी, तीस दिन का भुगतान ठीक है।", 24),
                                  ("हाँ, यह हमारा अंतिम दाम है।", 25)]),
    "regression_en": ("Ravi", 9, [("The total is around twenty thousand rupees.", 12), ("My best price is eighteen thousand.", 12),
                                  ("That is the total.", 12), ("GST is included.", 11), ("Delivery is one month.", 11),
                                  ("Payment is required in fifteen days.", 12),
                                  ("Final price is one hundred and eighty rupees per metre including GST.", 12),
                                  ("Eighteen percent.", 12), ("No, one eighty is final.", 12), ("No.", 12),
                                  ("No, one month.", 12), ("No, fifteen days only.", 25)]),
}


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def main():
    PARTS.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(exist_ok=True)
    manifest = []
    for name, (voice, _, turns) in CONVERSATIONS.items():
        for index, (text, _) in enumerate(turns):
            manifest.append({"id": f"{name}_{index:02d}", "voice": voice, "text": text})
    (PARTS / "clips.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    subprocess.run(["powershell", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "synthesize.ps1"),
                    "-Manifest", str(PARTS / "clips.json"), "-Out", str(PARTS)], check=True)
    script = {}
    for name, (voice, lead, turns) in CONVERSATIONS.items():
        inputs, filters, labels = [], [], []
        inputs += ["-f", "lavfi", "-t", str(lead), "-i", "anullsrc=r=48000:cl=mono"]
        labels.append("[0:a]")
        position = 1
        for index, (text, gap) in enumerate(turns):
            inputs += ["-i", str(PARTS / f"{name}_{index:02d}.wav")]
            filters.append(f"[{position}:a]aresample=48000,aformat=channel_layouts=mono[s{index}]")
            labels.append(f"[s{index}]")
            position += 1
            inputs += ["-f", "lavfi", "-t", str(gap), "-i", "anullsrc=r=48000:cl=mono"]
            labels.append(f"[{position}:a]")
            position += 1
        graph = ";".join(filters + ["".join(labels) + f"concat=n={len(labels)}:v=0:a=1[out]"])
        target = OUT / f"{name}.wav"
        ffmpeg(*inputs, "-filter_complex", graph, "-map", "[out]", "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(target))
        script[name] = {"voice": voice, "lead_s": lead, "turns": [{"text": text, "gap_s": gap} for text, gap in turns],
                        "file": str(target.relative_to(HERE.parents[1]))}
        print(name, target.stat().st_size)
    (OUT / "conversations.json").write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
