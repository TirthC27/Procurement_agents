"""Reproduce the comparison using the two attached public PDFs and frozen labels."""
import argparse
import hashlib
import json
import re
from collections import Counter
from threading import Lock
from pathlib import Path
from statistics import median
from time import monotonic, sleep

from server import app
from database import get_db
from demo_models import DemoModels, ModelFailure
from tender_evidence import ANSWER_PROMPT, evidence_refs, evidence_window, retrieve

HERE = Path(__file__).parent
LABELS = HERE / "tender_questions.tsv"
PROFILES = ("full", "basic", "rerank", "optimized")
CORPUS = {"esic": "esic-pumps.pdf", "iitd": "iitd-2984.pdf"}
BATCH_SIZE = 4
GROQ_LIMIT_LOCK = Lock()
next_reasoning_request = 0.0
provider_pause_until = 0.0


def retryable(error):
    return bool(re.search(r"HTTP (?:429|500|502|503|504)\b", error) or error == "Reasoner omitted the question.")


def load_questions(split):
    rows = []
    for line in LABELS.read_text(encoding="utf8").splitlines():
        if not line or line.startswith("#"):
            continue
        doc, group, pages, terms, question = line.split("|", 4)
        if group == split:
            rows.append({"id": f"{group}-{len(rows)+1:02}", "doc": doc, "question": question,
                         "pages": list(map(int, pages.split(","))) if pages else [],
                         "terms": terms.split(";") if terms != "-" else []})
    return rows


def norm(text):
    text = re.sub(r"(?<=\d),(?=\d)", "", text.lower())
    return re.sub(r"[^a-z0-9.%]", "", text)


def grade(row, response, found, trace, profile):
    raw = response.get("answer")
    answered = isinstance(raw, str) and bool(raw.strip())
    refs = evidence_refs(response.get("evidence"), found)
    gold = set(row["pages"])
    valid = bool(refs)
    expected = all(any(norm(option) in norm(raw) for option in group.split("~")) for group in row["terms"]) if answered else False
    first = next((index for index, page in enumerate(found, 1) if page["page"] in gold), None)
    retrieved = {page["page"] for page in found}
    return {"answer": raw if answered else None, "evidence": refs,
            "correct": (expected and valid) if gold else not answered,
            "abstention": not answered,
            "unsupported": answered and (not gold or not valid or not expected),
            "source_correct": bool(valid and {ref["page"] for ref in refs} <= gold),
            "recall": len(gold & retrieved) / len(gold) if gold and profile != "full" else None,
            "rr": (1 / first if first else 0) if gold and profile != "full" else None,
            "ranked_pages": [page["page"] for page in found] if profile != "full" else None,
            "retrieval_trace": trace}


def reason(models, data):
    global next_reasoning_request, provider_pause_until
    # Reserve tokens conservatively from the serialized request and the output cap.
    # Advance the clock across retries and provider errors in this process.
    estimated_tokens = len(json.dumps(data, ensure_ascii=False)) / 3.5 + 1650
    interval = min(60, estimated_tokens * 60 / 7800)
    if monotonic() < provider_pause_until:
        raise ModelFailure("Deferred by earlier Groq HTTP 429 (rate_limit_exceeded).")
    for attempt in range(4):
        try:
            with GROQ_LIMIT_LOCK:
                sleep(max(0, next_reasoning_request - monotonic()))
                next_reasoning_request = monotonic() + interval
                return models.groq_json("Tender benchmark · same reasoning model",
                    ANSWER_PROMPT + " Answer each question separately. Use only passages listed for that question, "
                    "or shared passages when no list is provided. Return one JSON object keyed by question ID "
                    "with answer/evidence entries. Limit each answer to 25 words and two brief exact excerpts.",
                    data)
        except ModelFailure as error:
            if "HTTP 429" not in str(error) or attempt == 3:
                raise
            response = getattr(error.__cause__, "response", None)
            try:
                delay = float(response.headers.get("retry-after", "12")) if response is not None else 12
            except ValueError:
                delay = 12
            if delay > 75:
                provider_pause_until = monotonic() + delay
                raise
            sleep(min(65, max(2, delay)))
    return {}


