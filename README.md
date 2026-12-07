Workflow: Autonomous multi-agent supplier evaluation and procurement preparation. Four specialized agents (Supplier Validation, RFI, Technical, Financial) work under one supervisor.  
Input: Supplier quotations as PDF, Excel (.xlsx/.xls), CSV, WhatsApp-style text, images and scans, and supplier voice (voice notes and live negotiation) in English, Hindi and Hinglish.  
Action: Validate suppliers, check tender requirements, negotiate prices by voice with every reply checked before it is spoken, rank eligible quotations and prepare the purchasing decision for human approval.  
Proof: Measured benchmark results and a reproducible demonstration dataset: [docs/BENCHMARKS.md](docs/BENCHMARKS.md) and [test_data/README.md](test_data/README.md). All data is synthetic and the results are not production customer outcomes.

Superlinked has permission to republish this project as an example.

# BidTrust AI

BidTrust AI helps an Indian procurement team compare supplier quotations against a tender, negotiate a better price,
and prepare an award for a human to approve. It was built for the Superlinked Infer-a-Thon (Track 1).

## Problem

A buyer receives quotations in different formats: a PDF, a spreadsheet, a photographed price list, a WhatsApp message,
a voice note. Each must be checked against the tender document, the supplier register, the catalogue and the budget.
Prices arrive with and without GST, in different units, with totals that do not always add up. Doing this by hand is slow
and error-prone, and a single wrong product match or total can lead to a wrong award.

## Solution

BidTrust reads each quotation once, then four agents evaluate it. Language models read and interpret documents and
speech. A separate Python financial engine does all arithmetic. A human approves the award. The system holds a
quotation or asks for clarification when it is unsure, instead of guessing.

## Key capabilities

- **Any format.** PDF (up to 60 pages), Excel and CSV (read cell by cell, formulas re-checked), images and scans, text,
  and audio, in English, Hindi and Hinglish.
- **Four-agent evaluation.** Supplier Validation, RFI, Technical and Financial agents with measured timings, evidence
  and reuse of unchanged results.
- **Tender evidence.** Tender PDFs of 1 to 250 pages are indexed. Answers cite the original page.
- **Validated voice negotiation.** Live buyer-to-supplier negotiation where each reply passes financial, policy and
  safety checks before it is spoken. Deepgram provides live speech.
- **Quotation revision.** A confirmed lower offer creates a new version. Only the Financial Agent re-runs.
- **Human approval.** Approval creates a simulated purchase order. A second award is rejected.

## Architecture

