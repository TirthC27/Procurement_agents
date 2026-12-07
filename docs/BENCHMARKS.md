# Benchmarks

Every result below uses **synthetic data** on one developer machine (Windows, local MongoDB, Superlinked SIE
Serverless, Groq). They are software measurements. They are not production customer outcomes, and small samples
do not support claims about general procurement accuracy. Raw artifacts are in `backend/evaluation/`. Each section
names its artifact.

## 1. Catalogue matching (40 frozen held-out queries)

Artifact: `held-out.json`. Report: `backend/evaluation/REPORT.md`. Provenance: `BENCHMARK_PROVENANCE.md`.

| Matcher | Correct outcomes | Note |
|---|---:|---|
| Original SIE (embedding + rerank) | 28/40 | |
| Optimized SIE | 39/40 | One ambiguous size accepted incorrectly. The approval workflow adds a clarification guard for explicit alternatives. |
| Groq-only | 40/40 | One batch call, so per-query time is amortized |

Original 16-case demo run (5 Dec 2026): exact/alias 10/16, Groq-only 16/16, SIE embeddings + reranking 14/16, with
no incorrect accepted matches. Extraction matched 32/32 checked fields on four fixtures. Providers reported
28,254 SIE tokens and 9,118 Groq tokens; the partial list-price estimate was US$0.012886 for 39 of 40 model calls.
Batching and cache conditions differ between arms, so timings describe the implementations, not model speed.

**Reproduction note.** Counts reproduce from `held-out.json`. The latencies in `REPORT.md` come from an earlier run:
optimized median/p95 is 518/6,881 ms in the artifact against 478/5,386 ms reported.

## 2. Tender-document questions (44 held-out, 8 development)

Corpus: a 60-page ESIC pumps tender and a 50-page IIT Delhi HVAC tender. Labels: `tender_questions.tsv`.
Artifacts: `tender-*.json`. Reports: `TENDER_REPORT.md`, `TENDER_OPTIMIZATION.md`.

- Dense retrieval 32/44 and reranking 31/44 reproduce exactly.
- The optimized profile was reported as 8/10 before a resumed run. The artifact records **12/14 successfully scored**,
  which is 12/44 of attempted questions, with 30 provider failures (Groq quota) not counted as correct.
- On the 14 questions all three profiles answered: dense 11/14, reranking 12/14, optimized 12/14. The optimized
  profile shows no accuracy gain over reranking on this evidence.

## 3. Spreadsheet quotations (14 inputs: 12 spreadsheets, 2 WhatsApp texts)

Artifact: `spreadsheet-benchmark.json`. Report: `SPREADSHEET_REPORT.md`. Fixtures: `test_data/quotations/excel/`.

| Measure | Result (fresh and cached passes) |
|---|---:|
| Extraction fields | 62/62 |
| Financial fields | 72/72 |
| Catalogue matching (including abstention) | 14/14 |
| Procurement decision | 14/14 |

Median end-to-end evaluation, fresh: 9,967 ms (range 8,246 to 23,471). Structured extraction is the slowest step at a
median of 8,102 ms. Spreadsheet parsing itself takes a median of 8.7 ms. An earlier run scored 62/63 because one
label expected a validity the message did not state. The label was corrected; no code changed.

## 4. Serial versus parallel agents (n = 12 per arm)

Artifacts: `final-sprint/multi-agent-benchmark.json`, `final-sprint/selective-reevaluation.json`. Setup: a 60-page
indexed tender, Deccan PDF, Narmada WhatsApp, Konkan Excel; 4 repetitions per quotation per arm, arms alternated.

| Median | Fresh serial | Fresh parallel |
|---|---:|---:|
| End-to-end per quotation | 23.91 s | 19.69 s |
| Agent phase | 14.56 s | 10.70 s |
| Decision accuracy | 12/12 | 12/12 |

Fresh agent phase speedup 1.36× (−26.5%), end-to-end 1.21×. Groq returned HTTP 429 in some fresh runs of both arms,
so variance is high (agent phase 3.7 to 18.2 s). Cached runs gain about 3% and the absolute gain is negligible.

