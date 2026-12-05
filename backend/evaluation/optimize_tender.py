"""Development ablations and independent validation for the tender retrieval release."""
import argparse
import base64
import hashlib
import json
from contextlib import closing
from pathlib import Path
from statistics import mean, median
from time import monotonic, sleep
from urllib.parse import quote

import pypdfium2 as pdfium

from database import get_db
from demo_models import DemoModels, ModelFailure
from evaluation.run_tender import HERE, CORPUS, load_questions, grade
from groq_ai import encode_image
from server import app
from tender_evidence import (
    ANSWER_PROMPT, EVIDENCE_PROMPT, evidence_window, normalized, page_chunks, lexical_ranks, retrieve, validate_answer,
)

FRESH = HERE / "tender_validation.tsv"
FRESH_SHA256 = "fc7b343bcb0d368b03daff499ea7389369d4103be95b18373df4da2a5fcde45d"


def fixtures():
    result = []
    raw = FRESH.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != FRESH_SHA256:
        raise ValueError("The independent validation labels changed.")
    for line in raw.decode("utf8").splitlines():
        if line and not line.startswith("#"):
            doc, pages, answer, question = line.split("|", 3)
            result.append({"id": f"fresh-{len(result)+1:02}", "doc": doc, "pages": list(map(int, pages.split(","))) if pages else [],
                           "terms": answer.split(";") if answer != "-" else [], "question": question})
    return result


def load_corpus():
    with app.app_context():
        db = get_db()
        corpus = {}
        for doc, filename in CORPUS.items():
            tender = db.tenders.find_one({"intelligence_documents.filename": filename})
            identifier = next(row["document_id"] for row in tender["intelligence_documents"] if row["filename"] == filename)
            corpus[doc] = {"chunks": list(db.tender_chunks.find({"document_id": identifier})),
                           "pages": list(db.tender_pages.find({"document_id": identifier}).sort("page"))}
    return corpus


def metrics(questions, ranks):
    recall, reciprocal = [], []
    for label, pages in zip(questions, ranks, strict=True):
        relevant = set(label["pages"])
        if not relevant or pages is None:
            continue
        recall.append(len(relevant & set(pages)) / len(relevant))
        reciprocal.append(next((1/rank for rank, page in enumerate(pages, 1) if page in relevant), 0))
    return {"recall": round(mean(recall), 4) if recall else None, "mrr": round(mean(reciprocal), 4) if reciprocal else None,
            "evaluated": len(recall)}


def trace_cost(trace):
    return round(sum(item.get("estimated_cost_usd") or 0 for item in trace), 8)


def development(corpus):
    labels = load_questions("dev")
    trace, trials = [], {}
    models = DemoModels(trace.append)
    for size, overlap in ((650, 90), (1250, 190), (1850, 280)):
        variants = {}
        for doc, source in corpus.items():
            rows, section = [], "Opening pages"
            for page in source["pages"]:
                for section, text in page_chunks(page["content"], section, size, overlap):
                    rows.append({"_id": str(len(rows)), "page": page["page"], "section": section, "content": text})
            variants[doc] = rows
        ranks = [[row["page"] for row in lexical_ranks(variants[q["doc"]], q["question"])[:6]] for q in labels]
        trials[f"lexical {size}/{overlap}"] = {**metrics(labels, ranks), "passages": sum(map(len, variants.values()))}
    for name, profile, k, pool, neighbor in (
        ("dense 6", "basic", 6, 12, False),
        ("existing 6/12", "optimized", 6, 12, True),
        ("candidate 5/12", "evidence", 5, 12, True),
        ("candidate 6/12", "evidence", 6, 12, True),
        ("candidate 8/18", "evidence", 8, 18, True),
    ):
        ranks, latencies, errors = [], [], []
        start_trace = len(trace)
        for q in labels:
            started = monotonic()
            try:
                ranks.append([row["page"] for row in retrieve(models, corpus[q["doc"]]["chunks"], q["question"],
                                  profile, k=k, pool=pool, neighbor=neighbor)])
                latencies.append(round((monotonic()-started)*1000))
            except ModelFailure as error:
                ranks.append(None)
                errors.append(str(error))
        trials[name] = {**metrics(labels, ranks), "ranked_pages": ranks, "query_ms": latencies, "errors": errors,
                        "query_cost_usd": trace_cost(trace[start_trace:])}
    return {"results": trials, "trace": trace}