def requests_for_batch(profile, questions, shared):
    if profile == "full":
        yield {"questions": questions, "passages": list(shared.values())}
        return
    queued, ids = [], set()
    for row in questions:
        combined = ids.union(row["passage_ids"])
        if queued and sum(len(shared[label]["text"]) for label in combined) > 13200:
            yield {"questions": queued, "passages": [value for key, value in shared.items() if key in ids]}
            queued, ids = [], set()
        queued.append(row)
        ids.update(row["passage_ids"])
    if queued:
        yield {"questions": queued, "passages": [value for key, value in shared.items() if key in ids]}


def complete_batch(profile, rows, corpus, k, pool, neighbor, page_limit, *, resume_passages=None):
    trace = []
    models = DemoModels(trace.append)
    retrieval = {}
    batch_inputs = []
    shared = {}
    identifiers = {}
    started = monotonic()
    selected = [item for item in corpus["pages"] if page_limit is None or item["page"] <= page_limit]
    chunks = [item for item in corpus["chunks"] if page_limit is None or item["page"] <= page_limit]
    for row in rows:
        step_trace = []
        cached = (resume_passages or {}).get(row["id"])
        try:
            if cached is not None:
                passages = cached
            elif profile == "full":
                passages = selected
            else:
                passages = retrieve(DemoModels(step_trace.append), chunks, row["question"], profile=profile,
                                    k=k, pool=pool, neighbor=neighbor)
        except ModelFailure as error:
            retrieval[row["id"]] = (None, step_trace, str(error))
            continue
        labeled = []
        for item in passages:
            context = item["content"] if profile == "full" or cached is not None else evidence_window(item["content"], row["question"])
            identity = item["document_id"], item["page"], context
            if identity not in identifiers:
                label = f"P{len(identifiers)+1}"
                identifiers[identity] = label
                shared[label] = {"id": label, "page": item["page"], "text": context}
            labeled.append({**item, "_id": identifiers[identity], "content": context})
        retrieval[row["id"]] = (labeled, step_trace, None)
        payload = {key: row[key] for key in ("id", "question")}
        if profile != "full":
            payload["passage_ids"] = [item["_id"] for item in labeled]
        batch_inputs.append(payload)
    answers, errors = {}, {}
    for payload in requests_for_batch(profile, batch_inputs, shared):
        if not payload["questions"]:
            continue
        try:
            output = reason(models, payload)
            batch_answer = output.get("answers", output)
            if isinstance(batch_answer, dict):
                answers.update(batch_answer)
        except ModelFailure as failure:
            errors.update({row["id"]: str(failure) for row in payload["questions"]})
    compiled = []
    for row in rows:
        found, stages, retrieval_error = retrieval[row["id"]]
        response = answers.get(row["id"])
        failure = retrieval_error or errors.get(row["id"]) or ("Reasoner omitted the question." if not isinstance(response, dict) else None)
        metrics = grade(row, response if isinstance(response, dict) else {}, found or [], stages, profile)
        record = {**row, **metrics}
        if failure:
            record["error"] = failure
            if found and profile != "full" and retryable(failure):
                record["resume_passages"] = found
        compiled.append(record)
    return {"profile": profile, "elapsed_ms": round((monotonic() - started)*1000),
            "page_count": len(selected), "groq_trace": trace, "results": compiled}


