# Scoring formula reference

Policy `IN-DEMO-2026-01` (`backend/demo_data.py`). Weights are unchanged: price 65, on-time 20, delivery 10, payment 5 (sum 100 points). Implementation: `financial.policy_components`, `financial.score_population`.

## Policy score (ranking)

| Component | Formula | Range | Direction |
|---|---|---|---|
| Price | 65 × lowest eligible gross ÷ this gross | (0, 65] | lower gross scores higher |
| On-time | 20 × register on-time % ÷ 100 | [0, 20] | better history scores higher |
| Delivery | 10 × (1 − days ÷ (14 + 1)) | [0.67, 10] for 0–14 days | faster scores higher; 0 days = 10 |
| Payment | 5 × min(days, 45) ÷ 45 | [0, 5] | longer buyer credit scores higher |

- Weights are points and are applied once.
- Components are summed exactly (Decimal); the score is rounded to 2 dp after summing. Components are shown rounded to 2 dp, so the displayed parts can differ from the displayed total by ±0.01.
- Ranking uses the exact score; ties are broken by lower gross, then supplier ID, then submission/input ID.
- Missing gross, delivery, payment or on-time history excludes the quotation from scoring. No default is substituted.

### Comparison population

Each supplier's active (latest successfully evaluated) quotation with status `eligible` and complete terms. Held, clarification, provider-pending, failed, running and superseded versions are removed before the lowest gross is taken, so they cannot change any eligible supplier's score. The AI Lab run comparison (`compare_quotes`) and the tender ranking (`rank_submissions`) use the same scorer; a test checks they agree.

### Reproduced TND-2026-133 scores

Lowest eligible gross = ₹12,744 (Konkan NEG1).

| Supplier | Gross | On-time | Delivery | Payment | Price | On-time | Delivery | Payment | Exact total | Score |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Deccan Copper Works (Q-DECCAN-001) | ₹13,216 | 97% | 10 d | 30 d | 62.678571 | 19.400000 | 3.333333 | 3.333333 | 88.745238 | **88.75** |
| Konkan Industrial Supply (Q-KONKAN-001-NEG1) | ₹12,744 | 86% | 12 d | 30 d | 65.000000 | 17.200000 | 2.000000 | 3.333333 | 87.533333 | **87.53** |

The previously reported 88.74 summed components already rounded to 2 dp (62.68 + 19.40 + 3.33 + 3.33). The policy formula gives 88.745238, which rounds to 88.75. Konkan's 87.53 was already correct. The order (Deccan first) is mathematically justified by the policy: Deccan's 11 points of better history and 1.33 points of faster delivery outweigh its 2.32-point price disadvantage.

## Section scores (evaluation completeness)

`procurement.evaluation_sections`: verification, eligibility, technical, financial and legal scores are each the percentage of known checks that passed, rounded half up to a whole number (`financial.section_score`). Unknown checks are not counted; a check whose answer is missing counts as not met. The overall evaluation score is the mean of the five section scores, 1 dp half up, and is absent when any section is unassessable. This score describes evaluation completeness; it is not the ranking score.

## Matching scores

BGE-M3 cosine similarity and Qwen3 reranker scores are compared with fixed floors (rerank ≥ 0.55, cosine ≥ 0.35, margin ≥ 0.04), higher is better. They are raw model scores, not calibrated probabilities, and are shown as raw numbers (AI Lab). The Technical Evaluation table no longer converts any score to a percentage.

## Historical price review

Deviation = (net unit paise − median historical net unit paise) ÷ median × 100, flagged when |deviation| > 20%. Historical records are synthetic (`HISTORY`), deduplicated by record ID; the vendor profile shows the on-time rate with its synthetic sample size.