```mermaid
flowchart LR
  UI[React app] --> API[Flask API]
  API --> DB[(MongoDB)]
  API --> IN[PDF, Excel, CSV, text, image, audio]
  IN --> OCR[SIE LightOnOCR for scans]
  IN --> EX[SIE structured extraction]
  OCR --> EX
  EX --> CTX[Shared context, one extraction per quotation]
  CTX --> SV[Supplier Validation]
  SV --> RFI[RFI Agent]
  SV --> TECH[Technical Agent]
  SV --> FINA[Financial Agent A]
  TECH --> FINB[Financial Agent B]
  FINA --> FINB
  RFI --> SUP[Supervisor]
  FINB --> SUP
  SUP --> RANK[Ranking and flags]
  RANK --> HUMAN[Human approval]
  HUMAN --> PO[Simulated purchase order]
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### Four-agent procurement

| Agent | Checks | Uses |
|---|---|---|
| Supplier Validation | Register identity, GSTIN, mock GST and registration flags | Deterministic rules |
| RFI | On-time history, mandatory documents, tender clauses | SIE BGE-M3 and Qwen3 reranker, Groq |
| Technical | Catalogue match, alternative sizes, SKU, units, quantity, delivery | SIE BGE-M3 and Qwen3 reranker |
| Financial | Prices, GST, totals, charges, printed-total check, budget ceiling | `financial.py` only |

Supplier Validation runs first. RFI, Technical and Financial then run concurrently. A supervisor (`agent.py`) is the
only writer of stages, pricing and ranking.

## Superlinked integration

[Superlinked SIE Serverless](https://superlinked.com/serverless/quickstart) is the primary intelligence layer.

| SIE capability | Model | Used for |
|---|---|---|
| OCR | LightOnOCR-3-4B | Scanned quotations and image-heavy tender pages |
| Structured extraction | Qwen3.8-27B-FP8 | Typed quote fields from every format |
| Embeddings | BGE-M3 | Catalogue matching and tender-clause retrieval |
| Reranking | Qwen3-Reranker-0.6B | Ordering candidates, abstaining on ambiguity |
| Conversational reasoning | DeepSeek-V4.1-Flash | Interpreting supplier turns in the negotiation |
| Safety guard | Qwen3Guard-Gen-4B | Checks each reply before it is spoken |
| Speech to text | Whisper large-v3-turbo | Voice notes and post-call verification |

SIE does not calculate prices or decide awards. See [docs/SUPERLINKED_INTEGRATION.md](docs/SUPERLINKED_INTEGRATION.md).

## Deepgram live voice negotiation

Deepgram is the default live speech provider when `DEEPGRAM_API_KEY` is set: Flux and Nova-3 transcribe the supplier
and Aura-2 speaks approved replies. A deterministic negotiation state chooses each reply from fixed templates filled
with figures from `financial.py`. The reply must pass the financial check, authority rules and SIE Qwen3Guard before it is
spoken. After the call, an independent SIE Whisper pass checks the whole recording, and only a confirmed,
agreeing offer creates a revision. SIE Whisper replaces Deepgram if Deepgram is unavailable. ElevenLabs and Vapi
are optional and off by default.

## Human approval and financial safeguards

- All amounts are computed in integer paise by `financial.py`. A supplier-stated total that differs from the
  computed total holds the quotation.
- A confirmed budget ceiling holds any quotation above it.
- Ambiguous products, missing terms and low-confidence matches produce a clarification request, not a guess.
- Approval needs a named human reviewer and creates a **simulated** purchase order. A second award is rejected.
- Nothing is sent to a real supplier. GST checks, WhatsApp delivery and purchase orders are simulated.
- Inference endpoints are rate-limited and can be paused by an administrator.

## Technology

| Layer | Stack |
|---|---|
| Frontend | React 18, TypeScript, Vite, Tailwind CSS |
| Backend | Python 3.11, Flask, flask-sock (WebSocket), pydantic |
| Data | MongoDB (pymongo) |
| Documents | pypdfium2, pdfplumber, openpyxl, xlrd |
| AI | Superlinked SIE Serverless, Groq, Deepgram (optional: Vapi, ElevenLabs) |

## Run locally

Prerequisites: Python 3.11+, Node 20.19+ or 22.12+, and a MongoDB instance (a local install, or
`docker run -p 27017:27017 mongo`).

```powershell
# from the repository root
py -3.11 -m venv backend/.venv
& backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
Copy-Item backend/.env.example backend/.env
Copy-Item frontend/.env.example frontend/.env.local
cd frontend; npm ci; cd ..
```

On macOS or Linux, use `python3.11 -m venv backend/.venv`, `backend/.venv/bin/pip` and `cp`.

### Configuration

Edit `backend/.env` (never commit it). The variables below are the main ones. `backend/.env.example` lists all of them.

| Variable | Needed for |
|---|---|
| `MONGODB_URI` | Database (the example points at a local instance) |
| `SIE_API_KEY` | Superlinked inference. Use a US-region key from the [Superlinked console](https://console.superlinked.com) |
| `GROQ_API_KEY` | Tender reasoning and explanations |
| `DEEPGRAM_API_KEY` | Live voice negotiation (optional) |
| `APP_ORIGINS` | Allowed browser origins (default: local Vite ports) |

The frontend needs only `VITE_SERVER_URL` in `frontend/.env.local` (default `http://127.0.0.1:8000`).

### Database initialization

None is required. At startup the backend creates its indexes and seeds one synthetic demo tender (`TND-2026-001`)
once per database (`backend/bootstrap.py`). The synthetic suppliers, catalogue and history are defined in code
(`backend/demo_data.py`). Uploaded documents are stored in MongoDB.

