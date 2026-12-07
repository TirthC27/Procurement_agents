# Spreadsheet quotation benchmark

Reported separately from the historical benchmarks, which are unchanged. Source: `spreadsheet-benchmark.json`, produced by `run_spreadsheets.py` (live Superlinked SIE and Groq; synthetic fixtures in `test_data/quotations/excel/`). Every fixture is evaluated with the production engine (`routes.demo.evaluate_run`) against a tender for 100 m of CBL-4-FRLS with a confirmed ₹15,000 GST-inclusive ceiling. The multi-item fixture uses its own three-line tender with no ceiling.

## Passes

| Pass | Inference cache | What it measures |
|---|---|---|
| `fresh_no_cache` | disabled | Every model stage is a fresh provider call. The only exception is the catalogue embedding matrix, which the process computes once and keeps in memory. |
| `cached` | shared cache | Cache hits for extraction, matching and explanations. The SIE guard check on outgoing messages always runs fresh. |
| `cached_repeat` | shared cache | A repeat of `cached`, which gives the same results. |

## Accuracy (14 inputs: 12 spreadsheets, 2 WhatsApp texts)

Fields are compared with the labels in `test_data/expected_results/excel_quotations.expected.json`. The expected totals in those labels are computed by `financial.py` in the generator, not typed by hand.

| Measure | `fresh_no_cache` | `cached` |
|---|---|---|
| Extraction fields (supplier, reference, delivery, payment, validity, GST basis) | 62 / 62 | 62 / 62 |
| Financial fields (quantity, unit price, GST % per line; net, GST, gross) | 72 / 72 | 72 / 72 |
| Catalogue matching (SKU per line, including "abstain" for non-FRLS) | 14 / 14 | 14 / 14 |
| Procurement decision (status and expected flags) | 14 / 14 | 14 / 14 |

Decisions: Deccan, Konkan, Konkan revised, messy multilingual, legacy XLS, CSV and Deccan WhatsApp are eligible. Narmada (XLSX and WhatsApp) is held on delivery history (58%) and on 25-day delivery. Its "ordinary PVC, non-FRLS" line has no safe catalogue match, so no SKU is guessed. The incorrect-total workbook is held: the stated ₹12,000 does not match the computed ₹13,216. The ambiguous 4 or 6 sq mm product gets a clarification. The over-budget workbook (₹18,000) is held, ₹3,000 above the ceiling. The missing-terms workbook gets a clarification for the delivery and payment days. The multi-item workbook (two GST rates, a 5% pre-GST discount and freight at 18%) computes ₹23,686.40 exactly.

The previous run scored 62/63 on extraction because the Deccan WhatsApp label expected a bid validity that the message does not state. The label was corrected; no code change was involved.

## Latency (`fresh_no_cache`, measured)

| Stage | Provider · model | Calls | Median | Range |
|---|---|---|---|---|
| Spreadsheet parsing and layout (native, no models; median of 5) | local | 12 files | 8.7 ms | 4.7–34.8 ms |
| Structured extraction | SIE · Qwen3.8-27B-FP8 | 14 | 8,102 ms | 6,344–20,297 ms |
| Unknown-header classification ("Ikai") | SIE · Qwen3.8-27B-FP8 | 1 | 3,218 ms | — |
| Query embedding | SIE · BGE-M3 | 16 | 297 ms | 281–782 ms |
| Reranking | SIE · Qwen3-Reranker-0.6B | 16 | 344 ms | 328–422 ms |
| Guard on the supplier message | SIE · Qwen3Guard-Gen-4B | 14 | 391 ms | 375–500 ms |
| Explanation | Groq · qwen3.8-27b | 14 | 445 ms | 235–562 ms |
| End-to-end evaluation | — | 14 | 9,967 ms | 8,246–23,471 ms |

The 23.5 s maximum is the three-line workbook: three matching rounds plus a longer extraction. With the shared cache, the median end-to-end time is 1,904 ms; the remaining time is the fresh guard call and deterministic work.

## Provider usage and estimated cost

Estimates use the published list rates in `demo_models.LIST_RATES` and the token counts each provider returned. They are not invoices.

| Pass | Fresh calls | Cached calls | SIE time | Estimated cost |
|---|---|---|---|---|
| `fresh_no_cache` | 76 | 13 | 148.4 s | US$0.0271 (≈ US$0.0019 per quotation) |
| `cached` | 14 | 75 | 21.1 s | US$0.0003 |

## Cross-format comparison (same Deccan quotation)

| Input | Status | Net | GST | Gross | Delivery | Payment | SKU | Evidence |
|---|---|---|---|---|---|---|---|---|
| XLSX (`01`) | eligible | ₹11,200.00 | ₹2,016.00 | ₹13,216.00 | 10 d | 30 d | CBL-4-FRLS | cells |
| Legacy XLS (`11`) | eligible | ₹11,200.00 | ₹2,016.00 | ₹13,216.00 | 10 d | 30 d | CBL-4-FRLS | cells |
| CSV (`12`) | eligible | ₹11,200.00 | ₹2,016.00 | ₹13,216.00 | 10 d | 30 d | CBL-4-FRLS | cells |
| WhatsApp text (`13`) | eligible | ₹11,200.00 | ₹2,016.00 | ₹13,216.00 | 10 d | 30 d | CBL-4-FRLS | text |
| Registered-name PDF | eligible | ₹11,200.00 | ₹2,016.00 | ₹13,216.00 | 10 d | 30 d | CBL-4-FRLS | pages |

`equivalent: true`: status, supplier, net, GST, gross, delivery, payment and SKU are identical across all five inputs.

## Limitations of this benchmark

- The fixtures are synthetic. They were generated with openpyxl and xlwt, not saved by Excel itself. Fixture 01 has cached results injected the way Excel writes them; the others carry formulas without cached results, so BidTrust recalculates them.
- One run per pass, so the latency figures are single-run measurements and not distributions.
- Header classification by SIE was exercised on one real case ("Ikai", meaning unit). Unknown headers in other languages have not been measured.
