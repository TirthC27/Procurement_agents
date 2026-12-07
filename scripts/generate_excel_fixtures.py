"""Generate the synthetic supplier spreadsheet quotations used to test BidTrust's spreadsheet intelligence.

Run from the repository root:  backend/.venv/Scripts/python.exe scripts/generate_excel_fixtures.py

Each workbook uses a different layout (header position, column order, labels, sheets, merged headers, formulas,
languages). Expected totals in test_data/expected_results/excel_quotations.expected.json are computed with backend/financial.py, never typed in by hand.
`xlwt` is needed only to write the legacy .xls fixture.
"""
import csv
import json
import re
import sys
import zipfile
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "test_data"
HERE = DATA_DIR / "quotations" / "excel"
WHATSAPP = DATA_DIR / "quotations" / "whatsapp"
EXPECTED_DIR = DATA_DIR / "expected_results"
sys.path.insert(0, str(ROOT / "backend"))
import financial  # noqa: E402

THIN = Side(style="thin", color="8C9A8F")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="DDEBD5")
TITLE = Font(bold=True, size=14, color="1F3A2B")
BOLD = Font(bold=True)
RUPEE = '"₹"#,##0.00'
PCT = "0%"
BUYER = ["To:", "Procurement Cell, Synthetic Metro Rail Corporation (demo buyer)"]


def style_header(ws, row, first, last):
    for col in range(first, last + 1):
        cell = ws.cell(row=row, column=col)
        cell.font, cell.fill, cell.border = BOLD, HEAD_FILL, BOX
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def box(ws, rows, first, last):
    for row in rows:
        for col in range(first, last + 1):
            ws.cell(row=row, column=col).border = BOX


def widths(ws, values):
    for letter, width in values.items():
        ws.column_dimensions[letter].width = width


def inject_cached(path, values):
    """Write Excel-style cached formula results (<v>) into an openpyxl workbook, as Excel does when it saves."""
    with zipfile.ZipFile(path) as source:
        parts = {name: source.read(name) for name in source.namelist()}
    for (sheet_file, cell), value in values.items():
        name = f"xl/worksheets/{sheet_file}"
        xml = parts[name].decode("utf-8")
        xml, count = re.subn(rf'(<c r="{cell}"[^>]*>)(<f>[^<]*</f>)(<v>[^<]*</v>|<v\s*/>)?', rf"\g<1>\g<2><v>{value}</v>", xml)
        assert count == 1, (cell, sheet_file)
        parts[name] = xml.encode("utf-8")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target:
        for name, data in parts.items():
            target.writestr(name, data)


def totals(lines, charges=(), freight_included=None):
    amounts = [{**financial.line_amounts(q, p, g, inc), "gst_pct": g} for q, p, g, inc in lines]
    if charges:
        result, issues = financial.apply_charges(amounts, list(charges), freight_included)
        assert not issues, issues
        return {key: result[key] for key in ("net_paise", "gst_paise", "gross_paise")}
    total = financial.quote_totals(amounts)
    return {key: total[key] for key in ("net_paise", "gst_paise", "gross_paise")}


EXPECTED = {}


def expect(name, **values):
    EXPECTED[name] = values


