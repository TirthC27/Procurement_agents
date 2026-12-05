# Retrieval evaluation

`queries.json` was frozen before changing the matcher. SHA-256 with LF line endings is `cf223f7b14a9e06875f9066b9321bca47691a1f427952130ccc51ff054b8c9cd`.

Development has 24 cases, including the original 16. Held-out has 40 distinct cases. A null target requires abstention. A wrong accepted SKU and an unnecessary abstention are recorded separately. This synthetic collection represents closed-catalogue procurement and cannot establish general accuracy.

## Configuration frozen before held-out testing

The release profile is `depth4`: canonical query normalization, original catalogue text, BGE-M3 semantic retrieval, four candidates, Qwen3 0.6B reranking with the existing domain instruction, then explicit compatibility checks. The existing 0.55 rerank, 0.35 cosine, and 0.04 score-margin thresholds stay in place. Development reached 24/24 with zero wrong accepts. Hybrid retrieval, alternative representations, and wider shortlists did not improve the refined development score. Four candidates reduce the amount of text sent to the reranker. Warm timing is measured separately.

## Reproduce

Run from `backend` with `SIE_API_KEY` and `GROQ_API_KEY` configured in your environment or local `.env`. Each command runs paid inference and rewrites that phase's JSON artifact. Hosted results, cold-start availability, timings and billed spend can vary.

```powershell
& .venv/Scripts/python.exe -m evaluation.run_retrieval development
& .venv/Scripts/python.exe -m evaluation.run_retrieval refined-development
& .venv/Scripts/python.exe -m evaluation.run_retrieval held-out --profile depth4
& .venv/Scripts/python.exe -m evaluation.run_retrieval latency --profile depth4
& .venv/Scripts/python.exe -m evaluation.run_retrieval scale --profile depth4
& .venv/Scripts/python.exe -m evaluation.run_retrieval scale-baselines --profile depth4
& .venv/Scripts/python.exe -m evaluation.run_retrieval large --profile depth4
```

`development.json` records the initial ablations before the second compatibility refinement. Running the development command against the current code uses the refined validator. The frozen matcher selection and the measured results are documented in [REPORT.md](REPORT.md). Stage metrics use provider-reported usage and list-price estimates where available.
