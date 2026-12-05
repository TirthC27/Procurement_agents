"""Internally consistent synthetic records used by the competition workflow."""

from pathlib import Path


def product(sku, name, hindi, aliases, unit, reference, family=None, qualifier=None):
    return {
        "sku": sku, "name": name, "hindi": hindi, "aliases": aliases, "unit": unit,
        "reference": reference, "family": family or sku, "qualifier": qualifier,
    }


PRODUCTS = [
    product("CBL-4-FRLS", "Copper FRLS wire 4 sq mm", "कॉपर एफआरएलएस तार 4 वर्ग मिमी",
            ["4 sq mm FRLS copper wire", "chaar sq mm frls copper", "4 mm low smoke copper wire"], "m", 110, "copper-wire", "4"),
    product("CBL-6-FRLS", "Copper FRLS wire 6 sq mm", "कॉपर एफआरएलएस तार 6 वर्ग मिमी",
            ["6 sq mm FRLS copper wire", "chhe sq mm frls copper"], "m", 165, "copper-wire", "6"),
    product("CBL-4-PVC", "Standard PVC insulated copper wire 4 sq mm", "पीवीसी कॉपर तार 4 वर्ग मिमी",
            ["4 sq mm PVC wire", "standard copper 4 mm"], "m", 80, "copper-wire", "4 pvc"),
    product("PPR-20", "PPR potable water pipe 20 mm", "पीपीआर पानी पाइप 20 मिमी",
            ["20 mm PPR pipe", "bees mm ppr"], "m", 58, "ppr-pipe", "20"),
    product("PPR-25", "PPR potable water pipe 25 mm", "पीपीआर पानी पाइप 25 मिमी",
            ["25 mm PPR pipe", "pachis mm ppr"], "m", 82, "ppr-pipe", "25"),
    product("PPE-IS2925", "IS 2925 industrial safety helmet", "आईएस 2925 सुरक्षा हेलमेट",
            ["IS2925 hard hat", "industrial safety cap"], "pc", 320, "helmet", "2925"),
    product("PPE-BUMP", "Light duty bump cap", "हल्की सुरक्षा टोपी",
            ["bump cap", "baseball safety cap"], "pc", 150, "helmet", "bump"),
    product("LED-18", "LED batten light 18 W", "एलईडी बैटन लाइट 18 वाट",
            ["18 watt tube light", "18W LED batten"], "pc", 390, "batten", "18"),
    product("NET-CAT6", "Cat6 solid copper LAN cable", "कैट6 कॉपर लैन केबल",
            ["CAT 6 ethernet cable", "cat six networking wire"], "m", 35),
    product("MCB-32-C", "32 A C-curve double pole MCB", "32 एम्पियर डबल पोल एमसीबी",
            ["32A DP C curve breaker", "battis amp DP MCB"], "pc", 640),
    product("TMT-12", "Fe500D TMT reinforcement bar 12 mm", "एफई500डी सरिया 12 मिमी",
            ["12mm Fe500D sariya", "12 mm TMT Fe500D rebar"], "kg", 65, "rebar", "12"),
    product("TMT-16", "Fe500D TMT reinforcement bar 16 mm", "एफई500डी सरिया 16 मिमी",
            ["16mm Fe500D sariya"], "kg", 68, "rebar", "16"),
]