# ---------------------------------------------------------------- 01 Deccan: classic letterhead, two sheets, formulas
def deccan():
    wb = Workbook()
    ws = wb.active
    ws.title = "Quotation"
    ws.merge_cells("A1:I1")
    ws["A1"] = "Deccan Copper Works"
    ws["A1"].font = TITLE
    ws["A2"] = "Plot 14, MIDC Bhosari, Pune 411026 · sales@deccancopper.example"
    ws.merge_cells("A2:I2")
    ws["A3"], ws["B3"] = "GSTIN", "29AABCD1234E1Z5"
    ws["A4"], ws["B4"] = "Quotation No", "Q-DECCAN-001"
    ws["A5"], ws["B5"] = "Date", "05-12-2026"
    ws["A6"], ws["B6"] = BUYER
    ws["A7"], ws["B7"] = "Supplier ID", "SUP-01"
    ws.merge_cells("A8:I8")
    ws["A8"] = "QUOTATION FOR SUPPLY OF ELECTRICAL CABLE (BT-LAB-2026-001)"
    ws["A8"].font = BOLD
    headers = ["S.No", "Item Description", "HSN", "Qty", "Unit", "Rate (₹, excl. GST)", "GST %", "GST Amount (₹)", "Line Total (₹)"]
    for col, text in enumerate(headers, 1):
        ws.cell(row=10, column=col, value=text)
    style_header(ws, 10, 1, 9)
    ws.append([])
    row = [1, "4 sq mm FRLS copper wire", "8544", 100, "m", 112, 0.18, "=D11*F11*G11", "=D11*F11+H11"]
    for col, value in enumerate(row, 1):
        ws.cell(row=11, column=col, value=value)
    ws["F11"].number_format = ws["H11"].number_format = ws["I11"].number_format = RUPEE
    ws["G11"].number_format = PCT
    box(ws, [11], 1, 9)
    ws["H13"], ws["I13"] = "Grand Total (incl. GST)", "=SUM(I11:I11)"
    ws["H13"].font = ws["I13"].font = BOLD
    ws["I13"].number_format = RUPEE
    ws["A15"] = "Prices are exclusive of GST; GST 18% extra as shown."
    widths(ws, {"A": 14, "B": 34, "C": 8, "D": 7, "E": 6, "F": 18, "G": 8, "H": 22, "I": 18})
    terms = wb.create_sheet("Terms")
    terms["A1"] = "Commercial terms"
    terms["A1"].font = TITLE
    for index, (label, value) in enumerate([
            ("Delivery period", "10 calendar days from PO"), ("Payment terms", "30 days after accepted delivery and invoice"),
            ("Bid validity", "90 days from the date of quotation"), ("Freight", "Freight included to buyer's depot"),
            ("Advance", "No advance payment")], 3):
        terms.cell(row=index, column=1, value=label).font = BOLD
        terms.cell(row=index, column=2, value=value)
    widths(terms, {"A": 20, "B": 52})
    path = HERE / "01_Deccan_Quotation.xlsx"
    wb.save(path)
    inject_cached(path, {("sheet1.xml", "H11"): "2016", ("sheet1.xml", "I11"): "13216", ("sheet1.xml", "I13"): "13216"})
    expect(path.name, status="eligible", supplier_id="SUP-01", reference="Q-DECCAN-001", delivery_days=10, payment_days=30,
           validity_days=90, lines=[{"sku": "CBL-4-FRLS", "quantity": 100, "unit_price_inr": 112, "gst_pct": 18, "price_includes_gst": False}],
           **totals([(100, 112, 18, False)]), stated_total_inr=13216, formulas="cached Excel results")
    return wb


# ---------------------------------------------------------------- 02 Narmada: one sheet, different column order and labels
def narmada():
    wb = Workbook()
    ws = wb.active
    ws.title = "Price Offer"
    ws["A1"] = "NARMADA BUDGET MATERIALS — PRICE OFFER / QUOTATION"
    ws["A1"].font = TITLE
    ws["A2"], ws["B2"] = "Supplier", "Narmada Budget Materials"
    ws["A3"], ws["B3"] = "Register code", "SUP-04"
    ws["A4"], ws["B4"] = "Offer reference", "Q-NARMADA-001"
    headers = ["Material", "Required Units", "UoM", "Basic Rate (Rs)", "Tax %", "Value (Rs)"]
    for col, text in enumerate(headers, 1):
        ws.cell(row=6, column=col, value=text)
    style_header(ws, 6, 1, 6)
    for col, value in enumerate(["4 sq mm ordinary PVC copper wire (non-FRLS)", 100, "m", 85, 0.18, "=B7*D7*(1+E7)"], 1):
        ws.cell(row=7, column=col, value=value)
    ws["E7"].number_format = PCT
    box(ws, [7], 1, 6)
    ws["E9"], ws["F9"] = "Total incl. GST", "=F7"
    ws["A11"], ws["B11"] = "Rates", "Basic rate plus 18% GST extra"
    ws["A12"], ws["B12"] = "Delivery", "25 calendar days from PO"
    ws["A13"], ws["B13"] = "Payment", "30 days after accepted delivery and invoice"
    ws["A14"], ws["B14"] = "Freight", "Included"
    widths(ws, {"A": 42, "B": 16, "C": 7, "D": 16, "E": 18, "F": 14})
    path = HERE / "02_Narmada_Quotation.xlsx"
    wb.save(path)
    # "Ordinary PVC ... non-FRLS" has no safe single catalogue match (expected: clarification, never a guessed SKU),
    # so no total is computed; the quotation is held on delivery history and the 25-day delivery period.
    expect(path.name, status="held", supplier_id="SUP-04", reference="Q-NARMADA-001", delivery_days=25, payment_days=30,
           lines=[{"sku": None, "quantity": 100, "unit_price_inr": 85, "gst_pct": 18, "price_includes_gst": False}],
           expected_flags=["delivery_deadline", "historical_delivery"],
           formulas="recalculated (no cached results)")


