Workflow: An Indian procurement reviewer compares supplier quotations, checks catalogue compatibility and policy, and prepares a purchase order for approval.  
Input: Supplier quotations arrive as PDFs, photos or scans, and WhatsApp-style text in English, Hindi, or Hinglish.  
Action: BidTrust extracts typed quote fields, matches products, holds or clarifies exceptions, and prepares a simulated purchase order for explicit human approval.  
Proof: Inspect the source, SIE requests and scores, policy evidence, guarded messages, and MongoDB-backed simulated receipt in Hackathon Demo.

Superlinked has permission to republish this project as an example.

# BidTrust AI · Infer-a-Thon Track 1

BidTrust is a synthetic supplier-quotation workflow for Indian procurement. The competition workflow is available under **Hackathon Demo** in the existing React app. It keeps AI inference separate from financial arithmetic and approval. It uses Flask and MongoDB alongside Superlinked SIE Serverless and Groq.

## Start locally

Prerequisites are Python 3.11+, Node 20.19+ or 22.12+, and a running local MongoDB instance. The setup below uses PowerShell from the repository root.

```powershell
py -3.11 -m venv backend/.venv
& backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
if (-not (Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
if (-not (Test-Path frontend/.env.local)) { Copy-Item frontend/.env.example frontend/.env.local }
```