**Selective re-evaluation** (Konkan ₹125 to ₹108, n = 3 per arm): full re-evaluation took 3.91 s median with 6 model
requests. Reusing three agents took 5.1 ms with none. Totals and ranking were identical (₹10,800 / ₹1,944 / ₹12,744;
Deccan 88.75, Konkan 87.53).

## 5. Voice

### Transcription on synthetic clips (63 clips: 33 English, 13 Hindi, 17 Hinglish)

Artifact: `final-sprint/voice-stt-benchmark-run1-rescored.json` (same transcripts re-scored after a formatting defect
in the first summary; no new inference).

| Config | All facts correct | Critical commercial fields | Median / p95 latency |
|---|---:|---:|---|
| SIE Whisper with vocabulary prompt | 48/63 | 114/138 | 681 / 988 ms |
| SIE Whisper, no prompt | 47/63 | 106/138 | 679 / 946 ms |
| SIE Parakeet TDT 0.6B v3 | 31/63 | 78/138 | 468 / 616 ms |

Hindi clips: 13/13 with Whisper. Hinglish clips: 3/17, partly because an English synthetic voice reading romanized
Hindi is unnatural audio.

### Deepgram Flux (English), 55 clips, 4.13 minutes of audio

Artifacts: `deepgram-voice/stt-benchmark.json`, `stt-benchmark-eot.json`. Critical fields 122/127, monetary values
29/30, median word error rate 0.0, median end-of-turn latency 1,200 ms (p95 1,920 ms). Two no-speech clips produced
no speech. One echo clip was blocked by the pipeline's echo check. English only, synthetic audio, small sample.

### Live negotiation sessions

Artifact: `final-sprint/voice-live-sessions.json` (earlier SIE Whisper pipeline). Nine Chromium sessions with a fake
microphone playing synthetic supplier speech, 51 turns: 60/60 replies passed the pre-speech gate, every speech-start
hash matched. Median endpoint-to-speech time was 3.88 s (p95 4.50 s). Transcript replay
(`voice-replay-benchmark.json`, real Guard, no audio): 13/13 scenarios and 82/82 replies passed, Guard median 1,009 ms.
Zero incorrect financial statements and zero incorrect revisions in these runs. This is a small controlled sample,
not proof of complete safety. No human speaker took part.

## 6. Mathematical audit

`backend/tests/test_mathematics.py` (48 tests) checks money parsing, GST per line, printed-total mismatch, units,
budget ceilings (500 random budgets never admit an over-budget total), savings, scoring (weights sum to 100,
deterministic ties) and award-equals-receipt-equals-ERP amounts. Reference values are calculated by hand in the
test comments.

## 7. Not measured

- **Manual versus AI time.** No human participant timed a manual run. See `MANUAL_VS_AI_WORKSHEET.md`. The
  "30 days to about 7 days" enterprise outcome is a projection, not a measurement.
- Live human speech, Deepgram on Hindi and Hinglish, and mid-call disconnects are not covered by live runs.
- No result here has been checked against real supplier documents.

## Reproducing

Some summary scripts (`deepgram-voice/latency_breakdown.py`, `elevenlabs-voice-final/summarize_browser_sessions.py`,
`voice-intelligence-final/summarize_browser_sessions.py`) read raw browser-session exports that are not published
(they contain per-turn transcripts and are kept out of the repository). Their summary JSON files are published.

From `backend/` with SIE and Groq keys set (each benchmark makes hosted-model calls and costs credits):

```powershell
& .venv/Scripts/python.exe -m evaluation.load_tenders
& .venv/Scripts/python.exe -m evaluation.run_tender --split held --k 6 --pool 12 --output evaluation/tender-held.json
& .venv/Scripts/python.exe -m evaluation.run_spreadsheets
& .venv/Scripts/python.exe -m evaluation.run_multi_agent --tender <indexed tender id> --reps 4 --cached-reps 4 --selective-reps 3
& .venv/Scripts/python.exe -m evaluation.run_voice_stt
```

Use `--resume` on `run_tender` after a provider rate limit. See `backend/evaluation/README.md` for the catalogue
benchmark.
