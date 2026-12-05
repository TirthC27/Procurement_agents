"""Download the two official source PDFs and attach them through the ordinary tender API."""
import argparse
import json
from pathlib import Path

import requests

SOURCES = [
    ("esic-pumps.pdf", "ESIC pump and dewatering systems (archived)", 60,
     "https://sropune.esic.gov.in/attachments/tenderfile/NOTICE_INVITING_TENDER_NIT_for_Supply_Installation_Testing_and_Commissioning_of_Pump_Sets_and_Dewatering_System_including_E_M_Works_related_to_Plumbing_and_Drainage_System_English_1772442464.pdf"),
    ("iitd-2984.pdf", "IIT Delhi HVAC operations and maintenance (archived)", 50,
     "https://home.iitd.ac.in/public/storage/tenders_archives/2984.pdf"),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="http://127.0.0.1:8000")
    options = parser.parse_args()
    base = options.server.rstrip("/")
    sources = Path(__file__).parent / "tender_sources"
    sources.mkdir(exist_ok=True)
    listing = requests.get(f"{base}/tenders", timeout=15)
    listing.raise_for_status()
    existing = {row["title"]: row["tender_id"] for row in listing.json() if row.get("title") and row.get("tender_id")}
    for filename, title, pages, url in SOURCES:
        path = sources / filename
        if not path.exists():
            response = requests.get(url, timeout=30)
            response.raise_for_status()
            if not response.content.startswith(b"%PDF-"):
                raise ValueError(f"The publisher did not return a PDF for {filename}.")
            path.write_bytes(response.content)
        tender = existing.get(title)
        if tender is None:
            response = requests.post(f"{base}/tenders", json={"title": title, "stage": "draft",
                                     "requirements": {}, "external_source_url": url, "archived_demo": True}, timeout=15)
            response.raise_for_status()
            tender = response.json()["tender_id"]
        detail = requests.get(f"{base}/tenders/{tender}/intelligence", timeout=15)
        detail.raise_for_status()
        if not any(item["file_name"] == filename for item in detail.json()["attachments"]):
            with path.open("rb") as file:
                response = requests.post(f"{base}/tenders/{tender}/attachments", files={"file": (filename, file)}, timeout=20)
            response.raise_for_status()
        response = requests.post(f"{base}/tenders/{tender}/intelligence", json={"filename": filename}, timeout=15)
        response.raise_for_status()
        print(json.dumps({"tender": tender, "attachment": filename, "expected_pages": pages, "publisher_url": url,
                          **response.json()}))


if __name__ == "__main__":
    main()