Set `SIE_API_KEY` and `GROQ_API_KEY` in `backend/.env`. Use a US-region inference key from the [Superlinked console](https://console.superlinked.com). Keep this file local. The frontend needs only the Flask address. See the [Serverless quickstart](https://superlinked.com/serverless/quickstart) for SIE authentication and the [model catalogue](https://superlinked.com/models) for available models.

Run the backend and frontend in separate terminals.

```powershell
cd backend
& .venv/Scripts/python.exe -m flask --app server run --host 127.0.0.1 --port 8000
```

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

Open [Hackathon Demo](http://127.0.0.1:5173/hackathon-demo) and sign in with `admin@demo.com` and `demo123`. The fixtures are built in. No DB seeding script is required. **Reset scenario** restores the original inputs and clears the page’s active run. It preserves prior synthetic run records and benchmark results in MongoDB. A cold provider model may take time to start. The trace identifies the waiting stage.

## Run the five cases

| Case | Input | Expected result |
|---|---|---|
| PDF quotation analysis | English supplier PDF | Structured quotation, grounded evidence, and an approval-ready simulated order. |
| Hinglish catalogue matching | Pasted WhatsApp-style supplier text | Resolve the misspelled wire description to `CBL-4-FRLS` and show alternative candidates and scores. |
| Compare three supplier quotes | PDF, photographed quote, and Hindi supplier text | Normalize tax-inclusive and tax-exclusive prices. Rank eligible suppliers while holding the cheapest quote for policy violations. |
| Ambiguous pipe diameter | Hindi supplier text | Abstain on the missing diameter and dispatch a guarded simulated clarification. |
| Mandatory compliance hold | English supplier text | Hold the quote because its supplier cannot be verified by the mock GST register. Approval stays unavailable. |

For an eligible run, review the evidence, confirm as the demo reviewer, and approve or reject. Approval checks the current persisted decision, guards the approval notice, and commits a synthetic purchase order and receipt in one MongoDB update. The demo reviewer field records a human action in the sandbox. It is not an enterprise identity or authorization system. Run with synthetic or approved demo data only because the inference steps send content to model providers.

## Supplier voice demo

Open [Procure OS](http://127.0.0.1:5173/procure-os). **Voice Note Mode** accepts a built-in English, Hindi, or Hinglish sample, an audio upload, or a microphone recording. SIE Whisper transcribes the supplier audio. SIE extracts the quote and the existing catalogue matcher and procurement rules evaluate it. Review the exact supplier excerpts, price changes before GST, compliance flags, and guarded notices.

For **Live Vendor Calling Mode**, add `VAPI_PRIVATE_API_KEY` to `backend/.env` and restart Flask. Set `VAPI_ORG_ID` if Flask cannot discover a Vapi organization for the key. Join the demo from an app origin listed in `APP_ORIGINS` (default `http://127.0.0.1:5173` and `http://localhost:5173`) and allow microphone access. Calls from non-loopback clients additionally require `VAPI_ALLOW_REMOTE=true`. Role-play the selected supplier, end the call, and select **Process completed recording**. Vapi hosts the browser audio call and uses Groq for negotiation. To bill the live Groq usage directly to your Groq account, configure the existing Groq key in Vapi's Provider Keys settings. The Flask integration already uses its local Groq key for policy explanations.

Vapi uses Deepgram Nova-3 Multilingual during the conversation. SIE Whisper processes the recordings after the call. Vapi offers a custom streaming transcriber interface but has no built-in Superlinked provider. Only the supplier track can establish a supplier commitment. SIE Guard checks simulated outgoing notices, and the existing human review step governs approval. Web calls avoid telephone charges. Vapi and inference usage can still incur charges. [Vapi API keys](https://docs.vapi.ai/security-and-privacy/api-keys), [Vapi custom transcribers](https://docs.vapi.ai/customization/custom-transcriber), [Vapi Groq setup](https://docs.vapi.ai/providers/model/groq), [SIE Whisper](https://superlinked.com/models/openai-whisper-large-v3-turbo).

### Measured demo runs

| Synthetic input | Quoted rate change | Savings before GST | Processing wall time | SIE credits | Estimated text inference | Vapi charge |
|---|---:|---:|---:|---:|---:|---:|
| English voice note | ₹120 → ₹110 per m | ₹1,000 | 16.05 s | 214 | $0.00210 | — |
| Hindi voice note | ₹70 → ₹60 per m | ₹500 | 15.89 s | 201 | $0.00209 | — |
| Hinglish voice note | ₹120 → ₹110 per m | ₹1,000 | 20.17 s | 238 | $0.00225 | — |
| English browser call | ₹120 → ₹110 per m | ₹1,000 | 23.34 s after the call | 653 | $0.00206 | $0.08400 |

The English browser call lasted 64.4 seconds. The AI buyer asked for a lower rate and the synthetic supplier confirmed ₹110 per metre. Whisper transcribed both recording tracks. The supplier track yielded 100 m of `CBL-4-FRLS`, 7-day delivery, 30-day payment, and a ₹12,980 quotation including GST. Explicit approval passed Guard and produced a simulated receipt. Another live test omitted key facts from the supplier transcript and correctly required clarification. An English note recorded in Chromium also reached approval in 11.56 seconds. The browser call tests used synthetic English speech. Hindi and Hinglish were verified with voice notes.

SIE credits are returned by the provider. Estimated text inference covers stages with available rates and excludes Whisper and Vapi. Processing wall time excludes the live call, Vapi's finalization wait, and human review.

## Tender document evidence

Open a tender in **Tender Manager** and select **View Tender** to use the existing Consult OS screen. Upload a PDF or index an existing attachment. The same path supports documents from 1 to 250 pages and up to 24 MiB. The viewer links each evidence excerpt to its original PDF page. The category buttons extract overview, specifications, eligibility, financial terms, and delivery requirements. The existing chat answers from the indexed passages or searches clauses, with an optional section filter.

PDFium extracts each page and SIE LightOnOCR handles image-heavy pages with little text. The index preserves PDF page numbers, headings, overlapping passages, and a versioned SHA-256 fingerprint. PDFPlumber extracts visible tables on demand in the page viewer. BGE-M3 encodes the passages, and RRF combines lexical and dense candidates before Qwen3 reranking. Nearby passages and linked annexures can extend the answer context. Groq receives only selected passages for interactive queries. The server verifies excerpt text and derives page numbers from the index.

## Tender Manager evaluation and award

Tender Manager uses the same evaluation engine as the five cases. In a tender's leaderboard, **Add supplier submission** acts as a simulated supplier portal. It links the bid to a supplier in the synthetic register and uploads a PDF, PNG or JPEG quotation under 2 MiB. The upload starts SIE extraction, catalogue matching, the deterministic policy and the tender-evidence check against **that tender**. A run never falls back to a demo RFQ. A tender's catalogue line items are entered in **Create Tender** or derived from its indexed PDF. Derivation uses the cited requirement page, SIE structured extraction and the SIE catalogue matcher, and keeps only grounded, unambiguous matches. A tender without line items receives a clarification instead of a guess.

Each submission records a register supplier ID. A quotation naming a different supplier, or one filed by an unregistered bidder, is held. Section scores (verification, eligibility, technical, financial and final review) are computed from the policy checks. The overall score is left blank when an assessment is incomplete. Eligible submissions are ranked with the same policy weights as the quote comparison. **Finalize Pricing** records the evaluated quotation total and never awards or commits funds. Stage approvals record the reviewer's name. **Award Decision › Open Demo Approval** opens the same evaluation in the existing approval screen. Approval then marks the tender `awarded` with the supplier, amount, submission, quotation, evaluation and simulated PO, and moves the winning submission to stage 6. A unique index and a tender-level check prevent a second award. The Dashboard, Vendors, the vendor profile and the mock ERP ledger read the same award record.

The existing supplier and award workflows show findings against linked tender attachments. Numerical comparisons use stated limits with matching units. Supported, explicit conflicts surface as policy flags. Other AI findings are interpretations with source excerpts. Procure OS retrieves tender clauses before the Vapi call and checks the supplier track after SIE Whisper transcription. The existing approval records a guarded simulated receipt.

To reproduce the benchmark, start Flask locally with the existing SIE and Groq keys. From `backend`, run the following. Each benchmark invokes the hosted models and writes its measured results.

```powershell
& .venv/Scripts/python.exe -m evaluation.load_tenders
& .venv/Scripts/python.exe -m evaluation.run_tender --split dev --profile optimized --k 6 --pool 12 --no-neighbor --output evaluation/tender-dev-compact.json
& .venv/Scripts/python.exe -m evaluation.run_tender --split held --k 6 --pool 12 --output evaluation/tender-held.json
& .venv/Scripts/python.exe -m evaluation.run_tender --split dev --scale --k 6 --pool 12 --output evaluation/tender-scale.json
```

The reference corpus contains the 60-page ESIC pumps and dewatering re-tender and the 50-page IIT Delhi HVAC maintenance tender. The question file freezes 8 development questions and 44 held-out questions with independently read answer and source-page labels. [ESIC original PDF](https://sropune.esic.gov.in/attachments/tenderfile/NOTICE_INVITING_TENDER_NIT_for_Supply_Installation_Testing_and_Commissioning_of_Pump_Sets_and_Dewatering_System_including_E_M_Works_related_to_Plumbing_and_Drainage_System_English_1772442464.pdf) · [IIT Delhi original PDF](https://home.iitd.ac.in/public/storage/tenders_archives/2984.pdf) · [Evaluation labels](backend/evaluation/tender_questions.tsv).

Use `--resume` with the same benchmark command after a provider rate limit. It preserves completed batches and retries affected questions. `TENDER_GROQ_MODEL` optionally configures indexed tender reasoning independently of the default Groq model. The benchmark uses `GROQ_MODEL` consistently across comparison arms. Setup, examples, limitations, and measured results are in the [tender evidence report](backend/evaluation/TENDER_REPORT.md).

The [final retrieval report](backend/evaluation/TENDER_OPTIMIZATION.md) records the failure analysis, multivector experiments, and validation of the five-passage profile on 14 fresh questions.

## Architecture

```mermaid
flowchart LR
  UI[React Hackathon Demo] --> API[Flask demo routes]
  API --> DB[(MongoDB runs, traces, outbox, receipts)]
  API --> PDF[PDFium text extraction and image preparation]
  PDF --> OCR[SIE LightOnOCR for images and scans]
  PDF --> E[SIE structured quote extraction]
  OCR --> E
  E --> R[SIE BGE-M3 embeddings and Qwen3 reranker]
  R --> P[Deterministic prices, policy, abstention and ranking]
  Data[Synthetic catalogue, supplier register and history] --> P
  P --> G[Groq reviewer explanation]
  P --> H[Human approval or hold]
  P --> M[Supplier-language notice]
  H --> M
  M --> S[SIE Qwen3Guard]
  S -->|Safe| DB
  S -->|Unsafe, uncertain or unavailable| B[Recorded block]
```

The trace shows live provider and model IDs, model results, request IDs when available, and elapsed request time measured by BidTrust. Catalogue vectors reused in the same backend process are labeled cached. A SIE failure is surfaced and never replaced with fabricated model output. A Groq failure leaves the deterministic policy outcome usable and records the explanation error. Rerank and cosine scores are raw model scores. The demo abstains using an explicit threshold, score margin, and a variant compatibility check.

The dataset includes 20 synthetic suppliers, 100 catalogue products, 10 tenders and 100 historical quotes. Supplier registration, GST checks, performance history, WhatsApp delivery, and purchase-order execution use simulated records. No external business transaction or message is sent. **Vendors** reads the synthetic supplier register, with each supplier's evaluated quotes, negotiations, submissions and awards. **ERP System** is a mock ledger for the simulated purchase orders, where acknowledgement, goods receipt and invoice matching are recorded events. **Admin** shows provider configuration and the inference-spending controls.

Hosted deployments are protected from uncontrolled inference spend. Every endpoint that starts SIE, Groq or Vapi work counts against `INFERENCE_HOURLY_LIMIT` per client (default 120) and `INFERENCE_DAILY_LIMIT` in total (default 1,500). An administrator can pause inference in Admin › System. Setting `INFERENCE_ACCESS_TOKEN` requires an `X-BidTrust-Access` header, which the frontend sends from `VITE_INFERENCE_ACCESS_TOKEN`. That frontend value is visible to page visitors, so treat it as a bot filter rather than a secret. Work interrupted by a backend restart is marked interrupted, and completed benchmark results are kept.

## Benchmark and tests

In **Hackathon Demo**, select **Run live benchmark** to evaluate exact/alias matching, Groq-only matching, original SIE, and optimized SIE on the same 40 frozen holdout queries. The benchmark also checks eight extracted fields on four quote fixtures. It reports outcome accuracy, incorrect accepted matches, abstention rate, Recall@4, retrieval MRR, latency and available provider token usage. Groq-only runs as one batch, so its displayed per-query time is amortized. For default models with sufficient provider-reported usage, the UI estimates cost using list price and reports call coverage. The [retrieval optimization report](backend/evaluation/REPORT.md) records the root cause, ablations, 100–5,000 product measurements, and remaining limitations. [Reproduction instructions](backend/evaluation/README.md) · [SIE list prices](https://superlinked.com/models) · [Groq model pricing](https://console.groq.com/docs/model/qwen/qwen3.8-27b)

The frozen holdout measured **28/40 original SIE**, **39/40 optimized SIE**, and **40/40 Groq-only**. The optimized matcher accepted one ambiguous size incorrectly. The approval workflow applies an additional clarification guard for explicit alternatives. This guard does not change the recorded matching score.

### Original 16-case demo run

The live run `cf61761626074d3693906d4d5e6ba1ae` completed on 5 December 2026. This is a small synthetic test set and should not be used to infer general procurement accuracy.

| Matcher | Correct outcomes | Incorrect accepted matches | Abstentions | Wall time |
|---|---:|---:|---:|---:|
| Exact and alias | 10/16 (62.5%) | 0 | 10 | Below timer display precision |
| Groq-only | 16/16 (100%) | 0 | 4 | 1,235 ms batch (77.19 ms per query, amortized) |
| SIE embeddings + reranking | 14/16 (87.5%) | 0 | 6 | 2,562.5 ms median per query |

The extra SIE abstentions were on a PVC wire specified using the expanded material name and a misspelled bump-cap description. Extraction matched **32/32** checked fields across four fixtures. Providers reported 28,254 SIE tokens and 9,118 Groq tokens. The partial list-price estimate was **US$0.012886** for 39 of 40 completed model calls. Catalogue embeddings were warm during the matching run. The batching and cache conditions differ, so the timing figures describe the observed implementations rather than isolating model speed. Groq reasoning in the proposed workflow explains the SIE outcome without overriding the match or abstention.

```powershell
# From backend
& .venv/Scripts/python.exe -m unittest discover -s tests -v

# From frontend
npm run build
```

The public project is [mohitnippanikar-cpu/Bidtrust_AI](https://github.com/mohitnippanikar-cpu/Bidtrust_AI).
