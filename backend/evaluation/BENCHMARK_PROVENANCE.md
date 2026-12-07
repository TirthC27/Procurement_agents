# Benchmark provenance

This note explains why two published reports disagree with the frozen artifacts. The reports and artifacts are unchanged. Facts come from `evaluation/provenance_facts.py` (timestamps, SHA-256 with LF line endings) and `evaluation/reconcile_metrics.py` (recomputed metrics, written to `METRICS_RECONCILIATION.md`). Local times are IST (UTC+5:30).

## Timeline (5 Dec 2026)

| Time | Event | Evidence |
|---|---|---|
| 17:22:55 | Catalogue labels frozen (`queries.json`) | SHA-256 `cf223f7b…c8c9cd`, equal to `LABEL_SHA` in `run_retrieval.py` and to `label_sha256` in `held-out.json` |
| 17:37:41 | `REPORT.md` written | holdout counts and latencies |
| 18:35:50 | Tender labels frozen (`tender_questions.tsv`) | SHA-256 `078f6ab5…4ade91`, equal to the value printed in `TENDER_REPORT.md` and `labels_sha256` in `tender-held.json` |
| 18:37:57 | Catalogue holdout re-run (`held-out.json` `created_at` 13:07:57 UTC); file last written 19:05:41 | one hour after `REPORT.md` |
| 19:08:12 | `TENDER_REPORT.md` written | optimized profile 8/10 scored, 34 HTTP 429 |
| 19:33:28 | `tender-held.json` last written by a resumed run | 9 optimized batches carry retry or provider-failure history |
| 19:33:29 | `TENDER_OPTIMIZATION.md` updated | states the resumed result: 12/14 scored, 11/14 dense and 12/14 reranking on the same questions |

## Findings

**Catalogue matching (`REPORT.md` vs `held-out.json`).** The label set is identical, so the dataset did not change. The artifact was regenerated about an hour after the report. All counts reproduce (15/40, 40/40, 28/40, 39/40; wrong accepts 0/0/3/1; Recall@4 100% on 25; MRR 0.933 / 0.973). Latencies come from the later run and differ from the report (optimized median/p95 518 / 6,881 ms vs 478 / 5,386 ms; original 712 / 2,454 vs 602 / 2,118; Groq batch 2,074 vs 1,976 ms; exact 2.14 / 2.27 vs 1.75 / 1.92). The earlier run's rows were overwritten, so the published latencies cannot be reproduced. Latency is a measurement of provider timing on that run, not a property of the method.

**Tender question answering (`TENDER_REPORT.md` vs `tender-held.json`).** Same labels and model (`qwen/qwen3.8-27b`). Dense (32/44) and reranking (31/44) reproduce exactly. The optimized row in `TENDER_REPORT.md` describes the run before the quota-paced resume. The artifact now records:

| Optimized profile | Historical report | Reproduced from artifact |
|---|---|---|
| Correct / successfully scored | 8/10 | 12/14 (85.7%) |
| Correct / total attempted | — | 12/44 (27.3%) |
| Provider failures | 34 HTTP 429 | 30 (4 HTTP 429, 26 deferred after the reported quota exhaustion) |
| Groq input / output tokens | 8,497 / 1,233 | 11,624 / 1,550 |
| p95 batch time | 118.69 s | 70.80 s |
| Estimated cost | $0.014718 | $0.020787 |

**Comparable matched subset.** On the 14 questions all three scored profiles answered: dense 11/14, reranking 12/14, optimized 12/14. The optimized profile shows **no accuracy gain over reranking**; the evidence shows equal performance. Its 85.7% scored accuracy is not comparable with the 70.5% and 72.7% of the other profiles, which were scored on all 44 questions.

**`TENDER_OPTIMIZATION.md` fresh validation** (14 separate questions, `tender-retrieval-fresh.json`): the automatic score is 10/14 for both arms. Only the manual review differs (12/14 vs 13/14).

## Where results are shown

- README states reported and reproduced figures separately and links here.
- ConsultOS "Reference tender benchmark" shows correct of scored, correct of attempted, provider failures and the matched subset, computed by the backend from `tender-held.json`.
- AI Lab "Run live benchmark" shows the newest live run from MongoDB with its tested/total counts; it does not display the frozen report figures.
