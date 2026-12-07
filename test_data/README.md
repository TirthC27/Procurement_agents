# Test data

All files are **synthetic**. The suppliers, tenders, GST numbers and prices are fictional. Do not upload real
business documents: quotations and audio are sent to Superlinked SIE and Groq (and Deepgram for voice).

## Demonstration dataset (use these)

One tender and three suppliers. The tender asks for **100 m of 4 sq mm FRLS copper wire (`CBL-4-FRLS`)** with a
confirmed budget ceiling of **₹15,000 including GST**, delivery within 14 days, payment 30 days after delivery.

| File | Supplier (register ID) | Format | Expected extraction | Expected decision |
|---|---|---|---|---|
| `tenders/01_Master_Tender_60_pages.pdf` | none (BT-LAB-2026-001) | PDF, 60 pages | Indexed with page-linked evidence | Used as the tender document |
| `quotations/pdf/02_Deccan_Quotation.pdf` | Deccan Copper Works (SUP-01) | PDF, 10 pages | ₹112/m excl. GST, 18% GST, 10 days, 30 days payment | **Eligible**, ₹13,216 incl. GST |
| `quotations/pdf/03_Narmada_Quotation.pdf` | Narmada Budget Materials (SUP-04) | PDF, 10 pages | ₹85/m, ordinary PVC (non-FRLS), 25 days | **Held**: 25-day delivery and 58% on-time history; no safe catalogue match, so no SKU is guessed. Gross would be ₹10,030 |
| `quotations/pdf/04_Konkan_Quotation.pdf` | Konkan Industrial Supply (SUP-03) | PDF, 10 pages | ₹125/m, 12 days | **Eligible**, ₹14,750 incl. GST |
| `quotations/excel/03_Konkan_Quotation.xlsx` | Konkan Industrial Supply | Excel | Same as the Konkan PDF | **Eligible**, ₹14,750 |
| `quotations/excel/04_Konkan_Revised_Quotation.xlsx` | Konkan Industrial Supply | Excel | ₹108/m (revision `Q-KONKAN-001-R1`) | **Eligible**, ₹12,744 (net ₹10,800 + GST ₹1,944) |
| `quotations/whatsapp/13_Deccan_WhatsApp.txt` | Deccan Copper Works | Text | Same terms as the Deccan PDF | **Eligible**, ₹13,216 |
| `quotations/whatsapp/14_Narmada_WhatsApp.txt` | Narmada Budget Materials | Text | Same terms as the Narmada PDF | **Held** |
| `quotations/whatsapp/07_Supplier_Messages.txt` | Deccan, Narmada, Konkan, others | Text | Several short messages, one per paste | See the file |
| `quotations/images/05_Konkan_Price_Scan.png` | Konkan Industrial Supply | Scanned image | OCR of a price sheet | Exercises the image path |
| `quotations/audio/konkan_negotiation_voice_note.wav` | Konkan Industrial Supply | Synthetic speech, 36 s | Spoken offer | Exercises Voice Note Mode |

Every demonstration file was checked for supplier name, product, quantity (100 m), price and total, and the three
formats of each supplier agree. Supplier names match the register: the older sample set used unregistered names
such as "Deccan Electrical Supply" and was removed.

**Financial check (computed by `backend/financial.py`, not by the model):** Deccan 100 × ₹112 = ₹11,200 + 18% GST
₹2,016 = ₹13,216. Konkan 100 × ₹125 = ₹12,500 + ₹2,250 = ₹14,750. Konkan revised 100 × ₹108 = ₹10,800 + ₹1,944 = ₹12,744.

**Expected negotiation:** asking Konkan for ₹108/m excluding GST and receiving a confirmed offer creates revision
R1 (₹12,744), saving ₹2,006 gross (₹1,700 net, 13.6%). Only the Financial Agent re-runs; the other three agents reuse
their results. Ranking after revision: Deccan 88.75, Konkan 87.53. The buyer approves one winner; the order is simulated.

## One-pass demonstration

1. Start the app (see the root README) and sign in as `admin@demo.com` / `demo123`.
2. Tender Manager › Create Tender. Upload `tenders/01_Master_Tender_60_pages.pdf`, add line item `CBL-4-FRLS`
   quantity 100, set the budget ceiling to ₹15,000 including GST, choose Agent Mode.
3. Add supplier submissions: Deccan PDF, Narmada WhatsApp text, Konkan Excel.
4. Check the results against the table above. Open **Specialized agents** to see the four agents.
5. Optional: Procure OS › Validated Live Negotiation with Konkan. Or upload `04_Konkan_Revised_Quotation.xlsx`
   as a revision.
6. Award Decision › approve Deccan. A simulated purchase order of ₹13,216 is created. Approving a second
   supplier is rejected.

## Excel and edge-case fixtures

`quotations/excel/` holds the full spreadsheet set. `expected_results/excel_quotations.expected.json` holds the
expected fields, computed totals and decision for each file. The Excel files are produced by
`scripts/generate_excel_fixtures.py`; totals come from `financial.py`.

| File | Purpose | Expected |
|---|---|---|
| `01_Deccan_Quotation.xlsx`, `02_Narmada_Quotation.xlsx` | Spreadsheet versions of the PDFs | Eligible / Held |
| `05_Messy_Multilingual_Quotation.xlsx` | Hindi/English headers, merged cells | Eligible or clarification, ₹13,924 |
| `06_Incorrect_Total_Quotation.xlsx` | **Intentional error**: stated total ₹12,000 ≠ computed ₹13,216 | Held |
| `07_Ambiguous_Product_Quotation.xlsx` | **Intentional ambiguity**: "4 or 6 sq mm" | Needs clarification |
| `08_Over_Budget_Quotation.xlsx` | **Intentional**: ₹18,000 above the ₹15,000 ceiling | Held |
| `09_Multi_Item_Quotation.xlsx` | Several line items | Computed ₹23,686.40 |
| `10_Missing_Commercial_Terms.xlsx` | **Intentional**: delivery and payment missing | Needs clarification |
| `11_Deccan_Quotation_legacy.xls`, `12_Deccan_Quotation.csv` | Legacy `.xls` and CSV input | Eligible, ₹13,216 |

`expected_results/example_evaluation_konkan_R1.json` is a stored example of the structured evaluation output.

## Intentionally invalid files (`negative_cases/`)

These test rejection paths. They are **not** demonstration data.

| File | Purpose | Expected |
|---|---|---|
| `neg_61_pages.pdf` | One page over the 60-page quotation limit | Rejected with a page-count message |
| `neg_corrupt.pdf` | Unreadable PDF | Rejected |
| `neg_invalid_text_file.txt` | Plain text file sent where a document upload is expected | Rejected |
| `neg_oversize_2_3MB.png` | Oversize image (2.3 MB) | Rejected |

## Voice benchmark (`voice_benchmark/`)

`audio/` holds 63 synthetic clips (Windows OneCore en-IN/hi-IN voices, with speed, noise and pause variants) and
`labels.json` holds the facts each clip should yield. `build_dataset.py`, `synthesize.ps1` and the other `build_*`
scripts regenerate the audio and the larger conversation sets (these generated sets are not stored in the
repository; they need Windows, PowerShell and ffmpeg). Used by `backend/evaluation/run_voice_stt.py`.
