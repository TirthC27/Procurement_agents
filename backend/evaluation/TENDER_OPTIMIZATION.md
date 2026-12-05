# Tender retrieval optimization

## What failed

The original benchmark sent six core chunks through a 420-character passage window. Page recall counted a page whenever one of its chunks ranked, even if the text window omitted the answer, its unit, or the governing condition. Source-page scoring was stricter. Every returned citation had to be on a labeled page. Exact excerpts from equivalent repeated clauses could fail this metric. The answer scorer also treated the string "null" and explanatory absence statements as asserted answers.

- Dense retrieval had five answerable misses without a labeled page in the retrieved context and three misses with one present. With the reranker, these counts changed to four and five. One ranking-based miss went away while two additional questions failed after a labeled page had been retrieved. Both arms had 15 correct responses that failed strict source-page scoring.
- One question asked if 90 calendar days met the completion requirement. Both arms selected the 90-day bid-validity condition and replied yes. ESIC's project completion period is two months, from page 1. The retrieved clauses and reasoning need to agree on the scope before comparing the numbers.
- The ESIC EMD repeats on pages outside the accepted labels. Conversely, the IIT Delhi performance guarantee and advance guarantee are different clauses. That question needs both values and cannot be settled by a single occurrence of “bank guarantee.” Some cross-page misses reflect missing evidence rather than alternate citations.
- On the four unanswerable held-out questions, the dense arm returned four prose or string abstentions and the reranked arm returned three. Frozen benchmark grading retains these as written. The application now requires literal null for unknowns, rejects recognizable pseudo-answers, and checks the numbers against verified excerpts and the question. A correctly transcribed number still needs the right obligation or unit.
- Native PDF text existed on all 110 source pages. PDFPlumber can recover some table cells, but the lexical ablation found no Recall@6 benefit from appending structured rows. It did not test scan-only tables. Both official PDFs are text-bearing. A rasterized ESIC page validated LightOnOCR in the earlier run.
- At the existing chunk size, 421 chunks represent 110 pages. Repeated chunks can occupy several context slots. Some heading matches treat prose as a heading, including “schedule given in the CRITICAL DATE SHEET.” Cross-references in high-ranked passages can also be repeated indexes. A wider text chunk helps lexical Recall@6 on the six answerable development questions, but that result alone cannot justify re-embedding the index.

## Development comparisons

| Retrieval profile | Page recall | MRR |
|---|---:|---:|
| Lexical, 650 characters and 90 overlap | 0.333 | 0.333 |
| Lexical, existing 1,250 and 190 overlap | 0.333 | 0.333 |
| Lexical, 1,850 and 280 overlap | 0.667 | 0.394 |
| Existing lexical representation with extracted table rows | 0.333 | 0.333 |
| Dense BGE-M3, six passages | 0.833 | 0.333 |
| Existing hybrid, six passages from twelve reranked candidates | 1.000 | 0.733 |
| Candidate, five passages from twelve candidates | 1.000 | 0.489 |
| Candidate, six passages from twelve candidates | 1.000 | 0.489 |
| Candidate, eight passages from eighteen candidates | 1.000 | 0.478 |

The candidate combines abbreviation expansion, page diversity, explicit reference matching, and a reranking instruction that distinguishes similarly worded obligations. The five-passage candidate kept the development recall of the larger variants and reduced its core context allowance. The incumbent remained ahead on development MRR. The fresh validation measures whether source-aware prompting and answer validation make that trade worthwhile. [Development traces](tender-retrieval-development.json) · [Table audit](tender-retrieval-tables.json).

## Fresh validation

Both arms answered the same 14 independent questions using Groq `openai/gpt-oss-20b`. One question in each request used the same bounded evidence-window function. The candidate combines five core passages, up to two related passages, the revised evidence prompt, and validated abstention. The existing arm uses six core passages and the original evidence prompt.

| Metric | Existing hybrid | Five-passage candidate |
|---|---:|---:|
| Automatic answer score | 10/14 | 10/14 |
| Manually verified grounded answers or correct abstentions | 12/14 | 13/14 |
| Strict source-page score | 9/12 | 10/12 |
| Correct abstentions | 2/2 | 2/2 |
| Automatic unsupported or mismatched assertions | 3 | 3 |
| Retrieval recall / MRR, 12 answerable questions | 1.00 / 1.00 | 1.00 / 1.00 |
| Passage characters sent | 36,561 | 30,763 |
| Reduction vs. sending the raw text of the selected PDFs | 97.76% | 98.12% |
| Groq input / output tokens | 13,199 / 1,377 | 13,108 / 1,284 |
| Estimated SIE plus Groq cost | $0.002359 | $0.002405 |
| Median / p95 request latency | 2.266 / 2.375 s | 2.149 / 2.359 s |
| Provider failures | 0 | 0 |

