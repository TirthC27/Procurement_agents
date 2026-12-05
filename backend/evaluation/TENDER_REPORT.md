# Tender evidence benchmark and verification

The existing View Tender action opens Consult OS with the tender's attached PDFs. The same index serves clause search, document questions, supplier comparison, and pre-call and post-call evaluation. The existing guarded simulated approval records the tender and submission used by the decision. An indexed PDF supports page-cited review. It does not confer authority to enter a government contract.

## Sources and indexing

| Original document | PDF pages | Indexed passages | Index time | Estimated SIE indexing cost |
|---|---:|---:|---:|---:|
| ESIC re-tender W-17013/43/2025-PMD | 60 | 236 | 6.55 s | $0.001277 |
| IIT Delhi HVAC tender 9729/87/EW/IITD/2019-20 | 50 | 185 | 5.83 s | $0.001197 |

The originals are digitally readable. SIE LightOnOCR also indexed a rasterized copy of ESIC PDF page 1 in a separate one-page fallback test. OCR took 11.75 seconds and produced three passages. Total indexing took 12.49 seconds. The page viewer extracted one structured table from the digitally readable original. Re-indexing unchanged bytes reused the existing fingerprint. [ESIC publisher PDF](https://sropune.esic.gov.in/attachments/tenderfile/NOTICE_INVITING_TENDER_NIT_for_Supply_Installation_Testing_and_Commissioning_of_Pump_Sets_and_Dewatering_System_including_E_M_Works_related_to_Plumbing_and_Drainage_System_English_1772442464.pdf) · [IIT Delhi publisher PDF](https://home.iitd.ac.in/public/storage/tenders_archives/2984.pdf).

## Architecture and policy

- PDFium reads native text page by page. SIE LightOnOCR transcribes image-heavy pages with little text. PDFPlumber supplies the page viewer with structured cells when it can detect a table. PDF page numbers refer to the original file.
- MongoDB stores a model-versioned SHA-256 index, source pages, and section-aware passages. A pass runs BAAI BGE-M3 embeddings. Interactive retrieval combines dense and lexical ranks and uses Qwen3 Reranker 0.6B. The candidate list can expand around the best clause or an explicit annexure reference. The PDF and section or page-range filters restrict retrieval when supplied.
- Groq `qwen/qwen3.8-27b` performs the document reasoning for the reference runs. Source references resolve to retrieved passages with verified excerpts. Interactive answers also abstain on unsupported digits. Requirement extraction and broader compliance findings are AI interpretations with citations. Exact obligations and matching units can be checked deterministically. The compatibility matcher still uses its independent catalogue profile.
- Vapi receives retrieved tender context before the call. Vapi and Groq handle the live dialogue, while SIE Whisper reads recordings after the call. Existing human approval and SIE Guard remain the order and notice gates.

## Evaluation protocol

The 8 development and 44 held-out question labels were written against the original PDF pages before the runs. SHA-256 of [tender_questions.tsv](tender_questions.tsv) as executed is `078f6ab5b90c48b111b0982c58a500600d471a2f3e93c9d44742b8d5ac4ade91`. The numerical and text marker grader is reproducible and intentionally narrow. Alternate accurate phrasing or a different supporting page can earn a stricter score. Exact excerpt validation proves the passage exists. Semantic entailment is a separate judgment.

All four profiles use identical questions and the same Groq reasoning model. Full-document Groq receives every available page. Basic retrieval uses BGE-M3 dense ranking. SIE reranking uses a dense shortlist followed by Qwen3. Optimized retrieval combines lexical and dense candidates, Qwen3 reranking, and optional linked or nearby context. Retrieval profiles share the same 420-character lexical evidence-window budget for the reasoner in the benchmark. The interactive application supplies full selected passages. The metrics therefore describe the benchmark profile. They are not latency guarantees for the interface.

The frozen benchmark used six core passages and a twelve-passage candidate pool. The expanded development variant used eight passages and eighteen candidates. A separate lexical-only development check measured Recall@6 of 0.33, 0.33, and 0.67 for 650, 1,250, and 1,850 character chunks, respectively. These small comparisons leave room for wider-passage testing. The 1,250-character index and 190-character overlap were reused across the held-out profiles.

### Held-out measurements

| Architecture | Correct / scored | Provider failures | Correct abstentions | Unsupported or incorrect asserted answers | All cited pages match labels | Retrieval recall | MRR |
|---|---:|---:|---:|---:|---:|---:|---:|
| Full document and Groq | — | 44 HTTP 413 | — | — | — | — | — |
| Dense BGE-M3 and Groq | 32/44 | 0 | 0 | 11 | 18 | 0.625 | 0.475 |
| Dense BGE-M3, Qwen3 reranker, and Groq | 31/44 | 0 | 0 | 12 | 17 | 0.750 | 0.652 |
| Hybrid retrieval, Qwen3 reranker, and Groq | 8/10 | 34 HTTP 429 | 0 among scored answers | 2 | 0 | 0.800 | 0.673 |

The retrieval metrics use available rankings for every answerable question, including questions rate-limited during reasoning. Recall is measured at the returned context size. Optimized retrieval can add two passages to the six core passages. On the ten questions that received optimized reasoning, dense retrieval scored 7/10 and both reranking profiles scored 8/10. The optimized profile improved page retrieval. The constrained reasoning results leave the accuracy comparison inconclusive. Zero correct abstentions on scored questions and extraneous citations are material limitations.

| Architecture | Groq input / output tokens | Median / p95 batch wall time | Total estimated cost | First / second scored batch cost |
|---|---:|---:|---:|---:|
| Full document and Groq | No accepted requests | 0.19 / 0.27 s to rejection | No metered usage returned | — |
| Dense BGE-M3 and Groq | 32,834 / 4,080 | 24.90 / 97.95 s | $0.042617 | $0.003731 / $0.004286 |
| Dense BGE-M3, Qwen3 reranker, and Groq | 32,925 / 4,168 | 25.12 / 56.22 s | $0.045990 | $0.004353 / $0.004559 |
| Hybrid retrieval, Qwen3 reranker, and Groq | 8,497 / 1,233 | 13.63 / 118.69 s | $0.014718 | $0.004902 / $0.004781 |

Batches group up to four questions. Timing includes retrieval and provider wait. The optimized totals cover only accepted Groq requests plus the metered retrieval for all questions, so they cannot establish an end-to-end cost advantage. Index costs are reported separately. The test account's Groq Qwen daily token quota blocked 34 optimized reasoning requests after retrieval succeeded. The benchmark can resume these batches when the quota replenishes. [Held-out results](tender-held.json) · [Groq rate limits](https://console.groq.com/docs/rate-limits).

## Scalability check

This experiment repeats one grounded question. The 10-, 25-, and 50-page inputs use the first pages of the ESIC PDF. The 100-page corpus combines 60 ESIC pages and 40 IIT Delhi pages. Optimized retrieval restricts the 100-page collection to the tender ID named in the question. Each scored RAG answer cited page 1 and returned ₹45,98,034.

| Corpus pages | Full-document Groq | Optimized input / output tokens | Optimized wall time | Optimized estimated cost |
|---|---|---:|---:|---:|
| 10 | HTTP 429 | 1,095 / 131 | 8.67 s | $0.001461 |
| 25 | HTTP 413 | 1,188 / 131 | 10.17 s | $0.001552 |
| 50 | HTTP 413 | 1,184 / 131 | 9.22 s | $0.001550 |
| 100 | HTTP 429 | 1,184 / 131 | 6.17 s | $0.001551 |

The full-document results recorded provider failures during the shared-credential run. They do not measure the model's answer accuracy or establish comparative speed. The scale experiment used at most 100 pages from distinct source documents. The processor accepts PDFs up to 250 pages.

A separate paired 10-page run used Groq `openai/gpt-oss-20b` in both arms. Both returned the correct value and cited page 1 along with an extra page. Full-document Groq used 5,070 input tokens and 90 output tokens, took 3.89 seconds, and cost an estimated $0.000407. RAG used 1,133 input tokens and 117 output tokens, took 6.84 seconds, and cost an estimated $0.000181 with retrieval included. This was 77.7% fewer Groq input tokens and 55.6% lower estimated cost for one question. [Paired run](tender-scale-paired-10.json) · [Groq model pricing](https://console.groq.com/docs/model/openai/gpt-oss-20b).

## Procurement verification

The archived ESIC reference is paired with a synthetic supplier offer. The numerical check compares a quoted 90 calendar days with the two-month completion clause on PDF page 1. For this test, 62 days is a conservative upper bound. Page 19 also prohibits hanging or uncovered wires. Page 37 requires the bidder to declare that it has never been blacklisted. These checks apply only when the source contains the matching wording and the supplier explicitly makes the conflicting statement. The code keeps broader suggested conflicts separate as interpretations.

The existing supplier-submission endpoint returned all three violations with their source pages. In a 53.68-second tender-aware browser call, the synthetic supplier gave an opening rate of ₹120/m and confirmed ₹110/m. Post-call evidence identified the same 90-day delivery and uncovered wiring violations. The quote stayed held. Post-call processing took 57.36 seconds. Vapi reported $0.07090. The run reported 567 SIE credits and $0.001700 in estimated inference charges for stages with USD rates.

An eligible synthetic submission offered seven days against its one-page tender's 14-day requirement. The original approval action issued a ₹13,216 guarded simulated receipt, and Tender Manager returned it against the same submission. The original five quotation cases and the English voice note produced their expected policy outcomes. The catalogue rerun returned 39/40, including its previously documented wrong acceptance on an ambiguous alternative size. See the [main README](../../README.md#tender-document-evidence) for the commands and locations.

### Reproduce the five cases

1. Run `evaluation.load_tenders`, open the ESIC archive in Tender Manager, select **View Tender**, wait for indexing, and select **Overview**. Ask “What completion period is allowed on the cover page?” and open its page 1 citation.
2. In the existing supplier flow, attach an explicitly synthetic supplier PDF with the statement “We will leave installed wires hanging and uncovered.” Evaluate the selected supplier against the archived ESIC tender. The technical finding cites page 19.
3. Include “Our company was blacklisted by a government institution” in the synthetic offer and rerun the evaluation. The eligibility violation cites page 37 and prevents the submitted bid from reaching approval.
4. Use **Negotiate in Procure OS** for the same tender, with the supplier role played in the browser. State ₹120/m initially, confirm ₹110/m, then give a 90-day completion period. End the call and process the completed recording. The sourced page 1 limit should generate a hold if Whisper and the quote extraction recover the 90-day term.
5. Run the held-out and scale commands from the README. For the paired 10-page configuration, temporarily set `GROQ_MODEL=openai/gpt-oss-20b` in the benchmark shell and run the scale command with `--pages 10` and a distinct output path.

## Implementation files

- `tender_evidence.py` and `routes/tenders.py` provide the shared index, page evidence, retrieval, and prompt handling.
- `ai_eval.py`, `routes/submissions.py`, `routes/demo.py`, `routes/voice.py`, `vapi_voice.py`, and `demo_messages.py` connect the same evidence to supplier evaluation, comparison, negotiation, and approval.
- The existing Consult OS, RFP detail, Procure OS, and approval views consume the tender evidence API through `frontend/src/services/tenderEvidence.ts`.
- `load_tenders.py`, `run_tender.py`, the label file, the evaluation JSON files, and `tests/test_tender_evidence.py` reproduce the verification.
