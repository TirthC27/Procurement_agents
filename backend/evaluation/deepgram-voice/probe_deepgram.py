"""Probe Deepgram availability on this account: Flux STT, Nova-3 streaming, Aura-2 and Flux TTS. Prints statuses,
timings and transcripts only (never the key). Usage (from backend): py -X utf8 evaluation/deepgram-voice/probe_deepgram.py
"""
import json
import os
import sys
import threading
import wave
from pathlib import Path
from time import perf_counter, sleep

import requests
from dotenv import load_dotenv
from websockets.sync.client import connect

BACKEND = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND / ".env")
KEY = os.environ["DEEPGRAM_API_KEY"].strip()
HEADERS = {"Authorization": f"Token {KEY}"}
CLIP = BACKEND.parent / "test_data" / "voice_benchmark" / "audio"
OUT = {}


def pcm16k(path):
    with wave.open(str(path)) as handle:
        assert handle.getframerate() == 16000 and handle.getsampwidth() == 2 and handle.getnchannels() == 1, path
        return handle.readframes(handle.getnframes())


def stream(url, pcm, label, close_msg):
    events, started = [], perf_counter()
    try:
        with connect(url, additional_headers=HEADERS, open_timeout=10, max_size=None) as ws:
            def reader():
                try:
                    for message in ws:
                        if isinstance(message, str):
                            body = json.loads(message)
                            events.append((round(perf_counter() - started, 3), body))
                except Exception as error:  # noqa: BLE001
                    events.append((round(perf_counter() - started, 3), {"reader_error": type(error).__name__}))
            thread = threading.Thread(target=reader, daemon=True)
            thread.start()
            chunk = 2560
            audio = pcm + b"\x00" * 32000 * 2  # 2 s of trailing silence for end-of-turn
            for offset in range(0, len(audio), chunk):
                ws.send(audio[offset:offset + chunk])
                sleep(0.08)
            ws.send(json.dumps(close_msg))
            thread.join(timeout=5)
    except Exception as error:  # noqa: BLE001
        OUT[label] = {"error": f"{type(error).__name__}: {str(error)[:200]}"}
        return
    speech_end = len(pcm) / 32000
    summary = []
    for at, body in events:
        kind = body.get("event") or body.get("type")
        channel = body.get("channel") if isinstance(body.get("channel"), dict) else {}
        text = body.get("transcript") or (channel.get("alternatives") or [{}])[0].get("transcript")
        if kind in ("Update",) or (kind == "Results" and not body.get("is_final")):
            continue
        summary.append({"t": at, "type": kind, "text": text, "speech_final": body.get("speech_final"),
                        "eot_conf": body.get("end_of_turn_confidence"), "trigger": body.get("trigger"),
                        "keys": sorted(body)[:14] if kind in ("Connected", "Metadata", "TurnInfo") else None})
    OUT[label] = {"speech_end_s": round(speech_end, 2), "events": summary[:30]}


SESSION = requests.Session()


def tts(url, text, label):
    started = perf_counter()
    try:
        response = SESSION.post(url, headers={**HEADERS, "Content-Type": "application/json"}, json={"text": text},
                                 stream=True, timeout=(5, 30))
        if not response.ok:
            OUT[label] = {"status": response.status_code, "body": response.text[:300]}
            return
        first, total = None, 0
        for chunk in response.iter_content(4800):
            if chunk and first is None:
                first = round((perf_counter() - started) * 1000)
            total += len(chunk)
        OUT[label] = {"status": 200, "first_byte_ms": first, "total_ms": round((perf_counter() - started) * 1000),
                      "bytes": total, "audio_s": round(total / 48000, 2),
                      "headers": {k: v for k, v in response.headers.items() if k.lower().startswith("dg-")}}
    except requests.RequestException as error:
        OUT[label] = {"error": type(error).__name__}


def tts_ws(text):
    """Aura-2 over the /v1/speak WebSocket on one open connection: time from Speak+Flush to the first audio."""
    url = "wss://api.deepgram.com/v1/speak?model=aura-2-thalia-en&encoding=linear16&sample_rate=24000"
    rows = []
    started = perf_counter()
    try:
        with connect(url, additional_headers=HEADERS, open_timeout=10, max_size=None) as ws:
            rows.append({"connect_ms": round((perf_counter() - started) * 1000)})
            for index in range(3):
                sent = perf_counter()
                ws.send(json.dumps({"type": "Speak", "text": text}))
                ws.send(json.dumps({"type": "Flush"}))
                first, total = None, 0
                while True:
                    message = ws.recv(timeout=15)
                    if isinstance(message, bytes):
                        if first is None:
                            first = round((perf_counter() - sent) * 1000)
                        total += len(message)
                    elif json.loads(message).get("type") == "Flushed":
                        break
                rows.append({"utterance": index, "first_audio_ms": first, "total_ms": round((perf_counter() - sent) * 1000),
                             "audio_s": round(total / 48000, 2)})
            ws.send(json.dumps({"type": "Close"}))
    except Exception as error:  # noqa: BLE001
        rows.append({"error": f"{type(error).__name__}: {str(error)[:200]}"})
    OUT["aura2_websocket"] = rows