def multivectors(corpus):
    import numpy as np
    trace, results = [], {}
    models = DemoModels(trace.append)
    labels = load_questions("dev")
    for model, rate in (("BAAI/bge-m3", 0.0499), ("lightonai/GTE-ModernColBERT-v1", 0.0332)):
        start = len(trace)
        def encode(items, is_query=False):
            response, meta = models.post_sie(f"encode/{quote(model, safe='')}",
                {"items": items, "params": {"output_types": ["multivector"], "is_query": is_query}})
            return {entry["id"]: np.array(entry["multivector"]["values"], dtype=np.float32).reshape(
                entry["multivector"]["num_tokens"], entry["multivector"]["token_dims"]) for entry in response["items"]}, meta
        def invoke(items, query=False):
            return models.record("Query late interaction" if query else "Index late interaction pages", "Superlinked SIE", model,
                                 lambda: encode(items, query), lambda vectors: {key: list(values.shape) for key, values in vectors.items()})
        try:
            indexes = {}
            before = monotonic()
            for doc, source in corpus.items():
                pages = [{"id": str(p["page"]), "text": p["content"]} for p in source["pages"] if p["content"].strip()]
                vectors = {}
                for offset in range(0, len(pages), 8):
                    vectors.update(invoke(pages[offset:offset+8]))
                indexes[doc] = vectors
            index_ms = round((monotonic()-before)*1000)
            index_end = len(trace)
            ranks, query_ms = [], []
            for label in labels:
                start_query = monotonic()
                vector = invoke([{"id": "q", "text": label["question"]}], True)["q"]
                ranked = sorted(indexes[label["doc"]], key=lambda page: float(
                    (vector @ indexes[label["doc"]][page].T).max(axis=1).sum()), reverse=True)
                ranks.append(list(map(int, ranked[:6])))
                query_ms.append(round((monotonic()-start_query)*1000))
            indexing_tokens = sum((entry.get("usage") or {}).get("input_tokens", 0) for entry in trace[start:index_end])
            query_tokens = sum((entry.get("usage") or {}).get("input_tokens", 0) for entry in trace[index_end:])
            results[model] = {**metrics(labels, ranks), "ranks": ranks, "index_ms": index_ms, "query_ms": query_ms,
                              "index_tokens": indexing_tokens, "query_tokens": query_tokens,
                              "estimated_index_usd": indexing_tokens*rate/1_000_000,
                              "estimated_query_usd": query_tokens*rate/1_000_000}
        except (ModelFailure, KeyError, TypeError, ValueError) as error:
            results[model] = {"error": str(error)}
    with pdfium.PdfDocument(HERE/"tender_sources"/CORPUS["esic"]) as doc, closing(doc[0]) as page, closing(page.render(scale=1.25)) as bitmap:
        image = base64.b64encode(encode_image(bitmap.to_pil())).decode("ascii")
    for visual in ("TomoroAI/tomoro-colqwen3-embed-4b", "vidore/colpali-v1.3-hf"):
        try:
            response, meta = models.post_sie(f"encode/{quote(visual,safe='')}",
                {"items":[{"id":"esic-page-1", "images":[{"data":image,"format":"jpeg"}]}], "params":{"output_types":["multivector"]}})
            results[visual] = {"document_encoding": "accepted", "usage": meta.get("usage"), "fields": list(response["items"][0])}
        except ModelFailure as error:
            results[visual] = {"error": str(error)}
    return {"results": results, "trace": trace}