# ---------------------------------------------------------------- 03/04 Konkan: summary + rates + terms sheets
def konkan(revised=False):
    price = 108 if revised else 125
    reference = "Q-KONKAN-001-R1" if revised else "Q-KONKAN-001"
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    summary["A1"] = "REVISED QUOTATION" if revised else "QUOTATION"
    summary["A1"].font = TITLE
    rows = [("Supplier", "Konkan Industrial Supply"), ("Supplier code", "SUP-03"), ("GSTIN", "29AAFCK5678M1Z2"),
            ("Quotation ref", reference), ("Tender", "BT-LAB-2026-001 · FRLS copper wire")]
    if revised:
        rows += [("Supersedes", "Q-KONKAN-001 dated 01-12-2026"), ("Reason", "Revised price after negotiation")]
    for index, (label, value) in enumerate(rows, 3):
        summary.cell(row=index, column=1, value=label).font = BOLD
        summary.cell(row=index, column=2, value=value)
    widths(summary, {"A": 18, "B": 46})
    rates = wb.create_sheet("Rates")
    rates.merge_cells("A1:E1")
    rates["A1"] = "Schedule of rates (INR)"
    rates["A1"].font = BOLD
    headers = ["Product", "Price/Unit (₹) + GST", "Qty (metre)", "GST", "Amount incl. GST (₹)"]
    for col, text in enumerate(headers, 1):
        rates.cell(row=3, column=col, value=text)
    style_header(rates, 3, 1, 5)
    for col, value in enumerate(["4 sq mm FRLS copper wire", price, 100, 0.18, "=B4*C4*(1+D4)"], 1):
        rates.cell(row=4, column=col, value=value)
    rates["D4"].number_format = PCT
    rates["B4"].number_format = rates["E4"].number_format = RUPEE
    box(rates, [4], 1, 5)
    rates["D6"], rates["E6"] = "Total payable", "=SUM(E4:E5)"
    rates["E6"].number_format = RUPEE
    widths(rates, {"A": 30, "B": 22, "C": 12, "D": 8, "E": 22})
    terms = wb.create_sheet("Terms")
    for index, (label, value) in enumerate([
            ("Delivery (calendar days from PO)", 12), ("Payment", "30 days after accepted delivery and invoice"),
            ("Validity", "90 days"), ("Freight", "Freight included, advance nahi chahiye"),
            ("Note", "Rates ke upar GST 18% alag se")], 1):
        terms.cell(row=index, column=1, value=label).font = BOLD
        terms.cell(row=index, column=2, value=value)
    widths(terms, {"A": 34, "B": 46})
    name = "04_Konkan_Revised_Quotation.xlsx" if revised else "03_Konkan_Quotation.xlsx"
    wb.save(HERE / name)
    expect(name, status="eligible", supplier_id="SUP-03", reference=reference, delivery_days=12, payment_days=30, validity_days=90,
           lines=[{"sku": "CBL-4-FRLS", "quantity": 100, "unit_price_inr": price, "gst_pct": 18, "price_includes_gst": False}],
           **totals([(100, price, 18, False)]), revision=revised)


