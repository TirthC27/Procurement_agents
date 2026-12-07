# ElevenLabs voice agent: benchmark artifacts

All runs were made on 7 Dec 2026 with live providers (Superlinked SIE, ElevenLabs) and no inference cache. Supplier
speech in the benchmarks is synthetic (Windows OneCore voices), except `deccan-session-audio/`, which is the project
owner's recorded audio from the failed human session. Historical artifacts in `../voice-intelligence-final/` and
`../final-sprint/` are unchanged.

| File | What it contains |
|---|---|
| `probe_providers.py`, `provider-capabilities.json` | SIE model catalogue visible to the account (55 models), ElevenLabs voices visible to the key, and the permission errors (`user_read` and `models_read` are missing) |
| `probe_tts.py`, `tts-probe.json`, `audio-samples/` | Which ElevenLabs models and voices this account can synthesize with, the server-measured time to first byte, and the WAV samples (Voice Library voices: HTTP 402 on the free plan) |
| `voice_intelligibility.py`, `voice-intelligibility.json` | Each voice sample re-transcribed by Scribe v3 and SIE Whisper; checks whether the figures 127 and 100 come back correctly |
| `run_stt_comparison.py`, `stt-comparison.json` | 91-clip speech-to-text comparison: SIE Whisper (baseline), SIE Parakeet, Scribe v3, Scribe v3 with keyterms. Scoring is identical to `voice-intelligence-final/run_stt_benchmark.py` |
| `investigate_deccan_session.py`, `deccan-session-investigation.json`, `deccan-session-audio/` | Root-cause evidence from the latest human Deccan session: stored supplier-turn audio, the live transcripts, today's re-transcription by Whisper and Scribe, the timeline, counteroffer states |
| `run_agent_conversations.py`, `show_conversations.py`, `agent-conversations-run1.json`, `agent-conversations-run2.json`, `agent-conversations-run3-light-schema.json` | Multi-turn benchmark: 8 reactive simulated-supplier scenarios plus 2 transcript replays of the historical failures, per model. Run 1 had simulator bugs and a metric bug, both fixed for run 2. Run 3 is the selected model with the lighter output schema that ships |
| `probe_glm.py` | Why GLM-5.4 and GLM-5.3-Flash failed in run 1: they need a 4,000-token budget for mandatory reasoning (21.7 s and 9.8 s per turn), and every request variant that disables thinking returns HTTP 400 |
| `summarize_browser_sessions.py`, `browser-latency.json` | End-to-end latency of the browser runs, from the moment the supplier stops speaking to the first buyer audio, with the per-stage breakdown |
| `trace_latency.py`, `agent_usage.py`, `elevenlabs_usage.py`, `usage_window.py` | Diagnostics: provider durations from session traces, agent token and credit use, ElevenLabs characters used, spend-guard window |
| `run_test_server.py` | The Flask app with `INFERENCE_HOURLY_LIMIT=400`, used for the automated browser suite (one browser negotiation uses about 15 counted requests, and the default limit is 120 per hour) |

Usage (from `backend`): `.venv/Scripts/python.exe -X utf8 evaluation/elevenlabs-voice-final/<script>.py`.
