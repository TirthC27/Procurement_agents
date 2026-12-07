"""Supplier-side microphone recordings for the voice-intelligence-final browser tests (Chromium fake microphone).

Each WAV is what the supplier's microphone hears: synthetic supplier speech (Windows OneCore voices; Ravi/Kalpana for
the supplier so it differs from the buyer's browser voice) separated by silences long enough for the buyer's
validated reply to be generated and spoken. Chromium plays it into getUserMedia
(--use-file-for-fake-audio-capture=<file>%noloop), so the app's real capture, VAD, WAV encoding, upload, SIE Whisper,
LLM reasoning, checks, Guard and speech run unchanged. The "correction" file also contains the buyer's greeting played
back quietly with room reverb (microphone echo) and fan/line noise. Synthetic voices, not human speakers.

Usage (repository root): backend/.venv/Scripts/python.exe test_data/voice_benchmark/voice_intelligence/build_browser_conversations.py
"""
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARTS = HERE / "parts"
SYNTH = HERE.parent / "synthesize.ps1"
GREETING_EN = ("Hi, I'm calling from BidTrust about Cable 01, the 4 square millimetre FRLS cable. "
               "What's your best price for 100 metres?")

# name: (supplier voice, lead silence s, [(utterance, silence after s)], extra events)
CONVERSATIONS = {
    "vi_konkan_en": ("Ravi", 11, [
        ("One hundred and twenty five rupees per metre, GST extra.", 16),
        ("Okay, one hundred and eight rupees per metre is fine for us.", 16),
        ("Yes, we can deliver within twelve days.", 16),
        ("Yes, payment thirty days after delivery and invoice is fine.", 28),
        ("Yes, that is our final offer.", 30)]),
    "vi_deccan_reject": ("Ravi", 11, [
        ("Our price is one hundred and fifty rupees per metre, including GST.", 16),
        ("No, one hundred and twenty seven is far too low for us.", 16),
        ("One hundred and fifty is the lowest I can do. That is final.", 16),
        ("Yes, we can deliver within ten days.", 16),
        ("Yes, thirty days payment is fine.", 28),
        ("Yes, that is final.", 30)]),
    "vi_deccan_correction": ("Ravi", 20, [
        ("It's fifteen rupees per metre.", 16),
        ("Sorry, I want to correct it. It's one hundred and fifty rupees per metre, including GST.", 16),
        ("No, that is too low. One hundred and fifty is final.", 16),
        ("Yes, ten days is fine.", 16),
        ("Yes, thirty days is fine.", 28),
        ("Yes, confirmed.", 30)]),
    "vi_deccan_payment": ("Ravi", 11, [
        ("One hundred and twenty rupees per metre, excluding GST.", 16),
        ("Yes, one hundred and eight is okay.", 16),
        ("Yes, ten days.", 16),
        ("No, we need payment within fifteen days.", 16),
        ("No, fifteen days only.", 30)]),
    "vi_konkan_hi": ("Kalpana", 14, [
        ("एक सौ पच्चीस रुपये प्रति मीटर, जीएसटी अलग।", 17),
        ("हाँ जी, एक सौ आठ रुपये चलेगा।", 16),
        ("हाँ जी, बारह दिन में डिलीवरी कर देंगे।", 16),
        ("हाँ जी, तीस दिन का भुगतान ठीक है।", 30),
        ("हाँ, यह हमारा अंतिम दाम है।", 30)]),
    "vi_deccan_hinglish": ("Ravi", 12, [
        ("Hamara rate ek sau bees rupaye per metre hai, GST alag.", 16),
        ("Theek hai, ek sau aath chalega.", 16),
        ("Haan, das din mein delivery ho jayegi.", 16),
        ("Haan ji, tees din ka payment theek hai.", 28),
        ("Haan, yeh final hai.", 30)]),
}


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def main():
    PARTS.mkdir(parents=True, exist_ok=True)
    manifest = [{"id": "buyer_greeting_echo", "voice": "Heera", "text": GREETING_EN}]
    for name, (voice, _, turns) in CONVERSATIONS.items():
        for index, (text, _) in enumerate(turns):
            manifest.append({"id": f"{name}_{index:02d}", "voice": voice, "text": text})
    (PARTS / "clips.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    subprocess.run(["powershell", "-ExecutionPolicy", "Bypass", "-File", str(SYNTH), "-Manifest", str(PARTS / "clips.json"),
                    "-Out", str(PARTS)], check=True)
    # Echo: the buyer's greeting as a laptop microphone hears it from the speaker (attenuated, reverberant), then noise.
    ffmpeg("-i", str(PARTS / "buyer_greeting_echo.wav"), "-filter_complex",
           "[0:a]aresample=48000,aformat=channel_layouts=mono,volume=-14dB,aecho=0.8:0.6:40|90:0.4|0.25[out]",
           "-map", "[out]", "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(PARTS / "echo.wav"))
    ffmpeg("-f", "lavfi", "-t", "2.5", "-i", "anoisesrc=r=48000:color=brown:amplitude=0.15:seed=5", "-ac", "1",
           "-c:a", "pcm_s16le", str(PARTS / "fan.wav"))
    script = {}
    for name, (voice, lead, turns) in CONVERSATIONS.items():
        inputs, labels, filters, position = [], [], [], 0

        def silence(seconds):
            nonlocal position
            inputs.extend(["-f", "lavfi", "-t", str(seconds), "-i", "anullsrc=r=48000:cl=mono"])
            labels.append(f"[{position}:a]")
            position += 1

        def clip(path):
            nonlocal position
            inputs.extend(["-i", str(path)])
            filters.append(f"[{position}:a]aresample=48000,aformat=channel_layouts=mono[c{position}]")
            labels.append(f"[c{position}]")
            position += 1

        events = []
        if name == "vi_deccan_correction":
            silence(2.5)
            clip(PARTS / "echo.wav")          # t = 2.5 s, while the real greeting is being spoken
            events.append({"at_s": 2.5, "event": "buyer greeting echo (-14 dB, reverb)"})
            silence(4)
            clip(PARTS / "fan.wav")
            events.append({"at_s": "after echo + 4 s", "event": "2.5 s fan noise"})
            silence(3)
        else:
            silence(lead)
        for index, (text, gap) in enumerate(turns):
            clip(PARTS / f"{name}_{index:02d}.wav")
            silence(gap)
        graph = ";".join(filters + ["".join(labels) + f"concat=n={len(labels)}:v=0:a=1[out]"])
        target = HERE / f"{name}.wav"
        ffmpeg(*inputs, "-filter_complex", graph, "-map", "[out]", "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(target))
        script[name] = {"supplier_voice": voice, "lead_s": lead, "events": events,
                        "turns": [{"text": text, "gap_s": gap} for text, gap in turns],
                        "file": str(target.relative_to(HERE.parents[2])).replace("\\", "/")}
        print(name, target.stat().st_size)
    (HERE / "conversations.json").write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
