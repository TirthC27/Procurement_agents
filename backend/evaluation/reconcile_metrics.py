"""Recompute published benchmark metrics from the frozen artifacts and compare them with the reports.

Read-only: the frozen JSON artifacts and REPORT.md / TENDER_REPORT.md are never modified. Run from backend/:

    python -m evaluation.reconcile_metrics evaluation/METRICS_RECONCILIATION.md

Every percentage states its denominator. Provider failures are never counted as correct and are never removed
from the attempted total.
"""
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent

# Values as printed in REPORT.md (held-out matcher table) and TENDER_REPORT.md (held-out tender table).
REPORTED_MATCHERS = {
    "exact": {"correct": 15, "wrong_accepts": 0, "correct_abstentions": 15, "unnecessary_abstentions": 25,
              "median_ms": 1.75, "p95_ms": 1.92},
    "groq": {"correct": 40, "wrong_accepts": 0, "correct_abstentions": 15, "unnecessary_abstentions": 0,
             "batch_ms": 1976, "amortized_ms": 49.4},
    "original": {"correct": 28, "wrong_accepts": 3, "correct_abstentions": 12, "unnecessary_abstentions": 9,
                 "recall_at_4": 1.0, "mrr": 0.933, "median_ms": 602, "p95_ms": 2118},
    "optimized": {"correct": 39, "wrong_accepts": 1, "correct_abstentions": 14, "unnecessary_abstentions": 0,
                  "recall_at_4": 1.0, "mrr": 0.973, "median_ms": 478, "p95_ms": 5386},
}
REPORTED_TENDER = {
    "basic": {"correct": 32, "scored": 44, "failures": 0, "unsupported": 11, "valid_pages": 18, "recall": 0.625, "mrr": 0.475,
              "groq_in": 32834, "groq_out": 4080, "median_s": 24.90, "p95_s": 97.95, "usd": 0.042617},
    "rerank": {"correct": 31, "scored": 44, "failures": 0, "unsupported": 12, "valid_pages": 17, "recall": 0.750, "mrr": 0.652,
               "groq_in": 32925, "groq_out": 4168, "median_s": 25.12, "p95_s": 56.22, "usd": 0.045990},
    "optimized": {"correct": 8, "scored": 10, "failures": 34, "unsupported": 2, "valid_pages": 0, "recall": 0.800, "mrr": 0.673,
                  "groq_in": 8497, "groq_out": 1233, "median_s": 13.63, "p95_s": 118.69, "usd": 0.014718},
}


def pct(numerator, denominator, places=1):
    return "—" if not denominator else f"{numerator / denominator * 100:.{places}f}%"


def nearest_rank_p95(values):
    values = sorted(values)
    return values[math.ceil(len(values) * 0.95) - 1] if values else None


def flag(reported, recomputed, tolerance=0.0):
    """Mark a mismatch. Rounded report values are allowed their printed precision (`tolerance`), at most 0.5 %."""
    if reported is None or recomputed is None:
        return ""
    allowed = min(tolerance, abs(float(reported)) * 0.005) if tolerance else 0.0
    return "" if abs(float(reported) - float(recomputed)) <= max(allowed, 1e-9) else " **≠ report**"


def mean_text(values, places=3):
    return f"{sum(values) / len(values):.{places}f}" if values else "—"