# ---------------------------------------------------------------- 05 Messy multilingual
def messy():
    wb = Workbook()
    cover = wb.active
    cover.title = "Cover"
    cover.merge_cells("B2:F3")
    cover["B2"] = "Konkan Industrail Supply Pvt. Ltd."
    cover["B2"].font = TITLE
    cover["B5"], cover["C5"] = "Supplier ID", "SUP-03"
    cover["B7"], cover["C7"] = "Quote no.", "KIS/Q/2026/051"
    cover["B9"] = "कोटेशन — FRLS तार की आपूर्ति"
    items = wb.create_sheet("Maal Suchi")
    items["A1"] = "Konkan Industrail Supply Pvt. Ltd. — rate list"
    items.merge_cells("D3:E3")
    items["D3"] = "Keemat (INR)"
    headers = ["क्र.सं.", "Mal ka naam / सामग्री", "Kitna chahiye", "Dar ₹ per mtr", "Kar %", "Ikai", "Kul rakam ₹"]
    for col, text in enumerate(headers, 1):
        items.cell(row=4, column=col, value=text)
    style_header(items, 3, 4, 5)
    style_header(items, 4, 1, 7)
    for col, value in enumerate([1, "4 sq mm FRLS तांबे की तार", 100, 118, "18%", "mtr", "=C6*D6*1.18"], 1):
        items.cell(row=6, column=col, value=value)       # row 5 is intentionally blank
    for col, text in enumerate(headers, 1):              # repeated header (printed page break)
        items.cell(row=8, column=col, value=text)
    items["F11"], items["G11"] = "Kul yog", "=G6"
    widths(items, {"A": 7, "B": 34, "C": 14, "D": 14, "E": 8, "F": 8, "G": 16})
    terms = wb.create_sheet("Shartein")
    for index, (label, value) in enumerate([
            ("Delivery", "PO ke 12 calendar days mein"), ("Payment", "accepted delivery aur invoice ke 30 days baad"),
            ("GST", "Rate ke upar GST 18% extra"), ("Freight", "Freight included")], 2):
        terms.cell(row=index, column=1, value=label)
        terms.cell(row=index, column=2, value=value)
    wb.save(HERE / "05_Messy_Multilingual_Quotation.xlsx")
    expect("05_Messy_Multilingual_Quotation.xlsx", status="eligible_or_clarification", supplier_id="SUP-03",
           supplier_name_variant=True, reference="KIS/Q/2026/051", delivery_days=12, payment_days=30,
           lines=[{"sku": "CBL-4-FRLS", "quantity": 100, "unit_price_inr": 118, "gst_pct": 18, "price_includes_gst": False}],
           **totals([(100, 118, 18, False)]))


# ---------------------------------------------------------------- 06 Incorrect total (literal values, flat sheet)
def incorrect_total():
    wb = Workbook()
    ws = wb.active
    ws.title = "Quote"
    for index, (label, value) in enumerate([("Deccan Copper Works", None), ("Quotation", "Q-DECCAN-006"),
                                            ("Supplier code", "SUP-01")], 1):
        ws.cell(row=index, column=1, value=label)
        if value:
            ws.cell(row=index, column=2, value=value)
    ws["A1"].font = TITLE
    for col, text in enumerate(["Description", "Quantity", "Unit", "Unit Price (₹, excl. GST)", "GST %"], 1):
        ws.cell(row=5, column=col, value=text)
    style_header(ws, 5, 1, 5)
    for col, value in enumerate(["4 sq mm FRLS copper wire", 100, "m", 112, 18], 1):
        ws.cell(row=6, column=col, value=value)
    ws["D8"], ws["E8"] = "Total amount payable incl. GST (₹)", 12000
    ws["A10"], ws["B10"] = "Delivery", "10 calendar days"
    ws["A11"], ws["B11"] = "Payment", "30 days after accepted delivery and invoice"
    widths(ws, {"A": 30, "B": 14, "C": 6, "D": 30, "E": 10})
    wb.save(HERE / "06_Incorrect_Total_Quotation.xlsx")
    expect("06_Incorrect_Total_Quotation.xlsx", status="held", supplier_id="SUP-01", stated_total_inr=12000,
           lines=[{"sku": "CBL-4-FRLS", "quantity": 100, "unit_price_inr": 112, "gst_pct": 18, "price_includes_gst": False}],
           **totals([(100, 112, 18, False)]), expected_flags=["quote_arithmetic"])