def summarize(batches):
    rows = [row for batch in batches for row in batch["results"]]
    attempts = [row for row in rows if not row.get("error")]
    trials = [trial for batch in batches for trial in [batch, *batch.get("retry_history", [])]]
    stages = [stage for trial in trials for stage in trial["groq_trace"]]
    stages += [stage for row in rows for stage in row["retrieval_trace"]]
    stages += [stage for batch in batches for failure in batch.get("provider_failure_history", [])
               for stage in failure.get("retrieval_trace", [])]
    metered = [stage for stage in stages if stage.get("usage")]
    times = sorted(batch["elapsed_ms"] for batch in trials)
    successful = [batch for batch in trials if any(stage["status"] == "completed" for stage in batch["groq_trace"])]
    cost = lambda batch: sum(stage.get("estimated_cost_usd") or 0 for stage in batch["groq_trace"]
                             + [stage for row in batch["results"] for stage in row["retrieval_trace"]])
    recall = [row["recall"] for row in rows if row["recall"] is not None and row["ranked_pages"]]
    rr = [row["rr"] for row in rows if row["rr"] is not None and row["ranked_pages"]]
    return {"total": len(rows), "scored": len(attempts), "correct": sum(row["correct"] for row in attempts),
            "errors": dict(Counter(row["error"] for row in rows if row.get("error"))),
            "correct_abstentions": sum(row["abstention"] and not row["pages"] for row in attempts),
            "unsupported_answers": sum(row["unsupported"] for row in attempts),
            "valid_source_pages": sum(row["source_correct"] for row in attempts),
            "recall_at_context": round(sum(recall)/len(recall), 4) if recall else None,
            "mrr": round(sum(rr)/len(rr), 4) if rr else None,
            "groq_input_tokens": sum(stage["usage"].get("prompt_tokens", 0) for stage in metered if stage["provider"] == "Groq"),
            "groq_output_tokens": sum(stage["usage"].get("completion_tokens", 0) for stage in metered if stage["provider"] == "Groq"),
            "median_batch_ms": median(times) if times else None,
            "p95_batch_ms": times[max(0, (len(times)*95+99)//100-1)] if times else None,
            "est_usd": round(sum(stage.get("estimated_cost_usd") or 0 for stage in stages), 8),
            "first_batch_est_usd": round(cost(successful[0]), 8) if successful else None,
            "repeated_batch_est_usd": round(cost(successful[1]), 8) if len(successful) > 1 else None}


def scale_trials(corpus, k, pool, sizes):
    # Hold the question and answer page fixed while adding original PDF pages.
    # The 100-page corpus adds the first 40 pages of IIT Delhi as distractors.
    label = {"id": "scale-01", "doc": "esic", "pages": [1], "terms": ["4598034"],
             "question": "What estimated cost in rupees does the ESIC pump and dewatering tender state?"}
    outcome = []
    for size in sizes:
        esic = min(60, size)
        iitd = size - esic
        sample = {key: [row for row in corpus["esic"][key] if row["page"] <= esic] +
                       [row for row in corpus["iitd"][key] if row["page"] <= iitd]
                  for key in ("pages", "chunks")}
        for profile in ("full", "optimized"):
            if profile == "optimized":
                # Explicit metadata scope keeps other tenders out of buyer-specific retrieval.
                permitted = corpus["esic"]["pages"][0]["document_id"]
                scoped = {key: [row for row in rows if row["document_id"] == permitted] for key, rows in sample.items()}
            else:
                scoped = sample
            batch = complete_batch(profile, [label], scoped, k, pool, True, None)
            outcome.append({"collection_pages": size, "included_pages": {"esic": esic, "iitd": iitd},
                            "profile": profile, "batch": batch, "summary": summarize([batch])})
    return outcome


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--split", choices=("dev", "held"), required=True)
    cli.add_argument("--profile", choices=PROFILES + ("all",), default="all")
    cli.add_argument("--k", type=int, default=8)
    cli.add_argument("--pool", type=int, default=18)
    cli.add_argument("--no-neighbor", action="store_true")
    cli.add_argument("--pages", type=int)
    cli.add_argument("--scale", action="store_true")
    cli.add_argument("--resume", action="store_true", help="Reuse completed batches and retry rate-limited batches.")
    cli.add_argument("--output", required=True, type=Path)
    options = cli.parse_args()
    if options.scale and options.pages is not None and not 1 <= options.pages <= 110:
        cli.error("A scale subset must have 1–110 source pages.")
    with app.app_context():
        db = get_db()
        corpus = {}
        catalogue = {}
        for key, filename in CORPUS.items():
            tender = db.tenders.find_one({"intelligence_documents.filename": filename})
            if not tender:
                raise SystemExit(f"Attach and index {filename} first.")
            identifier = next(row["document_id"] for row in tender["intelligence_documents"] if row["filename"] == filename)
            entry = db.tender_documents.find_one({"_id": identifier, "state": "ready"})
            if not entry:
                raise SystemExit(f"Finish indexing {filename} first.")
            corpus[key] = {"pages": [{**page, "section": "PDF page", "content": page["content"]} for page in
                                      db.tender_pages.find({"document_id": identifier}, {"method": 0}).sort("page")],
                           "chunks": list(db.tender_chunks.find({"document_id": identifier}))}
            catalogue[key] = {key: entry.get(key) for key in ("fingerprint", "page_count", "chunk_count", "index_ms", "ocr_warnings")}
            catalogue[key]["index_est_usd"] = sum(stage.get("estimated_cost_usd") or 0 for stage in entry["trace"])
    questions = load_questions(options.split)
    profiles = PROFILES if options.profile == "all" else (options.profile,)
    reasoning_model = DemoModels(lambda _: None).groq_model
    evidence = {"labels_sha256": hashlib.sha256(LABELS.read_bytes()).hexdigest(),
                "configuration": {k: v for k, v in vars(options).items() if k not in ("output", "resume")},
                "model": reasoning_model, "corpus": catalogue, "batches": [], "results": {}}
    if options.scale:
        evidence["scale"] = scale_trials(corpus, options.k, options.pool, (options.pages,) if options.pages else (10, 25, 50, 100))
        options.output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf8")
        return
    jobs = []
    for profile in profiles:
        for doc in CORPUS:
            subject = [row for row in questions if row["doc"] == doc]
            jobs.extend((profile, subject[i:i+BATCH_SIZE], corpus[doc], options.k, options.pool, not options.no_neighbor, options.pages)
                        for i in range(0, len(subject), BATCH_SIZE))
    previous = {}
    reported_profiles = profiles
    if options.resume and options.output.is_file():
        saved = json.loads(options.output.read_text(encoding="utf8"))
        if saved["labels_sha256"] != evidence["labels_sha256"] or saved["corpus"] != catalogue:
            raise SystemExit("The label set or corpus differs from the checkpoint.")
        old_config = saved["configuration"]
        if any(old_config.get(key) != evidence["configuration"][key] for key in ("split", "k", "pool", "no_neighbor", "pages")):
            raise SystemExit("The retrieval configuration differs from the checkpoint.")
        model_names = {stage["model"] for batch in saved["batches"] for stage in batch.get("groq_trace", [])}
        if model_names and model_names != {reasoning_model}:
            raise SystemExit("The checkpoint used a different reasoning model.")
        previous = {(batch["profile"], tuple(row["id"] for row in batch["results"])): batch
                    for batch in saved["batches"]}
        reported_profiles = tuple(profile for profile in PROFILES
                                  if profile in profiles or any(key[0] == profile for key in previous))
    for job in jobs:
        key = (job[0], tuple(row["id"] for row in job[1]))
        batch = previous.get(key)
        if batch is None:
            batch = complete_batch(*job)
        else:
            pending = {row["id"] for row in batch["results"] if retryable(row.get("error", ""))}
            if pending:
                cached = {row["id"]: row["resume_passages"] for row in batch["results"] if "resume_passages" in row}
                retry = complete_batch(job[0], [row for row in job[1] if row["id"] in pending], *job[2:], resume_passages=cached)
                replaced = {row["id"]: row for row in retry["results"]}
                batch = {**batch,
                         "results": [replaced.get(row["id"], row) for row in batch["results"]],
                         "retry_history": [*batch.get("retry_history", []), retry],
                         "provider_failure_history": [*batch.get("provider_failure_history", []),
                             *[{"id": row["id"], "error": row["error"], "retrieval_trace": row["retrieval_trace"]}
                               for row in batch["results"] if row["id"] in pending]]}
        previous[key] = batch
        evidence["batches"] = list(previous.values())
        evidence["results"] = {profile: summarize([batch for batch in evidence["batches"] if batch["profile"] == profile])
                               for profile in reported_profiles}
        checkpoint = options.output.with_suffix(".tmp")
        checkpoint.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf8")
        checkpoint.replace(options.output)
    print(json.dumps(evidence["results"], indent=2))


if __name__ == "__main__":
    main()