### Start

```powershell
# terminal 1
cd backend
& .venv/Scripts/python.exe -m flask --app server run --host 127.0.0.1 --port 8000

# terminal 2
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

Open http://127.0.0.1:5173/hackathon-demo and sign in with `admin@demo.com` / `demo123`. The backend checks the
sign-in and issues a token; in development the password defaults to `demo123`, in production it is `DEMO_LOGIN_PASSWORD`. Voice features need a microphone and HTTPS or `localhost`.

## Test

```powershell
cd backend; & .venv/Scripts/python.exe -m unittest discover -s tests   # 366 tests, mocked providers, about 1 minute
cd frontend; npm run typecheck; npm run build
```

See [docs/TESTING_GUIDE.md](docs/TESTING_GUIDE.md).

## Verified demonstration dataset

[`test_data/`](test_data/README.md) holds one 60-page master tender, three corrected supplier quotation PDFs,
Konkan Excel quotations (original and revised), WhatsApp messages, a scanned price sheet, synthetic audio, expected
results, and labelled invalid files for rejection tests.

| Supplier | Offer | Expected |
|---|---|---|
| Deccan Copper Works (SUP-01) | 100 m at ₹112/m excl. GST | Eligible, ₹13,216 |
| Narmada Budget Materials (SUP-04) | 100 m non-FRLS wire at ₹85/m, 25 days | Held, no safe catalogue match |
| Konkan Industrial Supply (SUP-03) | ₹125/m, revised to ₹108/m | Eligible, ₹14,750 then ₹12,744 |

Walk-through: [test_data/README.md](test_data/README.md#one-pass-demonstration).

## Benchmark results

Synthetic data, one machine, small samples. Full methods, sample sizes and limits are in
[docs/BENCHMARKS.md](docs/BENCHMARKS.md).

| Measure | Result |
|---|---|
| Catalogue matching, 40 frozen queries | Original SIE 28/40, optimized SIE 39/40, Groq-only 40/40 |
| Spreadsheet quotations, 14 inputs | Extraction 62/62, financial fields 72/72, decisions 14/14 |
| Parallel versus serial agents, 12 runs per arm | Agent phase 14.6 s to 10.7 s median (1.36×) |
| Price-only revision | 3.9 s to 5 ms, no model calls |
| Voice gate, 9 live sessions and 13 replay scenarios | 60/60 and 82/82 replies passed before speech |
| Tender questions, 44 held-out | Reranking 31/44, dense 32/44. The optimized profile scored 12/14 of the questions it finished and 30 failed on a provider quota |

Manual-versus-AI timing is **not measured**. The "30 days to about 7 days" figure is a projection.

## Deployment

Frontend on Vercel (`frontend/vercel.json`, root directory `frontend`), backend on Render as a Docker web service
(`render.yaml`, gunicorn), database on MongoDB Atlas. Step-by-step instructions, environment variables and the
connectivity check (`scripts/check_deployment.py`) are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Known limitations

- All data is synthetic. No result has been checked against real supplier documents.
- Live voice was tested with synthetic speech through a fake microphone, not a human speaker.
- Hinglish transcription is weak on synthetic audio (3/17 clips fully correct with Whisper).
- Manual-versus-AI time savings are unmeasured.
- The demo sign-in is one shared server-side account. Run public demos only with data you accept sending to model
  providers.
- The backend runs as one gunicorn process (in-memory negotiation sessions); it does not scale horizontally.
- `npm run lint` fails because of a plugin version incompatibility.

## Documentation

[Architecture](docs/ARCHITECTURE.md) · [Superlinked integration](docs/SUPERLINKED_INTEGRATION.md) ·
[Benchmarks](docs/BENCHMARKS.md) · [Testing](docs/TESTING_GUIDE.md) · [Deployment](docs/DEPLOYMENT.md) ·
[Financial calculation spec](docs/FINANCIAL_CALCULATION_SPEC.md) · [Scoring formula](docs/SCORING_FORMULA_REFERENCE.md)

## Licence

MIT. See [LICENSE](LICENSE).
