"""Streaming STT benchmark for the Deepgram migration, on the same 91 labelled clips and with the same scorer as
evaluation/voice-intelligence-final/run_stt_benchmark.py (critical commercial fields, money, WER, silence and echo).

Every clip is streamed through deepgram_voice.ListenStream exactly as in a live call: 16 kHz PCM16 in 80 ms chunks at
real-time pace, followed by 3 s of silence, and the transcript is the text of the turn events (EndOfTurn for Flux,
endpointing / UtteranceEnd for Nova-3). Latency is the end-of-turn latency: audio already sent past the last word when
the end-of-turn event arrived (what the supplier waits for before the buyer can start thinking).

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/deepgram-voice/run_stt_benchmark.py [config,...]
"""
import importlib.util
import json
import sys
import threading
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter, sleep

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")
spec = importlib.util.spec_from_file_location("stt", BACKEND / "evaluation" / "voice-intelligence-final" / "run_stt_benchmark.py")
stt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stt)
import deepgram_voice as dg  # noqa: E402
import voice_audio  # noqa: E402

# name -> (languages it applies to, ListenStream overrides, post-processing)
CONFIGS = {
    "flux_en": (("en",), {"model": "flux-general-en"}, None),
    "flux_en_terms": (("en",), {"model": "flux-general-en", "keyterm": ["GST", "per metre", "rupees"]}, None),
    "flux_en_eot06": (("en",), {"model": "flux-general-en", "eot_threshold": "0.6"}, None),
    "flux_en_eot08": (("en",), {"model": "flux-general-en", "eot_threshold": "0.8"}, None),
    "nova3_multi_smart": (("hi", "hinglish"), {"model": "nova-3", "language": "multi"}, None),
    "nova3_multi_smart_merge": (("hi", "hinglish"), {"model": "nova-3", "language": "multi"}, "merge"),
    "nova3_multi_plain": (("hi", "hinglish"), {"model": "nova-3", "language": "multi", "smart_format": None, "numerals": None}, None),
    "nova3_hi_smart_merge": (("hi", "hinglish"), {"model": "nova-3", "language": "hi"}, "merge"),
    "flux_multi_hi_en": (("hi", "hinglish"), {"model": "flux-general-multi", "language_hint": ["hi", "en"]}, None),
    "nova3_multi_en": (("en",), {"model": "nova-3", "language": "multi"}, "merge"),
}


def pcm16k(path):
    with wave.open(str(path)) as handle:
        if handle.getframerate() != 16000 or handle.getsampwidth() != 2 or handle.getnchannels() != 1:
            raise ValueError(f"{path.name}: expected 16 kHz mono PCM16")
        return handle.readframes(handle.getnframes())


def stream_clip(clip, language, overrides):
    events, done = [], threading.Event()

    def on_event(event):
        if event["type"] in ("end", "error", "closed"):
            events.append({**event, "audio_s_at_event": stream.audio_s if stream else None})
        if event["type"] == "closed":
            done.set()

    stream = None
    stream = dg.ListenStream(language, on_event, overrides=overrides)
    pcm = pcm16k(clip["path"]) + b"\x00" * (16000 * 2 * 3)
    started = perf_counter()
    for index, offset in enumerate(range(0, len(pcm), 2560)):
        stream.send(pcm[offset:offset + 2560])
        delay = started + (index + 1) * 0.08 - perf_counter()
        if delay > 0:
            sleep(delay)
    stream.finish()
    done.wait(timeout=5)
    ends = [row for row in events if row["type"] == "end" and row.get("transcript")]
    text = " ".join(row["transcript"] for row in ends).strip()
    eot = [round((row["audio_s_at_event"] - row["last_word_s"]) * 1000) for row in ends
           if row.get("last_word_s") is not None and row.get("audio_s_at_event") is not None]
    errors = [row.get("message") for row in events if row["type"] == "error"]
    return text, (eot[-1] if eot else None), len(ends), errors


def run_one(config, clip):
    languages, overrides, post = CONFIGS[config]
    audio = clip["path"].read_bytes()
    stats = voice_audio.audio_stats(audio)
    row = {"config": config, "clip": clip["id"], "set": clip["set"], "language": clip["language"],
           "variant": clip.get("variant"), "audio_seconds": round(stats.get("duration_ms", 0) / 1000, 2),
           "voiced_ms": stats.get("voiced_ms"), "rms_dbfs": stats.get("rms_dbfs")}
    try:
        text, eot, turns, errors = stream_clip(clip, clip["language"], overrides)
        if post == "merge":
            text = dg.normalize_transcript(text)
        row.update(transcript=text, latency_ms=eot, turns=turns)
        if errors:
            row["error"] = "; ".join(str(item) for item in errors)[:200]
    except Exception as error:  # noqa: BLE001
        row.update(transcript="", latency_ms=None, error=f"{type(error).__name__}: {str(error)[:180]}")
    return stt.score_row(row, clip, stats, None)


def main():
    configs = sys.argv[1].split(",") if len(sys.argv) > 1 else list(CONFIGS)
    clips = stt.clips()
    rows = []
    for config in configs:
        languages = CONFIGS[config][0]
        items = [clip for clip in clips if clip["language"] in languages]
        started = perf_counter()
        with ThreadPoolExecutor(max_workers=10) as pool:
            rows += list(pool.map(lambda clip: run_one(config, clip), items))
        print(config, len(items), "clips", f"{perf_counter() - started:.0f}s", flush=True)
    stt.CONFIGS.clear()
    stt.CONFIGS.update({config: ("sie", None) for config in configs})  # summarize() iterates its own CONFIGS
    summary = stt.summarize(rows)
    for config in summary:
        summary[config].pop("estimated_cost_usd", None)
        summary[config]["latency_definition"] = "end-of-turn latency: audio past the last word when the turn ended"
    payload = {"clips": len(clips), "method": __doc__.strip().splitlines()[0], "summary": summary, "results": rows}
    out = HERE / ("stt-benchmark.json" if len(sys.argv) <= 2 else sys.argv[2])
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    for config, value in summary.items():
        mine = [row for row in rows if row["config"] == config and row.get("turns") is not None and row.get("transcript")]
        value["clips_split_into_several_turns"] = f"{sum(1 for row in mine if row['turns'] > 1)}/{len(mine)}"
        print(config, value["clips_split_into_several_turns"], "split", json.dumps({key: value.get(key) for key in (
            "clips", "errors", "critical_field_accuracy", "monetary_value_accuracy", "critical_en", "critical_hi",
            "critical_hinglish", "median_wer", "false_speech_on_no_speech_clips_raw", "false_speech_after_pipeline_checks",
            "echo_blocked_by_pipeline", "speech_wrongly_blocked_by_pipeline", "median_latency_ms", "p95_latency_ms")},
            ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