for prefix, name, hindi, suffix, base in [
    ("GI", "Galvanized steel conduit", "जीआई कंड्यूट", "mm", 72),
    ("CPVC", "CPVC elbow", "सीपीवीसी एल्बो", "mm", 26),
    ("MPCB", "Motor protection breaker", "मोटर सुरक्षा ब्रेकर", "A", 1900),
    ("DB", "Distribution board", "डिस्ट्रिब्यूशन बोर्ड", "way", 1580),
    ("LUG", "Copper crimp lug", "कॉपर क्रिम्प लग", "sq mm", 40),
    ("TRAY", "Perforated cable tray", "परफोरेटेड केबल ट्रे", "mm", 210),
    ("GLOVE", "Electrical insulating gloves class", "विद्युत रोधी दस्ताने श्रेणी", "", 1400),
    ("FAN", "Industrial exhaust fan", "औद्योगिक एग्जॉस्ट फैन", "cm", 1350),
]:
    sizes = {
        "GI": (16, 20, 25, 32, 40, 50, 63, 75, 80, 90, 100),
        "CPVC": (15, 20, 25, 32, 40, 50, 65, 75, 80, 100, 110),
        "MPCB": (1, 2, 4, 6, 10, 16, 20, 25, 32, 40, 63),
        "DB": (4, 6, 8, 10, 12, 16, 18, 20, 24, 32, 36),
        "LUG": (4, 6, 10, 16, 25, 35, 50, 70, 95, 120, 150),
        "TRAY": (50, 75, 100, 150, 200, 250, 300, 450, 500, 600, 750),
        "GLOVE": ("00", "0", "1", "2", "3", "4", "00 long", "0 long", "1 long", "2 long", "3 long"),
        "FAN": (15, 20, 23, 25, 30, 38, 45, 50, 60, 75, 90),
    }[prefix]
    for index, size in enumerate(sizes):
        variant = f"{size} {suffix}".strip()
        sku = f"{prefix}-{str(size).replace(' ', '-')}"
        PRODUCTS.append(product(sku, f"{name} {variant}", f"{hindi} {variant}",
                                [f"{variant} {name}", f"{prefix} {size}"], "pc",
                                base + index * max(4, base // 12), prefix, str(size)))

SUPPLIERS = [
    {"id": f"SUP-{index:02}", "name": name, "language": language,
     "gst_verified": index not in (5, 13), "company_registered": index != 17,
     "gst_band": "27" if index % 2 == 0 else "29", "on_time_pct": on_time, "mock": True}
    for index, (name, language, on_time) in enumerate([
        ("Deccan Copper Works", "en", 97), ("Sahyadri Electrical Traders", "hinglish", 92),
        ("Konkan Industrial Supply", "hi", 86), ("Narmada Budget Materials", "en", 58),
        ("Vindhya Cable Distributors", "en", 78), ("Malabar Safety Mart", "en", 94),
        ("Aravalli Pipes and Fittings", "hi", 95), ("Dakshin Panel Supply", "en", 98),
        ("Indus Metro Components", "hinglish", 91), ("Kaveri Workshop Supply", "en", 88),
        ("Godavari Industrial Stores", "hi", 96), ("Satpura Electrical House", "hi", 77),
        ("Anjaneya Infrastructure Supply", "en", 99), ("Sutlej Site Materials", "hinglish", 66),
        ("Konduit Deccan Agencies", "en", 93), ("Palar Engineering Stores", "en", 79),
        ("Tungabhadra Electrical Works", "hi", 92), ("Western Ghats Trade House", "en", 84),
        ("Nila Technical Suppliers", "en", 95), ("Vidarbha Procurement Co", "hinglish", 89),
    ], start=1)
]

POLICY = {
    "id": "IN-DEMO-2026-01", "currency": "INR", "max_delivery_days": 14,
    "min_payment_days": 15, "min_on_time_pct": 75,
    "price_review_percent": 20, "arithmetic_tolerance_paise": 100,
    "ranking": {"price": 65, "on_time": 20, "delivery": 10, "payment": 5},
}

TENDERS = [
    {"id": f"DEMO-RFQ-{index:02}", "title": title, "items": [
        {"sku": sku, "quantity": quantity}
    ], "policy_id": POLICY["id"], "mandatory_documents": ["quotation"],
     "gst_verification_required": True, "demo": True}
    for index, (title, sku, quantity) in enumerate([
        ("Pune metro depot wiring", "CBL-4-FRLS", 100),
        ("Nagpur pump house water line", "PPR-20", 50),
        ("Kochi depot safety equipment", "PPE-IS2925", 40),
        ("Surat station lighting retrofit", "LED-18", 60),
        ("Nashik operations LAN upgrade", "NET-CAT6", 350),
        ("Mysuru workshop breaker replacement", "MCB-32-C", 24),
        ("Thane platform slab reinforcement", "TMT-12", 800),
        ("Goa station conduit replacement", "GI-20", 120),
        ("Hubballi drain service fittings", "CPVC-25", 60),
        ("Kolhapur service distribution boards", "DB-12", 12),
    ], start=1)
]

PRODUCT_BY_ID = {item["sku"]: item for item in PRODUCTS}
SUPPLIER_BY_ID = {item["id"]: item for item in SUPPLIERS}
TENDER_BY_ID = {item["id"]: item for item in TENDERS}

HISTORY = [
    {"id": f"HIST-{tender_index:02}-{sample:02}", "tender_id": tender["id"],
     "sku": requirement["sku"], "supplier_id": SUPPLIERS[(tender_index + sample - 2) % len(SUPPLIERS)]["id"],
     "quantity": requirement["quantity"],
     "net_unit_paise": PRODUCT_BY_ID[requirement["sku"]]["reference"] * (93 + (sample * 7) % 15),
     "quoted_on": f"2026-{1 + (sample - 1) // 2:02}-{4 + sample:02}",
     "on_time": (sample * 13) % 100 < SUPPLIERS[(tender_index + sample - 2) % len(SUPPLIERS)]["on_time_pct"],
     "demo": True}
    for tender_index, tender in enumerate(TENDERS, start=1)
    for requirement in tender["items"]
    for sample in range(1, 11)
]

QUOTE_PDF = """SYNTHETIC QUOTATION
Quote: DCW-2607
Supplier: Deccan Copper Works
Product: 4 sq mm FRLS copper wire
Quantity: 100 metres
Unit price: INR 112 per metre, excluding GST
GST: 18%
Grand total (including GST): INR 13216
Delivery: 7 days
Payment: Net 30 days
Document: quotation"""

QUOTE_PHOTO = """SYNTHETIC QUOTATION
Quote: KIS-2644
Supplier: Konkan Industrial Supply
Product: Copper FRLS wire 4 sq mm
Quantity: 100 metres
Unit price: INR 147.50 per metre, including GST
GST: 18%
Grand total (including GST): INR 14750
Delivery: 10 days
Payment: Net 30 days
Document: quotation"""

QUOTE_HINGLISH = """Namaste, Sahyadri Electrical Traders ka quotation SET-2618.
Item: frlss koppar taar char sqmm. Quantity 100 meter.
Rate INR 106 per meter GST extra; GST 18%. Kul GST samet INR 12508.
Delivery 9 din mein, payment net 30 din. Document: quotation."""

QUOTE_HINDI = """कोटेशन NB-2601। आपूर्तिकर्ता: Narmada Budget Materials।
उत्पाद: कॉपर एफआरएलएस तार 4 वर्ग मिमी। मात्रा: 100 मीटर।
दर: 85 रुपये प्रति मीटर, जीएसटी अलग। जीएसटी 18 प्रतिशत।
जीएसटी सहित कुल: 10030 रुपये। डिलीवरी 20 दिन। भुगतान 30 दिन।
दस्तावेज़: कोटेशन।"""

SCENARIOS = [
    {"id": "pdf", "name": "PDF quotation analysis", "tender": "DEMO-RFQ-01",
     "description": "Extract a PDF quote, check the offer and prepare a purchase order for approval.",
     "inputs": [{"format": "pdf", "asset": "deccan.pdf", "language": "en"}]},
    {"id": "hinglish", "name": "Hinglish catalogue matching", "tender": "DEMO-RFQ-01",
     "description": "Match a misspelled informal product name to the approved catalogue item.",
     "inputs": [{"format": "text", "text": QUOTE_HINGLISH, "language": "hinglish"}]},
    {"id": "comparison", "name": "Compare three supplier quotes", "tender": "DEMO-RFQ-01",
     "description": "Compare a PDF, a scan and a Hindi message, including the cheapest supplier’s deadline violation.",
     "inputs": [{"format": "pdf", "asset": "deccan.pdf", "language": "en"},
                {"format": "image", "asset": "konkan.png", "language": "en"},
                {"format": "text", "text": QUOTE_HINDI, "language": "hi"}]},
    {"id": "clarification", "name": "Ambiguous pipe diameter", "tender": "DEMO-RFQ-02",
     "description": "Ask for the pipe size when a supplier omits the distinguishing specification.",
     "inputs": [{"format": "text", "language": "hi", "text": (
         "कोटेशन APF-2603। आपूर्तिकर्ता: Aravalli Pipes and Fittings।\n"
         "उत्पाद: पीपीआर पानी पाइप। मात्रा: 50 मीटर। दर: 61 रुपये प्रति मीटर जीएसटी अलग।\n"
         "जीएसटी 18 प्रतिशत। जीएसटी सहित कुल 3599 रुपये। डिलीवरी 5 दिन। भुगतान 30 दिन। दस्तावेज़: कोटेशन।")} ]},
    {"id": "hold", "name": "Mandatory compliance hold", "tender": "DEMO-RFQ-01",
     "description": "Hold a valid low quote when the mock GST register does not verify the supplier.",
     "inputs": [{"format": "text", "language": "en", "text": (
         "Quote VCD-2609\nSupplier: Vindhya Cable Distributors\nProduct: 4 sq mm FRLS copper wire\n"
         "Quantity: 100 metres\nUnit price: INR 103 per metre excluding GST\nGST: 18%\n"
         "Grand total including GST: INR 12154\nDelivery: 6 days\nPayment: Net 30 days\nDocument: quotation")}]},
]
SCENARIO_BY_ID = {item["id"]: item for item in SCENARIOS}
ASSETS = Path(__file__).with_name("demo_assets")

MATCH_CASES = [
    ("4 sq mm FRLS copper wire", "CBL-4-FRLS"),
    ("frlss koppar taar char sqmm", "CBL-4-FRLS"),
    ("कॉपर एफआरएलएस तार 6 वर्ग मिमी", "CBL-6-FRLS"),
    ("4 sq mm polyvinyl chloride insulated copper wire", "CBL-4-PVC"),
    ("bees mm ppr", "PPR-20"), ("पानी के लिए पीपीआर पाइप 25 मिमी", "PPR-25"),
    ("PPR potable water pipe", None), ("cotton canvas tarpaulin", None),
    ("IS2925 hard hat", "PPE-IS2925"), ("basball safety cap light duty", "PPE-BUMP"),
    ("18 watt led tube batten", "LED-18"), ("cat six networking wire", "NET-CAT6"),
    ("battis amp DP MCB", "MCB-32-C"), ("Fe500D 16mm sariya", "TMT-16"),
    ("Copper FRLS wire", None), ("black granite countertop slab", None),
]