# ---------------------------------------------------------------- 07 Ambiguous product
def ambiguous():
    wb = Workbook()
    ws = wb.active
    ws.title = "Offer"
    ws["A1"], ws["A2"], ws["B2"] = "Deccan Copper Works", "Quotation ref", "Q-DECCAN-007"
    ws["A1"].font = TITLE
    for col, text in enumerate(["Item", "Qty", "Unit", "Rate excl. GST (Rs)", "GST %", "Amount (Rs)"], 1):
        ws.cell(row=4, column=col, value=text)
    style_header(ws, 4, 1, 6)
    for col, value in enumerate(["FRLS copper wire 4 or 6 sq mm (confirm size)", 100, "m", 112, 0.18, "=B5*D5"], 1):
        ws.cell(row=5, column=col, value=value)
    ws["E5"].number_format = PCT
    ws["A7"], ws["B7"] = "Delivery", "10 calendar days"
    ws["A8"], ws["B8"] = "Payment", "30 days after accepted delivery and invoice"
    wb.save(HERE / "07_Ambiguous_Product_Quotation.xlsx")
    expect("07_Ambiguous_Product_Quotation.xlsx", status="needs_clarification", supplier_id="SUP-01",
           expected_flags=["product_ambiguity"])


# ---------------------------------------------------------------- 08 Over budget (GST-inclusive price)
def over_budget():
    wb = Workbook()
    ws = wb.active
    ws.title = "Quotation"
    ws.merge_cells("A1:F1")
    ws["A1"] = "Sahyadri Electrical Traders · Quotation SET/2026/118"
    ws["A1"].font = TITLE
    ws["A2"], ws["B2"] = "Supplier", "Sahyadri Electrical Traders"
    ws["A3"], ws["B3"] = "Quotation No", "SET/2026/118"
    for col, text in enumerate(["Description of goods", "Qty", "Unit", "Rate incl. GST (₹)", "GST rate", "Total incl. GST (₹)"], 1):
        ws.cell(row=5, column=col, value=text)
    style_header(ws, 5, 1, 6)
    for col, value in enumerate(["Copper FRLS wire 4 sq mm", 100, "m", 180, 0.18, "=B6*D6"], 1):
        ws.cell(row=6, column=col, value=value)
    ws["E6"].number_format = PCT
    ws["E8"], ws["F8"] = "Grand total", "=F6"
    ws["A10"], ws["B10"] = "Delivery", "7 calendar days"
    ws["A11"], ws["B11"] = "Payment", "30 days after accepted delivery and invoice"
    ws["A12"], ws["B12"] = "Validity", "60 days"
    widths(ws, {"A": 30, "B": 8, "C": 6, "D": 18, "E": 10, "F": 20})
    wb.save(HERE / "08_Over_Budget_Quotation.xlsx")
    expect("08_Over_Budget_Quotation.xlsx", status="held", supplier_id="SUP-02", delivery_days=7, payment_days=30,
           lines=[{"sku": "CBL-4-FRLS", "quantity": 100, "unit_price_inr": 180, "gst_pct": 18, "price_includes_gst": True}],
           **totals([(100, 180, 18, True)]), stated_total_inr=18000, expected_flags=["budget_ceiling"])