def tables(corpus):
    import pdfplumber

    labels = load_questions("dev")
    text_ranks, table_ranks, audit = [], [], {}
    indexes = {}
    started = monotonic()
    for doc, source in corpus.items():
        rows, detection = list(source["chunks"]), {}
        with pdfplumber.open(HERE/"tender_sources"/CORPUS[doc]) as pdf:
            for number, page in enumerate(pdf.pages, 1):
                tables_on_page = page.extract_tables()
                useful = []
                for table in tables_on_page:
                    for table_row in table:
                        cells = [" ".join(cell.split()) for cell in table_row if cell and cell.strip()]
                        if len(cells) >= 2:
                            useful.append(" | ".join(cells))
                if useful:
                    detection[number] = len(useful)
                    for section, content in page_chunks("\n".join(useful), "Table rows"):
                        rows.append({"_id": f"table:{number}:{len(rows)}", "page": number, "section": section, "content": content})
        audit[doc] = {"table_rows_by_page": detection, "pages_with_native_text": sum(bool(p["content"].strip()) for p in source["pages"]),
                      "median_page_chars": sorted(len(p["content"]) for p in source["pages"])[len(source["pages"])//2]}
        indexes[doc] = rows
    for label in labels:
        doc = label["doc"]
        plain = corpus[doc]["chunks"]
        text_ranks.append([row["page"] for row in lexical_ranks(plain, label["question"])[:6]])
        table_ranks.append([row["page"] for row in lexical_ranks(indexes[doc], label["question"])[:6]])
    return {"results": {"native": metrics(labels, text_ranks), "native_and_table_rows": metrics(labels, table_ranks),
                        "audit": audit, "elapsed_ms": round((monotonic()-started)*1000)},
            "plain_rankings": text_ranks, "table_rankings": table_ranks}


def validation(corpus, output, k, pool):
    labels = fixtures()
    models = DemoModels(lambda _: None)
    report = {"labels_sha256": FRESH_SHA256, "reasoner": models.groq_model, "k": k, "pool": pool, "rows": []}
    if output.exists():
        prior = json.loads(output.read_text(encoding="utf8"))
        if any(prior[key] != report[key] for key in ("labels_sha256","reasoner","k","pool")):
            raise ValueError("Validation configuration changed.")
        report = prior
    completed = {(row["profile"], row["id"]) for row in report["rows"] if not row.get("error")}
    for profile in ("optimized", "evidence"):
        for label in labels:
            if (profile, label["id"]) in completed:
                continue
            trace, started = [], monotonic()
            models = DemoModels(trace.append)
            row = {**label, "profile": profile}
            try:
                hits = retrieve(models, corpus[label["doc"]]["chunks"], label["question"], profile,
                                k=6 if profile=="optimized" else k, pool=12 if profile=="optimized" else pool)
                passages = [{**hit, "_id": f"P{position}", "content": evidence_window(hit["content"], label["question"])}
                            for position, hit in enumerate(hits, 1)]
                supplied = [{"id": hit["_id"], "page": hit["page"], "text": hit["content"]} for hit in passages]
                raw = models.groq_json("Validation reasoner", EVIDENCE_PROMPT if profile=="evidence" else ANSWER_PROMPT,
                                      {"question": label["question"], "passages": supplied}, max_completion_tokens=650)
                graded = validate_answer(raw, label["question"], passages) if profile=="evidence" else raw
                verified = graded.get("evidence", [])
                if profile=="evidence":
                    cited = []
                    for ref in verified:
                        hit = next((p for p in passages if p["page"] == ref["page"] and p["document_id"] == ref["document_id"]
                                    and normalized(ref["quote"]) in normalized(p["content"])), None)
                        if hit:
                            cited.append({"id": hit["_id"], "quote": ref["quote"]})
                    graded = {**graded, "evidence": cited}
                row.update(grade(label, graded, passages, trace, profile))
                row["raw_answer"] = raw.get("answer")
                row["context_chars"] = sum(len(hit["content"]) for hit in passages)
                row["document_chars"] = sum(len(p["content"]) for p in corpus[label["doc"]]["pages"])
            except ModelFailure as error:
                row.update(error=str(error), retrieval_trace=trace)
            row["elapsed_ms"] = round((monotonic()-started)*1000)
            report["rows"] = [old for old in report["rows"] if (old["profile"], old["id"]) != (profile, label["id"])]
            report["rows"].append(row)
            report["summary"] = summarize_validation(report["rows"])
            tmp = output.with_suffix(".tmp")
            tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
            tmp.replace(output)
            # Spread inference admission. The timer above measures latency excluding inter-request idle.
            sleep(10)
    return report


def summarize_validation(rows):
    result = {}
    for profile in ("optimized", "evidence"):
        attempted = [row for row in rows if row["profile"] == profile]
        scored = [row for row in attempted if not row.get("error")]
        if not scored:
            continue
        stages = [stage for row in attempted for stage in row["retrieval_trace"]]
        usage = [stage["usage"] for stage in stages if stage["provider"] == "Groq" and stage.get("usage")]
        latencies = sorted(row["elapsed_ms"] for row in scored)
        result[profile] = {
            "attempted": len(attempted), "scored": len(scored), "provider_failures": len(attempted)-len(scored),
            "correct": sum(row["correct"] for row in scored), "unsupported": sum(row["unsupported"] for row in scored),
            "strict_source_page": sum(row["source_correct"] for row in scored),
            "correct_abstentions": sum(not row["pages"] and row["abstention"] for row in scored),
            **metrics(scored, [row["ranked_pages"] for row in scored]),
            "groq_prompt_tokens": sum(item.get("prompt_tokens", 0) for item in usage),
            "groq_completion_tokens": sum(item.get("completion_tokens", 0) for item in usage),
            "estimated_usd": trace_cost(stages),
            "context_chars": sum(row["context_chars"] for row in scored),
            "complete_document_chars": sum(row["document_chars"] for row in scored),
            "median_query_ms": median(latencies),
            "p95_query_ms": latencies[(len(latencies)*95+99)//100-1],
        }
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("dev", "tables", "multivector", "fresh"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--k", type=int, default=6)
    parser.add_argument("--pool", type=int, default=12)
    opts = parser.parse_args()
    corpus = load_corpus()
    if opts.phase == "fresh":
        validation(corpus, opts.output, opts.k, opts.pool)
    else:
        result = {"dev": development, "tables": tables, "multivector": multivectors}[opts.phase](corpus)
        opts.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
        print(json.dumps(result["results"], ensure_ascii=False))


if __name__ == "__main__":
    main()
