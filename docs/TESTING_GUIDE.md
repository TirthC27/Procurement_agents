# Testing guide

## Automated tests (no paid inference)

The backend suite uses `unittest` with mocked providers, so it makes no SIE, Groq or Deepgram calls. It needs the
test dataset in `test_data/` but no running MongoDB (all 361 tests passed with the database unreachable).

```powershell
cd backend
& .venv/Scripts/python.exe -m unittest discover -s tests          # all 14 modules, about 1 minute
& .venv/Scripts/python.exe -m unittest tests.test_spreadsheet     # one module
```

| Module | Covers |
|---|---|
| `test_mathematics` | Money, GST, units, budget, savings, scoring |
| `test_procurement_agents`, `test_agent` | Four agents, reuse, supervisor stage gates |
| `test_spreadsheet`, `test_bugfixes` | Spreadsheet parsing and every format against `test_data/` fixtures |
| `test_demo`, `test_integration`, `test_tender_evidence` | Demo routes, API, tender evidence |
| `test_budget_negotiation`, `test_voice_negotiation`, `test_voice_intelligence`, `test_voice` | Counteroffers, pre-speech gate, voice parsing |
| `test_deepgram_voice`, `test_elevenlabs_voice_agent` | Deepgram (default) and ElevenLabs (opt-in) provider code |

Fixtures used by tests: `test_data/quotations/excel/`, `test_data/quotations/whatsapp/`,
`test_data/quotations/pdf/02_Deccan_Quotation.pdf`, `test_data/expected_results/`, `backend/tests/fixtures/`,
and `backend/demo_assets/`.

Frontend:

```powershell
cd frontend
npm run typecheck
npm run build
```

`npm run lint` currently crashes while loading `@typescript-eslint/no-unused-expressions` (a plugin and version
incompatibility), so lint is not part of the checks.

## Manual walk-through

Use synthetic data only. Steps marked **[mic]** need a microphone and a consenting speaker.

1. Start MongoDB, the backend and the frontend (root README). Sign in as `admin@demo.com` / `demo123`.
2. **Create the tender.** Tender Manager › Create Tender. Upload `test_data/tenders/01_Master_Tender_60_pages.pdf`.
   Estimated value 15000, **budget ceiling 15000 including GST**, Agent Mode, line item `CBL-4-FRLS` × 100,
   description: `Supply 100 metres of 4 sq mm FRLS copper wire (CBL-4-FRLS). Delivery within 14 calendar days. Payment
   30 calendar days after accepted delivery and invoice.` Wait until View Tender shows the PDF indexed.
3. **Add three submissions.** Deccan (PDF, `quotations/pdf/02_Deccan_Quotation.pdf`), Narmada (paste
   `quotations/whatsapp/14_Narmada_WhatsApp.txt`), Konkan (Excel, `quotations/excel/03_Konkan_Quotation.xlsx`).
   Expected: Deccan eligible ₹13,216, Narmada held, Konkan eligible ₹14,750.
4. **Inspect the agents.** Open a supplier › Specialized agents. Four cards show decision, start and end time, and
   fresh or reused. RFI, Technical and Financial start after Supplier Validation. Evidence links open PDF pages or
   spreadsheet cells (for example `Rates!B4`).
5. **Ambiguity check.** Add a WhatsApp submission "100 metre 4 or 6 sq mm FRLS copper wire, rate Rs 112/m plus 18%
   GST". The Technical Agent asks for clarification.
6. **[mic] Negotiate.** Award Decision › Negotiate. Supplier Konkan, English, tick recording consent, start. Use
   headphones. Say "One hundred and twenty five rupees per metre, GST extra." The buyer offers ₹108 excluding GST.
   Confirm delivery (12 days) and payment, then "Yes, that's our final offer." Each buyer line should show
   "financial ✓ · policy ✓ · SIE Guard safe". After the call, a post-call check runs and a revision is created.
7. **Revision.** Konkan shows ₹12,744, the original is superseded, and the agent cards show Financial as a fresh
   run and the other three as reused. Or upload `quotations/excel/04_Konkan_Revised_Quotation.xlsx`.
8. **Approve.** Confirm no purchase order exists yet. Award Decision › Open Demo Approval › tick the confirmation
   › approve Deccan. A simulated order of ₹13,216 appears in Dashboard, Vendors and ERP. Approving Konkan afterwards
   is rejected.
9. **Rejection paths.** Upload the files in `test_data/negative_cases/` and confirm each is rejected with a reason.

Hackathon Demo has five self-contained cases (PDF, Hinglish text, three-quote comparison, ambiguous pipe diameter,
compliance hold). Select a case and run it. Its fixtures are built in.

## Live benchmarks (cost credits)

See `BENCHMARKS.md`. Do not run them repeatedly. They call hosted models, create runs in MongoDB and are limited by
`INFERENCE_HOURLY_LIMIT`.

## What this guide does not include

The earlier Playwright browser scripts (one-off scripts that depended on a separate `node_modules` and on the
old dataset layout) are not in the repository. Their results are summarized in `BENCHMARKS.md`. Manual
timing for the manual-versus-AI comparison is in `MANUAL_VS_AI_WORKSHEET.md` and has not been measured.