# ---------------------------------------------------------------- 09 Multi item, two GST rates, freight and discount
def multi_item():
    wb = Workbook()
    ws = wb.active
    ws.title = "BOQ"
    ws["A1"] = "Deccan Copper Works — Bill of quantities quotation"
    ws["A1"].font = TITLE
    ws["A2"], ws["B2"] = "Quotation No", "Q-DECCAN-009"
    ws["A3"], ws["B3"] = "Supplier ID", "SUP-01"
    ws.merge_cells("D5:F5")
    ws["D5"] = "Pricing (INR, excl. GST)"
    headers = ["Sr No", "Item description", "Qty", "Unit", "Unit rate", "GST %", "Taxable value", "GST amount", "Line total"]
    for col, text in enumerate(headers, 1):
        ws.cell(row=6, column=col, value=text)
    style_header(ws, 5, 4, 6)
    style_header(ws, 6, 1, 9)
    lines = [(1, "4 sq mm FRLS copper wire", 100, "m", 112, 0.18), (2, "Copper crimp lug 4 sq mm", 50, "pcs", 40, 0.18),
             (3, "LED batten light 18 W", 20, "pcs", 390, 0.12)]
    for offset, (number, text, qty, unit, rate, gst) in enumerate(lines):
        r = 7 + offset
        for col, value in enumerate([number, text, qty, unit, rate, gst, f"=C{r}*E{r}", f"=ROUND(G{r}*F{r},2)", f"=G{r}+H{r}"], 1):
            ws.cell(row=r, column=col, value=value)
        ws.cell(row=r, column=6).number_format = PCT
    box(ws, range(7, 10), 1, 9)
    ws["F11"], ws["G11"] = "Sub total (taxable)", "=SUM(G7:G9)"
    ws["F12"], ws["G12"] = "Trade discount 5% before GST", "=-ROUND(G11*5%,2)"
    ws["F13"], ws["G13"] = "Freight (GST 18% extra)", 500
    charges = [{"kind": "discount_percent", "description": "Trade discount", "amount_inr": None, "percent": 5, "gst_pct": None,
                "includes_gst": None, "before_gst": True},
               {"kind": "freight", "description": "Freight", "amount_inr": 500, "percent": None, "gst_pct": 18,
                "includes_gst": False, "before_gst": None}]
    expected = totals([(100, 112, 18, False), (50, 40, 18, False), (20, 390, 12, False)], charges)
    ws["F14"], ws["G14"] = "Grand total incl. GST (₹)", expected["gross_paise"] / 100
    ws["A16"] = "Terms"
    ws["A16"].font = BOLD
    ws["A17"], ws["B17"] = "Delivery", "10 calendar days from PO"
    ws["A18"], ws["B18"] = "Payment", "30 days after accepted delivery and invoice"
    ws["A19"], ws["B19"] = "GST", "All unit rates are exclusive of GST"
    widths(ws, {"A": 12, "B": 30, "C": 7, "D": 6, "E": 11, "F": 30, "G": 14, "H": 12, "I": 12})
    wb.save(HERE / "09_Multi_Item_Quotation.xlsx")
    expect("09_Multi_Item_Quotation.xlsx", status="computed", supplier_id="SUP-01", no_ceiling=True,
           stated_total_inr=expected["gross_paise"] / 100,
           tender_items=[{"sku": "CBL-4-FRLS", "quantity": 100}, {"sku": "LUG-4", "quantity": 50}, {"sku": "LED-18", "quantity": 20}],
           lines=[{"sku": "CBL-4-FRLS", "quantity": 100, "unit_price_inr": 112, "gst_pct": 18, "price_includes_gst": False},
                  {"sku": "LUG-4", "quantity": 50, "unit_price_inr": 40, "gst_pct": 18, "price_includes_gst": False},
                  {"sku": "LED-18", "quantity": 20, "unit_price_inr": 390, "gst_pct": 12, "price_includes_gst": False}],
           **totals([(100, 112, 18, False), (50, 40, 18, False), (20, 390, 12, False)], charges), charges=charges,
           lines_only=totals([(100, 112, 18, False), (50, 40, 18, False), (20, 390, 12, False)]))


# ---------------------------------------------------------------- 10 Missing commercial terms
def missing_terms():
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws["A1"], ws["B1"] = "Vendor", "Deccan Copper Works"
    ws["A2"], ws["B2"] = "Quote #", "Q-DECCAN-010"
    for col, text in enumerate(["Product", "Quantity", "Unit", "Unit price (excl. GST) ₹", "GST %", "Line total ₹"], 1):
        ws.cell(row=4, column=col, value=text)
    style_header(ws, 4, 1, 6)
    for col, value in enumerate(["4 sq mm FRLS copper wire", 100, "m", 112, 18, 13216], 1):
        ws.cell(row=5, column=col, value=value)
    ws["E7"], ws["F7"] = "Total incl. GST", 13216
    wb.save(HERE / "10_Missing_Commercial_Terms.xlsx")
    expect("10_Missing_Commercial_Terms.xlsx", status="needs_clarification", supplier_id="SUP-01",
           expected_flags=["missing_delivery_days", "missing_payment_days"], **totals([(100, 112, 18, False)]))