def matchers():
    data = json.loads((ROOT / "held-out.json").read_text(encoding="utf8"))
    lines = [f"## Catalogue matching holdout (`held-out.json`, created {data['created_at']})", "",
             "| Matcher | Correct / attempted | Accuracy | Wrong accepts | Correct abstentions | Unnecessary abstentions | "
             "Recall@4 (n) | MRR | Median ms (report) | p95 ms (report) |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name, run in data["runs"].items():
        rows = run["rows"]
        complete = [row for row in rows if "error" not in row]
        retrieved = [row for row in complete if row["expected"] and "retrieved" in row]
        correct = sum(row["expected"] == row["selected"] for row in complete)
        wrong = sum(bool(row["selected"]) and row["selected"] != row["expected"] for row in complete)
        correct_abstain = sum(row["selected"] is None and row["expected"] is None for row in complete)
        unnecessary = sum(row["selected"] is None and bool(row["expected"]) for row in complete)
        recall = sum(row["expected"] in row["retrieved"][:4] for row in retrieved) / len(retrieved) if retrieved else None
        mrr = (sum(1 / (row["retrieved"].index(row["expected"]) + 1) if row["expected"] in row["retrieved"] else 0
                   for row in retrieved) / len(retrieved)) if retrieved else None
        times = [row["duration_ms"] for row in complete]
        reported = REPORTED_MATCHERS.get(name, {})
        if name == "groq":
            batch = run.get("query_batch_ms")
            median_text = (f"{batch:,.0f} batch, {batch / len(rows):.1f} amortized (report {reported['batch_ms']:,} / "
                           f"{reported['amortized_ms']}){flag(reported['batch_ms'], batch, 0.5)}")
            p95_text = "not measured (single batch)"
        else:
            median_text = f"{median(times):,.2f} ({reported.get('median_ms')}){flag(reported.get('median_ms'), median(times), 0.5)}"
            p95 = nearest_rank_p95(times)
            p95_text = f"{p95:,.2f} ({reported.get('p95_ms')}){flag(reported.get('p95_ms'), p95, 0.5)}"
        lines.append(
            f"| {name} | {correct}/{len(rows)}{flag(reported.get('correct'), correct)} | {pct(correct, len(rows))} | {wrong}{flag(reported.get('wrong_accepts'), wrong)} | "
            f"{correct_abstain} | {unnecessary} | {('—' if recall is None else f'{recall:.0%}')} ({len(retrieved)}) | "
            f"{'—' if mrr is None else f'{mrr:.3f}'} | {median_text} | {p95_text} |")
    lines += ["", "Accuracy denominators are all 40 attempted queries; no query failed, so attempted = scored. "
              "Correct abstentions are counted as correct outcomes, as documented in REPORT.md."]
    return lines


def tender():
    data = json.loads((ROOT / "tender-held.json").read_text(encoding="utf8"))
    groups = defaultdict(list)
    for batch in data["batches"]:
        groups[batch["profile"]].append(batch)
    lines = ["## Tender question answering holdout (`tender-held.json`)", "",
             "| Profile | Correct / scored | Correct / attempted | Provider failures | Unsupported answers | All cited pages valid | "
             "Recall (n) | MRR | Groq in / out tokens | Median / p95 batch s | Estimated USD |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for profile, batches in groups.items():
        rows = [row for batch in batches for row in batch["results"]]
        scored = [row for row in rows if not row.get("error")]
        errors = Counter(row["error"].split(" (")[0] for row in rows if row.get("error"))
        correct = sum(row["correct"] for row in scored)
        recall = [row["recall"] for row in rows if row.get("recall") is not None and row.get("ranked_pages")]
        rr = [row["rr"] for row in rows if row.get("rr") is not None and row.get("ranked_pages")]
        trials = [trial for batch in batches for trial in [batch, *batch.get("retry_history", [])]]
        times = [trial["elapsed_ms"] / 1000 for trial in trials]
        stages = [stage for trial in trials for stage in trial["groq_trace"]]
        stages += [stage for row in rows for stage in row.get("retrieval_trace", [])]
        stages += [stage for batch in batches for failure in batch.get("provider_failure_history", [])
                   for stage in failure.get("retrieval_trace", [])]
        metered = [stage for stage in stages if stage.get("usage") and stage.get("provider") == "Groq"]
        groq_in = sum(stage["usage"].get("prompt_tokens", 0) for stage in metered)
        groq_out = sum(stage["usage"].get("completion_tokens", 0) for stage in metered)
        usd = sum(stage.get("estimated_cost_usd") or 0 for stage in stages)
        reported = REPORTED_TENDER.get(profile, {})
        failures = len(rows) - len(scored)
        lines.append(
            f"| {profile} | {correct}/{len(scored)} ({pct(correct, len(scored))}){flag(reported.get('correct'), correct)} | "
            f"{correct}/{len(rows)} ({pct(correct, len(rows))}) | {failures}{flag(reported.get('failures'), failures)} "
            f"{dict(errors) if errors else ''} | {sum(row['unsupported'] for row in scored)} | "
            f"{sum(row['source_correct'] for row in scored)}{flag(reported.get('valid_pages'), sum(row['source_correct'] for row in scored))} | "
            f"{mean_text(recall)} ({len(recall)}) | "
            f"{mean_text(rr)} | {groq_in:,} / {groq_out:,}{flag(reported.get('groq_in'), groq_in)} | "
            f"{median(times):.2f} / {nearest_rank_p95(times):.2f}{flag(reported.get('p95_s'), nearest_rank_p95(times), 0.01)} | "
            f"{usd:.6f}{flag(reported.get('usd'), usd, 0.000001)} |")
    lines += ["", "\"Correct / scored\" excludes provider failures from the denominator; \"Correct / attempted\" keeps them "
              "and counts them as not correct. Both are shown so neither hides the other."]
    return lines


def report():
    return "\n".join([
        "# Benchmark metrics reconciliation", "",
        "Generated by `evaluation/reconcile_metrics.py` from the frozen artifacts. The original reports and artifacts "
        "are unchanged. A cell marked **≠ report** differs from the published report value shown in parentheses or "
        "in REPORTED_* inside the script.", "",
        *matchers(), "", *tender(), ""])


if __name__ == "__main__":
    import sys

    text = report()
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(text, encoding="utf-8")
    else:
        sys.stdout.buffer.write(text.encode("utf-8"))
