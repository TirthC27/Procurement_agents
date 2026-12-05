# BidTrust retrieval optimization

The original two misses were **validation failures after correct retrieval and reranking**. The frozen optimized matcher scored **39/40**, up from **28/40** on a separate holdout. Groq-only scored **40/40**. The optimized matcher made one incorrect acceptance, so the zero-error target was not met. The purchase flow now separately requires clarification for explicit alternative specifications. The frozen matching score still includes the error.

## Trace of the original misses

| Stage | Expanded PVC material | Misspelled bump cap |
|---|---|---|
| Original query | `4 sq mm polyvinyl chloride insulated copper wire` | `basball safety cap light duty` |
| Original model inputs | Raw query for both models. Indexed text contains the SKU, English/Hindi names, aliases and unit. The later compatibility gate lowercased and tokenized the text. | Same flow. Indexed as `PPE-BUMP`, Light duty bump cap, including bump-cap and baseball safety-cap aliases. |
| BGE-M3 retrieval | `CBL-4-PVC` rank 1 at **0.706407** cosine, same-size FRLS second at **0.593655**. Reproduced depth-8 shortlist: PVC, FRLS 4, LUG-4, GLOVE-4, FRLS 6, CPVC-40, GI-40, LUG-6. | `PPE-BUMP` rank 1 at **0.616119**, IS2925 second at **0.481811**. Reproduced depth-8 shortlist: bump, IS2925, LED-18, GLOVE-3-long, GLOVE-1-long, GLOVE-2-long, GLOVE-0-long, GLOVE-1. |
| Qwen3 0.6B reranking | PVC **0.997881** and FRLS **0.992644**. The leader exceeded the 0.55 score and 0.35 cosine floors. | Bump **0.996203**, IS2925 **0.009786**. The gap also exceeded the 0.04 margin. |
| Exact rejection | The literal gate required `pvc`. Expanding the acronym alone would leave a second problem: FRLS was counted as a viable competitor and fell within the 0.04 margin. | The literal gate required `bump`, although light-duty evidence distinguished the cap and both models recognized it despite the misspelling. |
| Release behavior | Technical canonicalization sends `4 sq mm pvc insulated copper wire`. PVC cosine **0.768236**, rerank **0.999509**. Incompatible FRLS does not enter the margin. | The release leaves the spelling untouched. Bump cosine **0.615947**, rerank **0.996342**. Light-duty evidence supports the category and an industrial helmet is incompatible without IS 2925. |

Original scores are from demo run `cf61761626074d3693906d4d5e6ba1ae`. Candidate lists and updated scores are in [development.json](development.json) and [refined-development.json](refined-development.json). Groq recognized both descriptions without the literal gate. There is no evidence of an SIE API error or retrieval miss on either query.

## Development experiments and selection

The [64 labels](queries.json) were frozen before changing the matcher. Development contains 24 cases including the original 16. The independent 40-query holdout was not used to choose the profile, model, depth, or thresholds.

| Experiment | Correct on 24 development cases | Interpretation |
|---|---:|---|
| Original SIE and literal compatibility | 21 | All 16 present targets were in four candidates, yet three were withheld. |
| Refined compatibility, raw model input | 24 | Explicit material, product class, and variant checks produced the main gain. |
| Canonicalization with depth 8 | 24 | Preserved the score and standardized technical and multilingual terms. |
| Canonicalization with depth 4 | 24 | Same outcomes with **14,054 vs 28,003 rerank tokens**, a **49.8%** reduction. Selected before the holdout. |
| Hybrid lexical and semantic retrieval | 24 | No development Recall@4 or outcome gain. |
| Combined spelling, labelled documents and hybrid search, depth 6 | 24 | Additional complexity and 23,651 rerank tokens without an outcome gain. |
| Embeddings alone with compatibility | 24 | Fastest development arm at **69 ms** median with amortized query embedding. This arm has no held-out safety measurement. |
| Stricter 0.75 score and 0.08 margin | 24 | No development gain. Kept the original 0.55 score and 0.04 margin. |

Individual first-pass ablations for spelling, expansion, labelled catalogue documents, a domain instruction, hybrid retrieval and depth 12 all gave 21/24 with the initial policy. Qwen3 Reranker 4B also gave 21/24. The Qwen3 0.6B alternative encoder returned HTTP 404 for this endpoint/account and could not be measured. The release uses BGE-M3 and Qwen3 0.6B reranking. It has no Groq matching fallback.

## Held-out results

All four methods used the same 40 inputs and 100 catalogue entries. Correct abstentions count as correct outcomes. Recall and MRR are over the 25 queries with a known SKU. Calls are logical provider calls, including catalogue work when applicable. SDK retry attempts are not counted separately.

| Matcher | Accuracy | Correct accepts | Wrong accepts | Correct abstentions | Unnecessary abstentions | Recall@4 | Retrieval MRR | Median / p95 | Calls | Tokens | List-price estimate |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| Exact / alias | 15/40 | 0 | 0 | 15 | 25 | — | — | 1.75 / 1.92 ms | 0 | 0 | $0 |
| Groq-only | 40/40 | 25 | 0 | 15 | 0 | — | — | 1,976 ms batch, 49.4 ms amortized | 1 | 5,942 | $0.00698 |
| Original SIE | 28/40 | 16 | 3 | 12 | 9 | 100% | 0.933 | 602 / 2,118 ms | 42 | 52,415 | $0.00099 |
| Optimized SIE | 39/40 | 25 | 1 | 14 | 0 | 100% | 0.973 | 478 / 5,386 ms | 41 | 23,864 | $0.00041 |