def legacy_and_csv():
    import xlwt
    book = xlwt.Workbook()
    sheet = book.add_sheet("Quotation")
    rows = [["Deccan Copper Works"], ["Quotation No", "Q-DECCAN-001"], ["Supplier ID", "SUP-01"], [],
            ["Item Description", "Qty", "Unit", "Rate excl. GST (Rs)", "GST %", "Line Total (Rs)"],
            ["4 sq mm FRLS copper wire", 100, "m", 112, 18, 13216], [],
            ["", "", "", "", "Grand Total incl. GST", 13216], [],
            ["Delivery period", "10 calendar days from PO"], ["Payment terms", "30 days after accepted delivery and invoice"],
            ["Bid validity", "90 days"]]
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            sheet.write(r, c, value)
    sheet.write_merge(12, 12, 0, 3, "Freight included")
    book.save(str(HERE / "11_Deccan_Quotation_legacy.xls"))
    with (HERE / "12_Deccan_Quotation.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerows([["Supplier", "Deccan Copper Works"], ["Quotation No", "Q-DECCAN-001"], ["Supplier ID", "SUP-01"], [],
                          ["Item Description", "Qty", "Unit", "Rate excl. GST (Rs)", "GST %", "Line Total (Rs)"],
                          ["4 sq mm FRLS copper wire", "100", "m", "112.00", "18%", "13,216.00"], [],
                          ["Grand Total incl. GST", "", "", "", "", "13,216.00"],
                          ["Delivery period", "10 calendar days from PO"], ["Payment terms", "30 days after accepted delivery and invoice"],
                          ["Bid validity", "90 days"], ["Freight", "Included"]])
    (WHATSAPP / "13_Deccan_WhatsApp.txt").write_text(
        "Deccan Copper Works, quote Q-DECCAN-001 for BT-LAB-2026-001. 100 metre 4 sq mm FRLS copper wire, Rs 112 per metre "
        "excluding 18% GST. Total Rs 13,216 including GST and freight. Delivery in 10 calendar days from PO, payment 30 days "
        "after accepted delivery and invoice. No advance.\n", encoding="utf-8")
    (WHATSAPP / "14_Narmada_WhatsApp.txt").write_text(
        "Narmada Budget Materials, quote Q-NARMADA-001. 100 m 4 sq mm ordinary PVC copper wire, non-FRLS. Rate Rs 85/m plus "
        "18% GST, gross Rs 10,030. Delivery 25 calendar days from PO, payment 30 days after accepted delivery and invoice. "
        "Freight included.\n", encoding="utf-8")
    for name in ("11_Deccan_Quotation_legacy.xls", "12_Deccan_Quotation.csv", "13_Deccan_WhatsApp.txt"):
        expect(name, **{key: value for key, value in EXPECTED["01_Deccan_Quotation.xlsx"].items() if key != "formulas"})
    EXPECTED["13_Deccan_WhatsApp.txt"].pop("validity_days")  # the message states no bid validity
    EXPECTED["14_Narmada_WhatsApp.txt"] = {**EXPECTED["02_Narmada_Quotation.xlsx"]}
    EXPECTED["14_Narmada_WhatsApp.txt"].pop("formulas", None)


if __name__ == "__main__":
    deccan(); narmada(); konkan(); konkan(revised=True); messy(); incorrect_total(); ambiguous(); over_budget(); multi_item()
    missing_terms(); legacy_and_csv()
    (EXPECTED_DIR / "excel_quotations.expected.json").write_text(json.dumps(EXPECTED, indent=1, ensure_ascii=False), encoding="utf-8")
    print("\n".join(sorted(EXPECTED)))
