"""Speech-to-text comparison for the ElevenLabs voice agent. Reuses the labelled 91-clip benchmark and scoring of
evaluation/voice-intelligence-final/run_stt_benchmark.py unchanged, and adds the providers available today:

  sie_none        SIE whisper-large-v3-turbo, no prompt (current baseline, re-run today)
  sie_parakeet    SIE nvidia/parakeet-tdt-0.6b-v3 (newly listed on the account; European languages, no Hindi)
  scribe_v3       ElevenLabs Scribe v3, language_code from the session language + secondary language, digits
  scribe_v3_terms Scribe v3 as above plus keyterm prompting (GST, per metre, rupees, inclusive, exclusive)

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/elevenlabs-voice-final/run_stt_comparison.py
"""
import importlib.util
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))
spec = importlib.util.spec_from_file_location("stt", BACKEND / "evaluation" / "voice-intelligence-final" / "run_stt_benchmark.py")
stt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stt)
import elevenlabs_voice as el  # noqa: E402
import voice_audio  # noqa: E402
from demo_models import DemoModels, ModelFailure  # noqa: E402

stt.CONFIGS.clear()
stt.CONFIGS.update({"sie_none": ("sie", None), "sie_parakeet": ("sie-model", "nvidia/parakeet-tdt-0.6b-v3"),
                    "scribe_v3": ("scribe", False), "scribe_v3_terms": ("scribe", True)})
SCRIBE_PER_HOUR = 0.40  # ElevenLabs list price per audio hour (API pricing page); free-plan hours are included quota


def run_one(models, config, clip):
    provider, option = stt.CONFIGS[config]
    audio = clip["path"].read_bytes()
    stats = voice_audio.audio_stats(audio)
    row = {"config": config, "clip": clip["id"], "set": clip["set"], "language": clip["language"],
           "variant": clip.get("variant"), "audio_seconds": round(stats.get("duration_ms", 0) / 1000, 2),
           "voiced_ms": stats.get("voiced_ms"), "rms_dbfs": stats.get("rms_dbfs")}
    started = perf_counter()
    try:
        if provider == "sie":
            result = models.transcribe(audio, "wav", f"STT · {config} · {clip['id']}", cached=False)
        elif provider == "sie-model":
            result = models.transcribe(audio, "wav", f"STT · {config} · {clip['id']}", model=option, cached=False)
        else:
            result = el.transcribe(audio, language=clip["language"], keyterms=option)
            row["stt_language"] = result.get("language_code")
        row["transcript"] = result["text"]
    except (ModelFailure, el.ElevenLabsError) as error:
        row["error"] = str(error)[:200]
        row["transcript"] = ""
    row["latency_ms"] = round((perf_counter() - started) * 1000, 1)
    return stt.score_row(row, clip, stats, None)


def main():
    configs = sys.argv[1].split(",") if len(sys.argv) > 1 else list(stt.CONFIGS)
    items = stt.clips()
    models = DemoModels(lambda entry: None)
    rows = []
    for config in configs:
        started = perf_counter()
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows += list(pool.map(lambda clip: run_one(models, config, clip), items))
        print(config, f"{perf_counter() - started:.0f}s", flush=True)
    summary = {}
    original = stt.SIE_PER_MINUTE
    for config in configs:
        mine = [row for row in rows if row["config"] == config]
        provider = stt.CONFIGS[config][0]
        stt.CONFIGS_BACKUP = dict(stt.CONFIGS)
        part = stt.summarize(mine) if provider == "sie" else None
        if part is None:
            # summarize() prices by provider; compute the same metrics with a neutral provider entry.
            saved = dict(stt.CONFIGS)
            stt.CONFIGS.clear()
            stt.CONFIGS[config] = ("sie", None)
            part = stt.summarize(mine)
            stt.CONFIGS.clear()
            stt.CONFIGS.update(saved)
            minutes = part[config]["audio_minutes"]
            part[config]["estimated_cost_usd"] = round(minutes / 60 * SCRIBE_PER_HOUR, 5) if provider == "scribe" \
                else round(minutes * original, 5)
        summary.update(part)
    payload = {"clips": len(items), "datasets": ["test_data/voice_benchmark (63 clips)",
                                                 "test_data/voice_benchmark/failure_fixtures (28 clips)"],
               "voices": "Synthetic Windows OneCore voices and ffmpeg variants; no human recordings.",
               "method": "One request per clip per configuration, 3 concurrent, no cache; scoring identical to "
                         "voice-intelligence-final/run_stt_benchmark.py.", "summary": summary, "results": rows}
    (HERE / "stt-comparison.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    for config, value in summary.items():
        print(config, json.dumps({key: value[key] for key in ("critical_field_accuracy", "monetary_value_accuracy", "critical_en",
                                                              "critical_hi", "critical_hinglish", "false_speech_on_no_speech_clips_raw",
                                                              "false_speech_after_pipeline_checks", "echo_blocked_by_pipeline",
                                                              "speech_wrongly_blocked_by_pipeline", "median_latency_ms",
                                                              "p95_latency_ms", "errors")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