Original SIE includes catalogue encoding. Optimized SIE reused those vectors. Comparing reranking alone, input tokens fell from **47,673 to 23,440**. Reranked MRR rose from 0.96 to 0.98. The optimized parallel run had a better median and worse p95. Full evidence is in [held-out.json](held-out.json).

The remaining wrong accept offered **either 12 or 16 mm** Fe500D bar. The compatibility parser recognized only the number carrying the unit at the end of the clause. The frozen matcher result is unchanged. The purchase workflow separately checks explicit numeric alternatives with shared units and routes them to clarification before using a suggested SKU. This is a safety regression check, not a revised holdout result.

## Latency and scale

The old report compared two serial SIE requests per product with one Groq batch across 16 products. The original SIE trace had approximately 1,234 ms median per embedding call and 1,258 ms per rerank. Groq's 1,235 ms was the full batch. Dividing it by 16 did not measure per-request latency.

In the alternating [warm individual-query probe](latency.json), both SIE matchers used a populated catalogue cache. Original measured **724 ms median / 771 ms p95** and optimized **713 ms / 787 ms**, using six development queries. Cold local catalogue setup took **2.85 s**. The provider GPU provisioning state was unknown. Reducing depth materially saved tokens. The individual-query probe does not establish a reliable speedup.

| Catalogue | Original SIE | Optimized SIE | Optimized Recall@4 | Optimized catalogue indexing | Optimized rerank tokens | Groq whole-catalogue |
|---|---:|---:|---:|---:|---:|---|
| 100 | 28/40 | 39/40 | 100% | 2.62 s | 23,440 | 40/40 |
| 500 | 28/40 | 39/40 | 100% | 8.10 s | 23,708 | HTTP 413, rate limit exceeded |
| 1,000 | 26/40 | 38/40 | 96% | 17.53 s | 23,887 | HTTP 413, rate limit exceeded |
| 5,000 | 25/40 | 38/40 | 96% | 96.13 s | 24,187 | Not rerun after the larger requests were refused |

The catalogue grows by adding deterministic synthetic industrial variants while preserving the original products and targets. Hybrid retrieval tied the release at 500 and 1,000. At 1,000 and 5,000 the 25 mm GI conduit target was crowded out of the top four by similar synthetic conduit bends. The compatibility gate abstained on the surviving candidates. The four-candidate rerank context kept input near 24k tokens across the scale set while catalogue preparation grew. The 5,000-product optimized indexed run took **2,087 ms median / 5,173 ms p95** under concurrent load and reported **330,654** tokens including 5,000 catalogue embeddings. Its partial list-price estimate including catalogue setup was **$0.011965**. Original SIE used the already-built catalogue at 5,000 and sent **49,744** rerank tokens. The two Groq refusals are limits of the tested account and full-catalogue request shape. They are not evidence of model accuracy at those sizes. [Scale evidence](scale.json) · [Scale baselines](scale-baselines.json) · [5,000 products](large.json)

## Questions for Superlinked engineering

The two original mistakes were application-layer checks after successful SIE ranking. Canonicalization and compatibility checks addressed those failure modes while the shorter shortlist halved reranking input. End-to-end latency still includes two network round trips. Can Serverless expose queue time, provider latency, and transport timing for encode and score separately? Is there an API for multiple independent query/candidate groups in one score request? Which account or model-profile flag explains the alternative encoder returning 404 while its public card is available? [SIE API reference](https://superlinked.com/docs/reference/api) · [SIE measurement methodology](https://superlinked.com/docs/evals/methodology)

## Implementation and live verification

The runtime matcher is in [demo_matching.py](../demo_matching.py) and the explicit-alternative purchase guard is in [demo_workflow.py](../demo_workflow.py). [demo_models.py](../demo_models.py) reuses HTTP connections per thread and records sanitized Groq status codes. The [demo benchmark](../demo_benchmark.py) uses the same frozen holdout and measurement code as the CLI. The dashboard exposes all four methods, Recall@4, MRR, per-query timing, and Groq's amortized batch timing.

All five live demo cases completed with guarded simulated notices. PDF, Hinglish, and three-supplier comparison returned approval-ready recommendations. The pipe scenario requested clarification. The supplier-compliance scenario held the quotation. A separate quote offering two sizes also requested clarification, with no recommendation. Direct approval returned HTTP 409 for both the two-size and compliance-hold runs. Approval of the eligible comparison generated simulated receipt `SIM-PO-5B73DE07AA41` with a live safe guard verdict.

Dashboard run `dd7f4234e34d4a1baa2f2c9c00daf4d0` completed with the same four holdout outcome counts shown above and 32/32 extracted fields. All 16 backend unit and regression tests passed. The frontend production build passed. [Reproduce measurements](README.md)
