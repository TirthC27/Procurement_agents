# Manual versus BidTrust benchmark worksheet

This worksheet measures how long a person takes to do the same supplier evaluation work that BidTrust automates. It
must be completed by a human participant with a stopwatch. **No manual durations have been measured yet.** Do not
fill this sheet with estimates, and do not use another AI model as the "manual" participant.

## Rules

1. The participant has procurement or finance experience and has not seen the expected answers in
   `test_data/expected_results/excel_quotations.expected.json` or the BidTrust results for these files.
2. Allowed tools: a PDF reader, Excel or LibreOffice, a calculator, and the files listed below. No AI assistants.
3. Start the timer when the participant opens the first file. Stop it when the written decision is complete.
   Pauses longer than one minute are noted and subtracted.
4. Record the answers on paper or in a blank spreadsheet. Score them afterwards against the answer key.
5. BidTrust's processing time comes from the stored evaluation (`evaluation.agents.execution` and the run trace).
   Human review time of the BidTrust result is timed separately with the same stopwatch rules.

## Inputs

| Scenario | Files |
|---|---|
| A · Standard quotation | `test_data/quotations/excel/03_Konkan_Quotation.xlsx`; tender: 100 m `CBL-4-FRLS` (4 sq mm FRLS copper wire), ₹15,000 ceiling incl. GST, delivery ≤ 14 days, payment ≥ 30 days after accepted delivery and invoice; supplier register row for Konkan (on-time 86%, GST verified) |
| B · Mixed-format comparison | Scenario A files plus `test_data/quotations/pdf/02_Deccan_Quotation.pdf` and `test_data/quotations/whatsapp/14_Narmada_WhatsApp.txt`; register rows for Deccan (97%) and Narmada (58%); minimum on-time 75%; ranking weights price 65, on-time 20, delivery 10, payment 5 (see `SCORING_FORMULA_REFERENCE.md`) |
| C · Complex tender with revision | Scenario B files plus `test_data/tenders/01_Master_Tender_60_pages.pdf` (find the applicable clauses) and the negotiated revision: Konkan ₹108 per metre excluding GST, other terms unchanged |

## Tasks and answer fields

### Scenario A

| Task | Participant answer | Correct? |
|---|---|---|
| Supplier identity |  |  |
| Product and catalogue SKU |  |  |
| Technical compatibility (yes/no, reason) |  |  |
| Net, GST and gross amounts |  |  |
| Delivery and payment compliance |  |  |
| Eligibility decision |  |  |

### Scenario B

| Task | Participant answer | Correct? |
|---|---|---|
| Qualification of each supplier (Deccan, Narmada, Konkan) |  |  |
| Technical comparison (FRLS vs non-FRLS, sizes) |  |  |
| Normalized gross values |  |  |
| Policy holds applied |  |  |
| Ranking of eligible suppliers with scores |  |  |
| Recommendation |  |  |

### Scenario C

| Task | Participant answer | Correct? |
|---|---|---|
| Applicable tender clauses found (page numbers) |  |  |
| Eligibility and technical conditions |  |  |
| Revised Konkan amounts (net, GST, gross, savings) |  |  |
| Recalculated ranking and scores |  |  |
| Final recommendation with evidence |  |  |

## Timing record

| Scenario | Participant | Manual time (min) | Pauses subtracted (min) | BidTrust processing (s) | Human review of BidTrust result (min) | Missing fields | Calculation errors | Evidence errors |
|---|---|---|---|---|---|---|---|---|
| A |  |  |  |  |  |  |  |  |
| B |  |  |  |  |  |  |  |  |
| C |  |  |  |  |  |  |  |  |

## Where to read the BidTrust times

- Per submission: Tender Manager › supplier › **Specialized agents** (agent wall time) and the run trace (`/demo-api/runs/<run_id>`).
- Measured software times for these exact inputs: `backend/evaluation/final-sprint/multi-agent-benchmark.json`.

## Reporting

Report the measured minutes with the participant count. One participant is an anecdote, not a benchmark; use at
least three for a median. Keep calendar-time claims (for example "30 days to 7 days") separate: they depend on
supplier response times and approval schedules that this worksheet does not measure.
