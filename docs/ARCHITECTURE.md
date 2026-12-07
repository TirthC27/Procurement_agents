# Architecture

BidTrust AI is a React frontend, a Flask backend and MongoDB. AI inference (Superlinked SIE, Groq, Deepgram) is
kept apart from arithmetic, policy and approval. Models read and interpret documents. They never calculate a
price, never decide an award and never write the text of a spoken commercial reply.

```mermaid
flowchart LR
  UI[React app] --> API[Flask API]
  API --> DB[(MongoDB)]
  API --> IN[Input handling: PDF, Excel, CSV, text, image, audio]
  IN --> OCR[SIE LightOnOCR for scans]
  IN --> EX[SIE structured extraction]
  OCR --> EX
  EX --> CTX[Shared context: one extraction per quotation]
  CTX --> SV[Supplier Validation Agent]
  SV --> RFI[RFI Agent]
  SV --> TECH[Technical Agent]
  SV --> FINA[Financial Agent, phase A]
  TECH --> FINB[Financial Agent, phase B]
  RFI --> SUP[Supervisor: agent.py]
  FINB --> SUP
  FINA --> FINB
  SUP --> RANK[Ranking and policy flags]
  RANK --> HUMAN[Human approval]
  HUMAN --> PO[Simulated purchase order and receipt]
```

## Components

| Part | Location | Role |
|---|---|---|
| Frontend | `frontend/` | React 18, TypeScript, Vite, Tailwind. Pages: Dashboard, Tender Manager, Vendors, Procure OS (voice), Consult OS (tender Q&A), ERP, Admin, Hackathon Demo |
| API | `backend/server.py`, `backend/routes/` | Flask blueprints for tenders, submissions, vendors, files, demo, voice, negotiation, operations |
| Agents | `backend/procurement_agents.py` | Four agents, shared context, scheduler, reuse store |
| Supervisor | `backend/agent.py` | The only writer of stages, pricing and ranking. Runs Agent Mode in the backend |
| Money | `backend/financial.py` | Decimal and paise arithmetic, GST, units, budget. See `FINANCIAL_CALCULATION_SPEC.md` |
| Scoring | `backend/financial.py` (`policy_components`) | Weighted price, on-time, delivery and payment scores. See `SCORING_FORMULA_REFERENCE.md` |
| Evidence | `backend/tender_evidence.py` | Indexes tender PDFs and retrieves page-linked clauses |
| Spreadsheets | `backend/spreadsheet.py` | Native cell-by-cell reading with a closed formula evaluator |
| Voice | `backend/voice_negotiation.py`, `routes/negotiation_voice.py`, `routes/negotiation_stream.py`, `deepgram_voice.py` | Validated live negotiation |
| Spend guard | `backend/spend_guard.py` | Per-client and daily limits on inference endpoints |

## Four-agent procurement

Every quotation, from any format, is extracted once into an immutable, versioned shared context. Supplier
Validation runs first. RFI, Technical and Financial phase A then run in a bounded thread pool, and Financial phase B
waits only for Technical's SKU and unit conversion.

| Agent | Checks | Uses |
|---|---|---|
| Supplier Validation | Register identity, GSTIN state code, mock GST and registration flags, quotation belongs to the bidder | Deterministic (`supplier_identity.py`) |
| RFI | On-time history against the 75% minimum, mandatory documents, tender-clause review | SIE BGE-M3 and Qwen3 reranker, Groq reasoning |
| Technical | Catalogue match, alternative sizes ("4 or 6 sq mm" becomes a clarification), approved SKU, units, quantity, delivery | SIE BGE-M3 and Qwen3 reranker, deterministic variant rules |
| Financial | Price and GST fields, payment terms, line totals, charges, printed-total check, price history, mandatory budget | `financial.py` only |

- **Concurrency:** `AGENT_MAX_CONCURRENCY` (default 3), provider limits `SIE_MAX_CONCURRENCY` (4) and
  `GROQ_MAX_CONCURRENCY` (2), per-agent timeout `AGENT_TIMEOUT_S` (240 s).
- **Reuse:** results are stored in the `agent_results` collection, keyed by a hash of each agent's inputs and
  versions. A price-only revision re-runs Financial and reuses the other three. A changed tender document, policy,
  catalogue, supplier or specification forces a fresh run. Provider-pending results are never cached.
- **Stage gates:** `agent.py` requires each agent's result for exactly the current quotation before a stage passes.
- **Modes:** Agent Mode and Manual Mode run the same agents. Neither can award.

## Quotation revision

When a supplier confirms a lower offer, the system creates a new quotation version. The original is kept and
marked superseded. Only the agents whose inputs changed run again.

## Validated live negotiation

1. The browser records one supplier utterance at a time, or streams audio over a WebSocket
   (`/voice-api/negotiations/<id>/stream`) to Deepgram.
2. A deterministic parser and server-side negotiation state (`voice_negotiation.py`) pick the next question
   or counteroffer.
3. Replies are fixed templates filled only with figures from `financial.py` or from the supplier.
4. Each reply passes the financial check, authority and confidentiality rules and SIE Qwen3Guard **before** it is
   spoken. The spoken text is hash-checked in the browser and on the server. A Guard failure or outage fails closed.
5. After the call, an independent SIE Whisper pass over the full recording is reconciled with the live turns. Only
   an agreeing, supplier-confirmed, compliant offer creates a revision.

Counteroffers use the lower-quartile historical net price for the SKU. The budget ceiling is never spoken.

**Speech providers.** Deepgram is the default: Nova-3 and Flux for transcription, Aura-2 for speech. SIE Whisper is
the fallback for transcription and for the post-call check. ElevenLabs and the older Vapi call path are optional and
off by default (`NEGOTIATION_STT=scribe`, `NEGOTIATION_TTS=elevenlabs`, `VAPI_ALLOW_UNGATED=true`).

## Human approval and financial safeguards

- Approval is explicit, by a named reviewer, against the current persisted decision. It creates a simulated
  purchase order and receipt in one MongoDB update. A unique index and a tender-level check prevent a second award.
- All totals come from `financial.py` in integer paise. A supplier-stated total that differs from the computed one
  holds the quotation.
- The mandatory budget ceiling holds any quotation above it.
- Nothing is sent externally: GST checks, WhatsApp delivery and purchase orders are simulated records.
- Inference endpoints are rate-limited (`INFERENCE_HOURLY_LIMIT` per client, default 120; `INFERENCE_DAILY_LIMIT`,
  default 1,500) and can be paused in Admin. `INFERENCE_ACCESS_TOKEN` adds a header check. The frontend copy of
  that token is visible to visitors, so it is a bot filter, not a secret.

## Data

MongoDB database `db`. Main collections: tenders, submissions, vendors, runs and traces, agent results,
negotiation sessions, speech events, purchase orders and receipts. The synthetic dataset has 20 suppliers,
100 catalogue products, 10 tenders and 100 historical quotes, created in code (`backend/demo_data.py`).
Supplier registration, performance history and ERP events are simulated.

## Fallbacks

A SIE failure is shown and never replaced with invented output. A Groq failure leaves the deterministic policy
outcome usable and records the explanation error. Deepgram falls back to SIE Whisper for transcription.
