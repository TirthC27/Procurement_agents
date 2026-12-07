"""Read-only: print timestamps and label hashes used in BENCHMARK_PROVENANCE.md. Run from backend/."""
import hashlib
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for name in ("REPORT.md", "TENDER_REPORT.md", "TENDER_OPTIMIZATION.md", "held-out.json", "tender-held.json",
             "queries.json", "tender_questions.tsv"):
    path = ROOT / name
    digest = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    print(f"{name:24} modified {datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec='seconds')} sha256 {digest}")
held = json.loads((ROOT / "held-out.json").read_text(encoding="utf8"))
print("held-out created_at", held["created_at"], "label_sha256", held["label_sha256"][:16], "cases", held["cases"], "profile", held["profile"])
tender = json.loads((ROOT / "tender-held.json").read_text(encoding="utf8"))
print("tender-held labels_sha256", str(tender.get("labels_sha256"))[:16], "model", tender.get("model"))
retry = [batch for batch in tender["batches"] if batch.get("retry_history") or batch.get("provider_failure_history")]
print("batches with retry/provider history:", len(retry), "profiles", sorted({batch["profile"] for batch in retry}))
