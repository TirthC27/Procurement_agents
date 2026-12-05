"""Measure four matchers on the same frozen holdout, then verify quote extraction."""

from demo_data import ASSETS, PRODUCT_BY_ID, QUOTE_HINDI, QUOTE_HINGLISH
from demo_matching import RELEASE_PROFILE
from demo_models import ModelFailure
from demo_workflow import SupplierQuote, grounded_quote, source_text
from evaluation.run_retrieval import load_labels, measurements


def benchmark(models, get_catalogue, capture):
    output = {}
    cases = load_labels("held_out")
    methods = (
        ("exact_alias", "exact"), ("groq_only", "groq"),
        ("sie_original", "legacy"), ("sie_rerank", "optimized"),
    )
    for key, method in methods:
        try:
            profile = RELEASE_PROFILE if method == "optimized" else None
            vectors = get_catalogue() if method in ("legacy", "optimized") else None
            result, _ = measurements(method, cases, PRODUCT_BY_ID, profile, vectors=vectors, emit=models.trace)
            counts = result["metrics"]
            abstentions = counts["correct_abstentions"] + counts["unnecessary_abstentions"]
            output[key] = {
                **counts, "status": ("measured" if counts["tested"] == counts["total"] else
                                      "partial" if counts["tested"] else "unavailable"),
                "incorrect_matches": counts["wrong_accepts"], "abstentions": abstentions,
                "abstention_rate": abstentions / counts["tested"] if counts["tested"] else None,
                "batch_ms": result["query_batch_ms"] if method == "groq" else None,
                "rows": result["rows"],
            }
        except ModelFailure as error:
            output[key] = {"status": "unavailable", "tested": 0, "total": len(cases), "error": str(error), "rows": []}
        capture(output)

    checks = [
        ({"format": "pdf", "content": (ASSETS / "deccan.pdf").read_bytes()}, "DCW-2607", 112, 13216, False, 7),
        ({"format": "image", "content": (ASSETS / "konkan.png").read_bytes()}, "KIS-2644", 147.50, 14750, True, 10),
        ({"format": "text", "text": QUOTE_HINGLISH}, "SET-2618", 106, 12508, False, 9),
        ({"format": "text", "text": QUOTE_HINDI}, "NB-2601", 85, 10030, False, 20),
    ]
    extraction = []
    for document, ref, price, total, inclusive, delivery in checks:
        row = {"format": document["format"], "reference": ref}
        try:
            source = source_text(document, models, "Benchmark · extraction document")
            quote, _ = grounded_quote(models.extract_quote(source, SupplierQuote, "Benchmark · quote fields"), source)
            line = quote["lines"][0] if quote["lines"] else {}
            expected = {"reference": ref, "total_inr": total, "delivery_days": delivery, "payment_days": 30,
                        "unit_price_inr": price, "price_includes_gst": inclusive, "gst_pct": 18, "quantity": 100}
            actual = {**quote, **line}
            row["fields"] = [{"field": key, "expected": value, "actual": actual.get(key),
                              "correct": actual.get(key) == value} for key, value in expected.items()]
        except (ModelFailure, ValueError) as error:
            row["error"] = str(error)
        extraction.append(row)
    tested_fields = [field for case in extraction for field in case.get("fields", [])]
    output["extraction"] = {
        "status": "measured" if all("fields" in row for row in extraction) else ("partial" if tested_fields else "unavailable"),
        "tested_fields": len(tested_fields), "total_fields": len(checks) * 8,
        "field_accuracy": (sum(field["correct"] for field in tested_fields) / len(tested_fields)) if tested_fields else None,
        "rows": extraction,
    }
    if models.groq_key and output["sie_rerank"]["tested"]:
        try:
            output["proposed_reasoning"] = models.groq_json(
                "Benchmark · proposed workflow reasoning",
                "Explain the deterministic SIE match outcomes without modifying them. "
                "Summarize how compatible sizes and abstentions affect a procurement reviewer. "
                "You do not know the reference answers. Return JSON with a short explanation field.",
                [{"query": row["query"], "selected": row["selected"], "top": row.get("candidates", [])[:2]}
                 for row in output["sie_rerank"]["rows"] if not row.get("error")],
            )
        except ModelFailure as error:
            output["proposed_reasoning"] = {"error": str(error)}
    capture(output)
    return output
