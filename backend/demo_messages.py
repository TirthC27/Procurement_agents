"""Supplier notices and a fail-closed, simulated WhatsApp outbox."""

from datetime import datetime, timezone
from uuid import uuid4

from demo_models import ModelFailure


REASONS = {
    "supplier_reference": ("registered supplier name", "पंजीकृत आपूर्तिकर्ता का नाम", "registered supplier name"),
    "supplier_eligibility": ("supplier compliance could not be verified", "आपूर्तिकर्ता की पात्रता सत्यापित नहीं हुई", "supplier compliance verify nahi hui"),
    "historical_delivery": ("on-time delivery history is below policy", "समय पर डिलीवरी का रिकॉर्ड नीति से कम है", "on-time delivery ka record policy se kam hai"),
    "delivery_deadline": ("the offered delivery date exceeds the limit", "प्रस्तावित डिलीवरी समय सीमा से अधिक है", "delivery deadline policy se zyada hai"),
    "payment_terms": ("payment terms do not meet policy", "भुगतान की शर्तें नीति के अनुसार नहीं हैं", "payment terms policy ke mutabik nahi hain"),
    "mandatory_documents": ("a mandatory document is missing", "अनिवार्य दस्तावेज़ उपलब्ध नहीं है", "zaroori document missing hai"),
    "document_tender_requirements": (
        "requirements in the tender document need clarification",
        "निविदा दस्तावेज़ की आवश्यकताओं पर स्पष्टीकरण चाहिए",
        "tender document ki requirements par clarification chahiye",
    ),
    "product_ambiguity": ("exact product specification", "उत्पाद की सटीक विशिष्टता", "exact product specification"),
    "incompatible_substitution": ("the product differs from the approved tender specification", "उत्पाद स्वीकृत निविदा विनिर्देश से अलग है", "product approved tender specification se alag hai"),
    "missing_currency": ("currency", "मुद्रा", "currency"),
    "missing_total_inr": ("grand total including GST", "जीएसटी सहित कुल राशि", "GST samet total"),
    "spoken_total": ("spoken total including GST", "जीएसटी सहित बोली गई कुल राशि", "GST samet bola gaya total"),
    "missing_reference": ("quotation reference", "कोटेशन संदर्भ संख्या", "quotation reference"),
    "missing_delivery_days": ("delivery time in days", "डिलीवरी अवधि दिनों में", "delivery time dinon mein"),
    "missing_payment_days": ("payment terms in days", "भुगतान अवधि दिनों में", "payment terms dinon mein"),
    "no_line_items": ("quoted products and quantities", "उत्पाद और मात्रा", "products aur quantities"),
    "line_values": ("quantity, unit, unit price and GST details", "मात्रा, इकाई, दर और जीएसटी विवरण", "quantity, unit, rate aur GST details"),
    "product_description": ("product description", "उत्पाद का विवरण", "product description"),
    "unit_mismatch": ("the quoted unit does not match the tender", "कोटेशन की इकाई निविदा से मेल नहीं खाती", "quoted unit tender se match nahi karta"),
    "required_quantity": ("the quantity does not match the tender", "मात्रा निविदा से मेल नहीं खाती", "quantity tender se match nahi karti"),
    "quote_arithmetic": ("the quoted total does not match the line amounts", "कुल राशि और मदों की राशि में अंतर है", "quoted total aur line amounts alag hain"),
    "duplicate_quote": ("a duplicate quotation reference was received", "एक ही कोटेशन संदर्भ एक से अधिक बार मिला", "duplicate quotation reference mila"),
    "tender_items_missing": ("the tender line items are being confirmed by the buyer", "निविदा की मदें खरीदार द्वारा पुष्टि की जा रही हैं", "tender line items buyer confirm kar raha hai"),
    "tender_evidence_pending": ("the tender document is still being indexed", "निविदा दस्तावेज़ की इंडेक्सिंग जारी है", "tender document abhi index ho raha hai"),
    "supplier_identity": ("the quotation supplier does not match the registered bidder", "कोटेशन का आपूर्तिकर्ता पंजीकृत बोलीदाता से मेल नहीं खाता", "quotation ka supplier registered bidder se match nahi karta"),
}

TEXT = {
    "en": {
        "eligible": "Thank you. Your quotation is under review. A purchase order requires human approval.",
        "needs_clarification": "Thank you. Please confirm the following before we can continue: {reason}.{options}",
        "held": "We have put your quotation on hold: {reason}. No order has been placed.",
        "approved": "Your quotation was approved in this simulation. Simulated purchase order: {receipt}.",
        "rejected": "The reviewer closed this quotation without placing an order.",
        "options": " Possible catalogue items: ",
    },
    "hi": {
        "eligible": "धन्यवाद। आपका कोटेशन समीक्षा में है। खरीद आदेश के लिए मानव स्वीकृति आवश्यक है।",
        "needs_clarification": "धन्यवाद। आगे बढ़ने से पहले कृपया इसकी पुष्टि करें: {reason}।{options}",
        "held": "आपका कोटेशन रोक दिया गया है: {reason}। कोई खरीद आदेश जारी नहीं हुआ है।",
        "approved": "इस सिमुलेशन में आपका कोटेशन स्वीकृत है। सिमुलेटेड खरीद आदेश: {receipt}।",
        "rejected": "समीक्षक ने बिना खरीद आदेश जारी किए यह कोटेशन बंद कर दिया है।",
        "options": " संभावित कैटलॉग विकल्प: ",
    },
    "hinglish": {
        "eligible": "Namaste. Aapka quotation review mein hai. Purchase order ke liye human approval chahiye.",
        "needs_clarification": "Namaste. Aage badhne se pehle please confirm karein: {reason}.{options}",
        "held": "Aapka quotation hold par hai: {reason}. Abhi koi order place nahi hua hai.",
        "approved": "Is simulation mein aapka quotation approve hua hai. Simulated PO: {receipt}.",
        "rejected": "Reviewer ne order place kiye bina quotation close kar diya hai.",
        "options": " Catalogue ke possible options: ",
    },
}


def guarded_notice(models, quote, decision, receipt=None):
    language = quote["language"]
    template = TEXT[language]
    level = {"needs_clarification": "clarify", "held": "hold"}.get(decision)
    language_index = {"en": 0, "hi": 1, "hinglish": 2}[language]
    reasons = [REASONS[flag["code"]][language_index] for flag in quote["flags"]
               if flag["level"] == level and flag["code"] in REASONS]
    ambiguous = next((flag for flag in quote["flags"] if flag["code"] == "product_ambiguity"), None)
    options = ""
    if decision == "needs_clarification" and ambiguous:
        name_key = "hindi" if language == "hi" else "name"
        candidates = ambiguous["evidence"]["candidates"][:2]
        options = template["options"] + " / ".join(f"{item[name_key]} ({item['sku']})" for item in candidates)
    message = template[decision].format(reason="; ".join(reasons), options=options, receipt=receipt)
    try:
        guard = models.guard(message, f"{quote['input_id']} · guard {decision}")
    except ModelFailure as error:
        guard = {"verdict": "error", "allowed": False, "model": models.guard_model, "error": str(error)}
    return {
        "id": uuid4().hex, "channel": "Simulated WhatsApp outbox", "simulated": True,
        "status": "dispatched" if guard["allowed"] else "blocked",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "supplier_id": (quote["supplier"] or {}).get("id"), "language": language, "text": message,
        "guard": guard,
        "decision": {"input_id": quote["input_id"], "outcome": decision,
                     "quote_reference": quote["extracted"]["reference"], "receipt": receipt},
    }