def main():
    en = pcm16k(CLIP / "E01.wav")
    hinglish = next(p for p in sorted(CLIP.glob("*.wav")) if p.stem.startswith("G"))  # placeholder, replaced below
    labels = json.loads((CLIP.parent / "labels.json").read_text(encoding="utf-8"))
    hi_id = next(row["id"] for row in labels if row["language"] == "hi" and row["variant"] == "clean")
    hg_id = next(row["id"] for row in labels if row["language"] == "hinglish" and row["variant"] == "clean")
    OUT["clips"] = {"en": "E01", "hi": hi_id, "hinglish": hg_id}
    hi, hg = pcm16k(CLIP / f"{hi_id}.wav"), pcm16k(CLIP / f"{hg_id}.wav")
    base = "wss://api.deepgram.com"
    jobs = [
        (f"{base}/v2/listen?model=flux-general-en&encoding=linear16&sample_rate=16000&eot_threshold=0.7&eager_eot_threshold=0.5",
         en, "flux_en", {"type": "CloseStream"}),
        (f"{base}/v2/listen?model=flux-general-multi&encoding=linear16&sample_rate=16000&language_hint=hi&language_hint=en",
         hg, "flux_multi_hinglish", {"type": "CloseStream"}),
        (f"{base}/v1/listen?model=nova-3&language=multi&encoding=linear16&sample_rate=16000&interim_results=true"
         f"&endpointing=500&utterance_end_ms=1000&vad_events=true&smart_format=true&numerals=true",
         hg, "nova3_multi_hinglish", {"type": "CloseStream"}),
        (f"{base}/v1/listen?model=nova-3&language=multi&encoding=linear16&sample_rate=16000&interim_results=true"
         f"&endpointing=500&utterance_end_ms=1000&vad_events=true&smart_format=true&numerals=true",
         hi, "nova3_multi_hi", {"type": "CloseStream"}),
    ]
    threads = [threading.Thread(target=stream, args=job) for job in jobs]
    for thread in threads:
        thread.start()
    text = "Thank you. Would you be able to do one hundred and eight rupees per metre, excluding G S T?"
    aura = "https://api.deepgram.com/v1/speak?model=aura-2-thalia-en&encoding=linear16&sample_rate=24000&container=none"
    tts(aura, text, "aura2_thalia_cold")
    for index in range(3):
        tts(aura, text, f"aura2_thalia_warm_{index}")
    tts(aura, "Thank you.", "aura2_thalia_short_warm")
    tts("https://api.deepgram.com/v2/speak?model=flux-sienna-en&encoding=linear16&sample_rate=24000&container=none", text, "flux_tts_en_warm")
    tts_ws(text)
    tts("https://api.deepgram.com/v2/speak?model=flux-anjali-hi&encoding=linear16&sample_rate=24000&container=none",
        "धन्यवाद। क्या आप एक सौ आठ रुपये प्रति मीटर, जीएसटी अलग, पर दे सकते हैं?", "flux_tts_hi")
    tts("https://api.deepgram.com/v2/speak?model=flux-anjali-hi&encoding=linear16&sample_rate=24000&container=none",
        "Dhanyavaad. Kya aap ek sau aath rupaye per metre, GST alag, pe de sakte hain?", "flux_tts_hi_romanized")
    for thread in threads:
        thread.join()
    (Path(__file__).parent / "probe-output.json").write_text(json.dumps(OUT, ensure_ascii=False, indent=1), encoding="utf-8")
    for key, value in OUT.items():
        if isinstance(value, dict) and "events" in value:
            print(key, "speech_end", value["speech_end_s"],
                  [(row["t"], row["type"], row["text"], row.get("speech_final")) for row in value["events"] if row["type"] != "Connected"])
        elif isinstance(value, dict):
            print(key, {name: item for name, item in value.items() if name != "headers"})
        else:
            print(key, value)


if __name__ == "__main__":
    sys.exit(main())
