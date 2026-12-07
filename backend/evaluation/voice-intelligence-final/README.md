# voice-intelligence-final

Benchmarks and browser-audio results for the repaired validated voice negotiation. See `docs/BENCHMARKS.md` at the repository root. All data is synthetic, and all provider calls were live and uncached.

| File | What |
|---|---|
| `conversation_dataset.py` | 76 labelled cases (60 core + 16 held-out paraphrases), English/Hindi/Hinglish |
| `run_reasoning_benchmark.py` | Interprets each case with a model, then grounds and applies it with the production engine |
| `final-rb-sie.json`, `final-rb-groq120b.json` | Final-engine results (DeepSeek-V4.1-Flash, Gemma-4-31B, Qwen3.8-27B on SIE; gpt-oss-120b on Groq; deterministic baseline) |
| `rb-sie.json`, `rb-groq-oss20b.json`, `rb-groq-oss120b.json`, `rb-groq-qwen.json` | First runs on an earlier engine version (kept for history) |
| `reasoning-deterministic-check.json` | Label sanity run (deterministic only) |
| `run_phrasing_benchmark.py`, `phrasing-benchmark.json` | Wording of 35 approved actions, accepted only if every pre-speech check passes |
| `run_stt_benchmark.py`, `stt-benchmark.json`, `stt-benchmark-rescored.json` | 91 clips × 5 STT configurations; the re-scored file applies the final parser to the same transcripts |
| `summarize_browser_sessions.py`, `browser-audio-sessions.json` | 47 browser supplier turns: latency breakdown, gate coverage, outcomes |

Re-run (from `backend`):

```
.venv/Scripts/python.exe -X utf8 evaluation/voice-intelligence-final/run_reasoning_benchmark.py --models deterministic,sie:deepseek-ai/DeepSeek-V4.1-Flash-1017 --out mine.json
```

The Groq account's 8,000 tokens per minute limit makes Groq runs slow: use `groq-compact:` specs with `--workers 1`.
