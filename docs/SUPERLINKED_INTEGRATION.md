# Superlinked integration

Superlinked SIE Serverless is the primary intelligence layer. Every model call goes through one gateway
(`backend/demo_models.py`), with bounded concurrency (`SIE_MAX_CONCURRENCY`, default 4), retry with backoff and a
trace entry per call. A SIE failure is shown to the user and is never replaced with invented output.

Superlinked has permission to republish this project as an example.

## What SIE does in BidTrust

| SIE capability | Default model (env variable) | Used for | Where |
|---|---|---|---|
| OCR | `lightonai/LightOnOCR-3-4B` (`SIE_OCR_MODEL`) | Image and scanned quotation pages, image-heavy tender pages | Quotation intake, tender indexing |
| Structured extraction | `Qwen/Qwen3.8-27B-FP8` (`SIE_EXTRACT_MODEL`) | Typed quote fields from PDF, Excel rows, text and OCR output. Also classifies unknown spreadsheet headers | Shared extraction for all four agents |
| Embeddings | `BAAI/bge-m3` (`SIE_EMBED_MODEL`) | Catalogue matching, tender-passage retrieval (combined with lexical search by reciprocal rank fusion) | Technical and RFI agents, Consult OS |
| Reranking | `Qwen/Qwen3-Reranker-0.6B` (`SIE_RERANK_MODEL`) | Orders catalogue candidates and tender passages. Abstention uses a score threshold, a margin and a variant check | Technical and RFI agents |
| Conversational reasoning | `deepseek-ai/DeepSeek-V4.1-Flash-1017` (`NEGOTIATION_MODEL`, `NEGOTIATION_AGENT_MODEL`) | Interprets supplier turns in the negotiation. Optional, with a deterministic interpreter as fallback | Voice negotiation |
| Safety guard | `Qwen/Qwen3Guard-Gen-4B` (`SIE_GUARD_MODEL`) | Checks every buyer reply before it is spoken and every outgoing supplier notice. Fails closed | Negotiation, notices |
| Speech to text | `openai/whisper-large-v3-turbo` (`SIE_WHISPER_MODEL`) | Voice notes, per-turn fallback transcription, and the independent post-call transcript of the full recording | Procure OS |

Model names are environment variables, so they can be changed without code edits. See `backend/.env.example`.

## What SIE does not do

- It does not calculate prices, taxes, scores or totals. `financial.py` does, in integer paise.
- It does not decide eligibility, ranking or award. Policy rules, the supervisor and a human do.
- It does not write the text of spoken commercial replies. Templates do. SIE Guard only checks them.
- Groq handles tender-clause reasoning and reviewer explanations, with an SIE reasoning fallback.
- Deepgram is the default live speech provider (see below). SIE Whisper is its fallback.

## Why SIE here

- **One provider, many capabilities.** OCR, extraction, retrieval, reranking, safety and transcription share one
  key and one client wrapper.
- **Measured retrieval gain.** On 40 frozen catalogue queries, original SIE scored 28/40 and the optimized profile
  (tuned instruction, score margin, variant check) scored 39/40. See `BENCHMARKS.md`.
- **Pre-speech safety.** Guard median latency was 409 ms in live sessions, short enough to run before every reply.

## Limits observed

- SIE Whisper has no streaming interface. Turn-level transcription is used, at about 2 s per live turn (median).
- Short Hindi words and synthetic Hinglish were misheard in benchmark clips (see `BENCHMARKS.md`).
- Rerank and cosine scores are raw model scores, not probabilities.
- Extraction on spreadsheets took a median of 8.1 s per file (Qwen3.8-27B-FP8), the slowest single step.

## Deepgram and live voice

Deepgram is the default live speech provider when `DEEPGRAM_API_KEY` is set: Flux (English) and Nova-3 (multilingual)
transcribe the supplier, and Aura-2 speaks approved replies. Browser audio streams over a WebSocket to the Flask
backend, which forwards it to Deepgram. The key stays on the server. SIE Whisper still performs the post-call
verification, and it replaces Deepgram transcription if Deepgram is unavailable.