The automatic labels are unchanged. Manual review accepted “3 C” and “Rs.10” in both arms because the question already supplied the form and stamp-paper subjects. It also accepted “Contractor, at his own cost” in the candidate. The existing chiller answer was factually correct but had no verified citation. The candidate cited page 38. Both arms abstained on the 7% annual uplift even though page 12 was retrieved. The 420-character window can recover the correct page while selecting a different clause on it. The stricter citation score also penalizes citing both pages 12 and 14 for the solvency requirement, even though both repeat the amount. [Frozen fresh labels](tender_validation.tsv) · [Fresh traces](tender-retrieval-fresh.json).

Tender questions and clause search use the five-passage profile. It reduced passage characters by 15.9%. The longer grounding prompt absorbed most of that gain in total Groq input tokens. Measured cost was slightly higher. Existing compliance, negotiation, and tender award checks retain their previous retrieval and policy paths.

The live ESIC completion query exposed a window-specific false abstention. “Cover notice” selected the heading window ahead of the adjacent completion clause. The application now treats an explicit cover selector as location metadata when choosing a page 1 excerpt. A live API check returned “2 Months” with the clause on PDF page 1. A question about an actual purchase order returned unknown. This focused fix was verified outside the scored fresh benchmark.

## Original held-out resumption

The benchmark preserved all previously completed questions. Full-document Groq remains unscored on the 50–60 page calls because all 44 were rejected with HTTP 413. Dense and reranked results remain 32/44 and 31/44. The paced resume recovered four questions, bringing the original hybrid to **12/14 scored**, up from 8/10. On those same 14 questions dense retrieval scored 11/14 and reranking scored 12/14. Thirty hybrid questions remain blocked by Groq's daily Qwen quota. The checkpoint distinguishes HTTP 429 responses from requests deferred after the provider reported the exhausted quota. Page recall remained 80.0%. [Held-out checkpoint](tender-held.json).

## SIE model comparison

Both text multi-vector endpoints returned usable token matrices for the 110 source pages. The evaluation encoded native page text, ranked with client-side MaxSim, and scored six answerable development questions. These are page-level indexes, while the existing hybrid uses chunks. Indexing wall time includes network transfer and JSON decoding.

| Model or pipeline | Recall@6 / MRR | Index wall time | Estimated index cost | Query median / p95 |
|---|---:|---:|---:|---:|
| Existing BGE-M3 dense only | 0.833 / 0.333 | Previously indexed | Previously metered | 344 / 1,062 ms |
| Existing BGE-M3 hybrid and Qwen3 | 1.000 / 0.733 | Reuses the dense index | Reuses the dense index | 743 / 813 ms |
| BGE-M3 multi-vector | 1.000 / 0.500 | 475.9 s | $0.002769 | 672 / 1,359 ms |
| GTE ModernColBERT | 0.667 / 0.431 | 39.5 s | $0.001030 | 344 / 375 ms |

BGE-M3 multi-vector tied hybrid recall and ranked relevant pages lower. GTE was faster but missed more relevant pages. Both remain experimental. The SIE catalog lists Tomoro ColQwen3 for visual retrieval and ColPali for self-hosting. The Serverless endpoint returned HTTP 404 for both on a rendered ESIC table page, so no visual comparison score is available for this account. [Live multi-vector traces](tender-retrieval-multivector.json) · [SIE model catalogue](https://superlinked.com/models?task=encode) · [SIE MaxSim reference](https://superlinked.com/docs/reference/sdk).

## Reproduce

From `backend` with SIE and Groq configured, and the public corpus indexed as in the [README](../../README.md#tender-document-evidence):

```powershell
& .venv/Scripts/python.exe -m evaluation.optimize_tender dev --output evaluation/tender-retrieval-development.json
& .venv/Scripts/python.exe -m evaluation.optimize_tender tables --output evaluation/tender-retrieval-tables.json
& .venv/Scripts/python.exe -m pip install numpy
& .venv/Scripts/python.exe -m evaluation.optimize_tender multivector --output evaluation/tender-retrieval-multivector.json
& .venv/Scripts/python.exe -m evaluation.run_tender --split held --k 6 --pool 12 --resume --output evaluation/tender-held.json
$env:GROQ_MODEL='openai/gpt-oss-20b'
& .venv/Scripts/python.exe -m evaluation.optimize_tender fresh --k 5 --pool 12 --output evaluation/tender-retrieval-fresh.json
```

The 44 held-out questions retain their original SHA-256 `078f6ab5b90c48b111b0982c58a500600d471a2f3e93c9d44742b8d5ac4ade91`. The fresh 14-question file was written against the source PDFs before the candidate runs and uses different questions on those same documents. Its SHA-256 is `fc7b343bcb0d368b03daff499ea7389369d4103be95b18373df4da2a5fcde45d`. The fresh script preserves completed query results across restarts. Held-out resumption preserves successful questions and retries only rate-limited cases, with request pacing and an atomic checkpoint. Live provider results and costs can vary.
