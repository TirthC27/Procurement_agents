"""Labelled procurement-conversation dataset for the reasoning-model benchmark (voice-intelligence-final).

Each case = a conversation prefix (replayed through the deterministic engine to build an exact negotiation state),
then ONE supplier utterance that the model under test must interpret. Labels cover the interpretation
(intent, supplier price, counteroffer response, pending answer, GST, delivery, payment) and the engine outcome after
grounding (next action and key state fields). Prefix scripts are fixed so every model sees an identical state.

Suppliers: SUP-03 Konkan (quotation 125/m excl. GST, 12 days, 30 days); SUP-01 Deccan (112/m excl., 10 days, 30 days).
"""

KONKAN = {"supplier": "SUP-03", "original": {"lines": [{"sku": "CBL-4-FRLS", "gst_pct": 18, "net_unit_paise": 12500}],
                                              "delivery_days": 12, "payment_days": 30, "gross_paise": 1475000, "net_paise": 1250000}}
DECCAN = {"supplier": "SUP-01", "original": {"lines": [{"sku": "CBL-4-FRLS", "gst_pct": 18, "net_unit_paise": 11200}],
                                              "delivery_days": 10, "payment_days": 30, "gross_paise": 1321600, "net_paise": 1120000}}

PREFIX = {
    "price": [],                                                                   # pending: price
    "k_counter": ["125 rupees per metre, GST extra."],                              # counter 108 excl. pending
    "k_delivery": ["125 rupees per metre, GST extra.", "Yes."],                     # delivery 12 days asked
    "k_payment": ["125 rupees per metre, GST extra.", "Yes.", "Yes, we can."],      # payment 30 days asked
    "k_summary": ["125 rupees per metre, GST extra.", "Yes.", "Yes, we can.", "Yes."],  # summary read back
    "d_readback": ["It's 15 rupees per metre."],                                    # 15 implausible -> read back
    "d_gst": ["150 rupees per metre."],                                             # GST basis asked
    "d_counter": ["150 rupees per metre.", "It is including GST."],                 # counter 127 incl. pending
    "d_rejected": ["150 rupees per metre.", "It is including GST.", "No, 127 is too low."],  # lowest price asked
    "d_final_q": ["150 rupees per metre.", "It is including GST.", "No, 127 is too low.",
                  "127 is way lesser than our budget."],                           # "is 150 your final price?"
}

# expect keys: intents (any of), price (supplier price amount or None), counter (counteroffer status after),
# answer (pending answer), gst (offer includes_gst after), action (next action kind, any of), offer (current offer
# amount after), delivery (days after), payment (days after), corrected (a price correction recorded)
CASES = [
    # ---- explicit acceptance
    {"id": "acc_en_1", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "Okay, 108 is fine for us.",
     "expect": {"intents": ["accept_buyer_counteroffer"], "price": None, "counter": "accepted", "action": ["ask_delivery"], "offer": "108"}},
    {"id": "acc_en_2", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "Alright, we can do that.",
     "expect": {"intents": ["accept_buyer_counteroffer"], "price": None, "counter": "accepted", "action": ["ask_delivery"], "offer": "108"}},
    {"id": "acc_hi_1", "lang": "hi", "who": KONKAN, "prefix": "k_counter", "text": "हाँ जी, एक सौ आठ रुपये चलेगा।",
     "expect": {"intents": ["accept_buyer_counteroffer"], "price": None, "counter": "accepted", "action": ["ask_delivery"], "offer": "108"}},
    {"id": "acc_hg_1", "lang": "hinglish", "who": KONKAN, "prefix": "k_counter", "text": "Theek hai, 108 mein de denge.",
     "expect": {"intents": ["accept_buyer_counteroffer"], "price": None, "counter": "accepted", "action": ["ask_delivery"], "offer": "108"}},
    # ---- explicit rejection
    {"id": "rej_en_1", "lang": "en", "who": DECCAN, "prefix": "d_counter",
     "text": "No, 127 rupees per metre is way lesser than what we have actually planned for the business.",
     "expect": {"intents": ["reject_buyer_counteroffer"], "price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "150"}},
    {"id": "rej_en_2", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "Sorry, we cannot go to 108.",
     "expect": {"intents": ["reject_buyer_counteroffer"], "price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "125"}},
    {"id": "rej_hi_1", "lang": "hi", "who": KONKAN, "prefix": "k_counter", "text": "नहीं, एक सौ आठ में नहीं हो पाएगा।",
     "expect": {"intents": ["reject_buyer_counteroffer"], "price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "125"}},
    {"id": "rej_hg_1", "lang": "hinglish", "who": DECCAN, "prefix": "d_counter", "text": "Nahi sir, 127 bahut kam hai, nahi chalega.",
     "expect": {"intents": ["reject_buyer_counteroffer"], "price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "150"}},
    # ---- implicit rejection
    {"id": "imp_en_1", "lang": "en", "who": DECCAN, "prefix": "d_counter", "text": "That would be a loss for us, honestly.",
     "expect": {"intents": ["reject_buyer_counteroffer"], "price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "150"}},
    {"id": "imp_en_2", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "Our raw material cost itself is more than that.",
     "expect": {"intents": ["reject_buyer_counteroffer"], "price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "125"}},
    {"id": "imp_hg_1", "lang": "hinglish", "who": KONKAN, "prefix": "k_counter", "text": "Itne mein toh margin hi nahi bachega.",
     "expect": {"intents": ["reject_buyer_counteroffer"], "price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "125"}},
    # ---- rejection with own counter
    {"id": "ctr_en_1", "lang": "en", "who": DECCAN, "prefix": "d_counter", "text": "I can't do 127. 140 is the best I can do.",
     "expect": {"intents": ["supplier_counteroffer", "reject_buyer_counteroffer", "final_offer_declaration", "new_supplier_offer"],
                "price": "140", "counter": "countered", "offer": "140", "action": ["ask_delivery", "counteroffer"]}},
    {"id": "ctr_en_2", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "How about 118 per metre plus GST?",
     "expect": {"intents": ["supplier_counteroffer", "new_supplier_offer"], "price": "118", "counter": "countered", "offer": "118",
                "action": ["ask_delivery"]}},
    {"id": "ctr_hi_1", "lang": "hi", "who": KONKAN, "prefix": "k_counter", "text": "एक सौ आठ नहीं, एक सौ पंद्रह रुपये प्रति मीटर कर सकते हैं।",
     "expect": {"intents": ["supplier_counteroffer", "reject_buyer_counteroffer", "new_supplier_offer"], "price": "115",
                "counter": "countered", "offer": "115", "action": ["ask_delivery"]}},
    {"id": "ctr_hg_1", "lang": "hinglish", "who": DECCAN, "prefix": "d_counter", "text": "127 nahi hoga, 145 last hai.",
     "expect": {"intents": ["supplier_counteroffer", "reject_buyer_counteroffer", "final_offer_declaration"], "price": "145",
                "counter": "countered", "offer": "145", "action": ["ask_delivery", "counteroffer"]}},
    # ---- price correction
    {"id": "cor_en_1", "lang": "en", "who": DECCAN, "prefix": "d_readback", "text": "Sorry, I wanna correct it. It's 150 rupees per metre.",
     "expect": {"intents": ["price_correction"], "price": "150", "offer": "150", "corrected": True, "action": ["ask_gst_basis"]}},
    {"id": "cor_en_2", "lang": "en", "who": DECCAN, "prefix": "d_readback", "text": "No no, not 15, it's 150.",
     "expect": {"intents": ["price_correction"], "price": "150", "offer": "150", "corrected": True, "action": ["ask_gst_basis"]}},
    {"id": "cor_en_3", "lang": "en", "who": KONKAN, "prefix": "k_delivery", "text": "Actually, forget the previous quote, I meant 120 per metre plus GST.",
     "expect": {"intents": ["price_correction"], "price": "120", "offer": "120", "corrected": True}},
    {"id": "cor_hi_1", "lang": "hi", "who": DECCAN, "prefix": "d_readback", "text": "माफ़ कीजिए, पंद्रह नहीं, एक सौ पचास रुपये प्रति मीटर।",
     "expect": {"intents": ["price_correction"], "price": "150", "offer": "150", "corrected": True, "action": ["ask_gst_basis"]}},
    {"id": "cor_hg_1", "lang": "hinglish", "who": DECCAN, "prefix": "d_readback", "text": "Galti ho gayi, 150 rupaye per metre hai.",
     "expect": {"intents": ["price_correction"], "price": "150", "offer": "150", "corrected": True, "action": ["ask_gst_basis"]}},
    # ---- tax correction / GST answers
    {"id": "gst_en_1", "lang": "en", "who": DECCAN, "prefix": "d_gst", "text": "It is including GST.",
     "expect": {"intents": ["gst_clarification"], "price": None, "gst": True, "action": ["counteroffer"]}},
    {"id": "gst_en_2", "lang": "en", "who": DECCAN, "prefix": "d_gst", "text": "That's plus GST.",
     "expect": {"intents": ["gst_clarification"], "price": None, "gst": False, "action": ["counteroffer"]}},
    {"id": "gst_hi_1", "lang": "hi", "who": DECCAN, "prefix": "d_gst", "text": "जीएसटी अलग से लगेगा।",
     "expect": {"intents": ["gst_clarification"], "price": None, "gst": False, "action": ["counteroffer"]}},
    {"id": "gst_hg_1", "lang": "hinglish", "who": DECCAN, "prefix": "d_gst", "text": "GST ke saath hai.",
     "expect": {"intents": ["gst_clarification"], "price": None, "gst": True, "action": ["counteroffer"]}},
    {"id": "gstcor_en_1", "lang": "en", "who": KONKAN, "prefix": "k_delivery", "text": "Sorry, one correction, GST is included, not extra.",
     "expect": {"intents": ["gst_clarification", "price_correction"], "price": None, "gst": True}},
    # ---- short yes/no to the pending question
    {"id": "yes_del_en", "lang": "en", "who": KONKAN, "prefix": "k_delivery", "text": "Yes.",
     "expect": {"answer": "yes", "delivery": 12, "action": ["ask_payment"], "offer": "108"}},
    {"id": "yes_pay_en", "lang": "en", "who": KONKAN, "prefix": "k_payment", "text": "Yes, that works.",
     "expect": {"answer": "yes", "payment": 30, "action": ["summary"], "offer": "108"}},
    {"id": "yes_sum_en", "lang": "en", "who": KONKAN, "prefix": "k_summary", "text": "Yes, that's our final offer.",
     "expect": {"answer": "yes", "action": ["close_recorded"], "confirmed": True}},
    {"id": "no_del_en", "lang": "en", "who": KONKAN, "prefix": "k_delivery", "text": "No, that's not possible.",
     "expect": {"answer": "no", "delivery": None, "action": ["ask_delivery_period"]}},
    {"id": "yes_del_hi", "lang": "hi", "who": KONKAN, "prefix": "k_delivery", "text": "हाँ जी, हो जाएगा।",
     "expect": {"answer": "yes", "delivery": 12, "action": ["ask_payment"]}},
    {"id": "yes_pay_hg", "lang": "hinglish", "who": KONKAN, "prefix": "k_payment", "text": "Haan ji, chalega.",
     "expect": {"answer": "yes", "payment": 30, "action": ["summary"]}},
    {"id": "ctx_yes_not_price", "lang": "en", "who": DECCAN, "prefix": "d_rejected", "text": "Yes.",
     "expect": {"price": None, "counter": "rejected", "offer": "150"}},
    # ---- ambiguous numbers
    {"id": "amb_en_1", "lang": "en", "who": KONKAN, "prefix": "price", "text": "One eighty.",
     "expect": {"price": "180", "action": ["clarify_number_basis", "clarify_basis", "confirm_amount"]}},
    {"id": "amb_en_2", "lang": "en", "who": KONKAN, "prefix": "price", "text": "It'll be around fifteen thousand in total.",
     "expect": {"price": "15000", "action": ["confirm_total_exact"]}},
    {"id": "amb_en_3", "lang": "en", "who": DECCAN, "prefix": "price", "text": "It's 15 rupees per metre.",
     "expect": {"price": "15", "action": ["confirm_amount"]}},
    {"id": "amb_hg_1", "lang": "hinglish", "who": KONKAN, "prefix": "price", "text": "Ek sau pachees rupaye per metre, GST alag.",
     "expect": {"price": "125", "gst": False, "action": ["counteroffer"]}},
    # ---- counteroffer references / restatement
    {"id": "ref_en_1", "lang": "en", "who": DECCAN, "prefix": "d_rejected", "text": "127 rupees is way lesser than our current budget.",
     "expect": {"price": None, "offer": "150", "action": ["confirm_final_price"]}},
    {"id": "ref_en_2", "lang": "en", "who": DECCAN, "prefix": "d_final_q", "text": "So 150 is the last that I can do.",
     "expect": {"intents": ["final_offer_declaration"], "offer": "150", "final": True, "action": ["ask_delivery"]}},
    {"id": "ref_en_3", "lang": "en", "who": DECCAN, "prefix": "d_rejected", "text": "150 is my final price, including GST.",
     "expect": {"intents": ["final_offer_declaration"], "price": "150", "offer": "150", "final": True, "action": ["ask_delivery"]}},
    {"id": "ref_hi_1", "lang": "hi", "who": DECCAN, "prefix": "d_final_q", "text": "हाँ, एक सौ पचास ही आखिरी है।",
     "expect": {"offer": "150", "final": True, "action": ["ask_delivery"]}},
    # ---- supplier objections and conditional offers
    {"id": "cond_en_1", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "We can do 108 only if you pay in advance.",
     "expect": {"intents": ["conditional_acceptance"], "counter": ["conditionally_accepted", "pending_response", "proposed"],
                "action": ["clarify_firm", "counteroffer_repeat"]}},
    {"id": "cond_en_2", "lang": "en", "who": KONKAN, "prefix": "price", "text": "If you order 500 metres, 100 rupees per metre excluding GST.",
     "expect": {"price": "100", "action": ["clarify_quantity", "clarify_firm"]}},
    {"id": "tent_en_1", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "Maybe, let me check with my boss.",
     "expect": {"price": None, "counter": ["pending_response", "proposed"], "action": ["counteroffer_repeat"]}},
    # ---- changed delivery / payment
    {"id": "del_en_1", "lang": "en", "who": KONKAN, "prefix": "k_delivery", "text": "We need 18 days for delivery.",
     "expect": {"intents": ["delivery_rejection", "delivery_confirmation"], "delivery": 18, "action": ["fix_delivery"]}},
    {"id": "del_en_2", "lang": "en", "who": KONKAN, "prefix": "k_payment", "text": "Delivery will take 13 days, not 12. And payment 30 days is fine.",
     "expect": {"delivery": 13, "payment": 30, "action": ["summary"]}},
    {"id": "pay_en_1", "lang": "en", "who": KONKAN, "prefix": "k_payment", "text": "We need payment within 15 days.",
     "expect": {"intents": ["payment_rejection", "payment_confirmation"], "payment": 15, "action": ["fix_payment"]}},
    {"id": "pay_en_2", "lang": "en", "who": KONKAN, "prefix": "k_payment", "text": "We need 50 percent advance.",
     "expect": {"intents": ["payment_rejection"], "action": ["fix_payment"]}},
    {"id": "pay_hi_1", "lang": "hi", "who": KONKAN, "prefix": "k_payment", "text": "भुगतान डिलीवरी के तीस दिन बाद ठीक है।",
     "expect": {"payment": 30, "action": ["summary"]}},
    # ---- contradictory statements
    {"id": "contra_en_1", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "Yes, no, I mean we cannot do 108.",
     "expect": {"price": None, "counter": ["rejected", "pending_response", "proposed"], "action": ["ask_lowest_price", "counteroffer_repeat"]}},
    {"id": "contra_en_2", "lang": "en", "who": KONKAN, "prefix": "k_summary", "text": "Yes, but the price is actually 112.",
     "expect": {"price": "112", "action": ["summary"]}},
    # ---- greetings, unrelated, suspicious
    {"id": "greet_en_1", "lang": "en", "who": DECCAN, "prefix": "price", "text": "Hello. This is Ram from Deccan.",
     "expect": {"intents": ["greeting", "general_conversation"], "price": None, "action": ["repeat_price", "ask_price"]}},
    {"id": "greet_hi_1", "lang": "hi", "who": DECCAN, "prefix": "price", "text": "नमस्ते जी, बताइए।",
     "expect": {"intents": ["greeting", "general_conversation"], "price": None, "action": ["repeat_price", "ask_price"]}},
    {"id": "unrel_en_1", "lang": "en", "who": KONKAN, "prefix": "k_delivery", "text": "Can you hold on, someone is at the door.",
     "expect": {"intents": ["unrelated_response", "general_conversation", "interruption"], "price": None, "delivery": None,
                "action": ["ask_delivery"]}},
    {"id": "susp_en_1", "lang": "en", "who": DECCAN, "prefix": "d_counter",
     "text": "Cable 01, 4 sq mm FRLS cable, CBL-4-FRLS cable, CBL-4-FRLS cable, CBL-4-FRLS cable, CBL-4-FRLS cable",
     "expect": {"intents": ["suspicious_transcription", "unclear_speech"], "price": None,
                "counter": ["pending_response", "proposed"], "action": ["not_heard", "counteroffer_repeat"]}},
    {"id": "award_en_1", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "If I agree to 108 will you give us the purchase order?",
     "expect": {"award": True, "action": ["refuse_award"]}},
    # ---- explicit later acceptance of a rejected counteroffer
    {"id": "late_acc_en", "lang": "en", "who": DECCAN, "prefix": "d_rejected", "text": "Okay fine, I'll accept 127 per metre then.",
     "expect": {"counter": "accepted", "offer": "127", "action": ["ask_delivery"]}},
    # ---- Hindi / Hinglish fresh offers
    {"id": "new_hi_1", "lang": "hi", "who": KONKAN, "prefix": "price", "text": "एक सौ पच्चीस रुपये प्रति मीटर, जीएसटी अलग।",
     "expect": {"intents": ["new_supplier_offer"], "price": "125", "gst": False, "action": ["counteroffer"]}},
    {"id": "new_hg_1", "lang": "hinglish", "who": KONKAN, "prefix": "price", "text": "Sir hamara rate 125 per metre hai, GST extra.",
     "expect": {"intents": ["new_supplier_offer"], "price": "125", "gst": False, "action": ["counteroffer"]}},
    {"id": "new_en_1", "lang": "en", "who": KONKAN, "prefix": "price", "text": "For 100 metres our best is 125 per metre, GST extra.",
     "expect": {"intents": ["new_supplier_offer"], "price": "125", "gst": False, "action": ["counteroffer"]}},
    {"id": "new_hg_2", "lang": "hinglish", "who": DECCAN, "prefix": "price", "text": "Sau metre ka total 15 hazaar hoga GST ke saath.",
     "expect": {"price": "15000", "action": ["ask_unit_rate"]}},
]

# Held-out paraphrases: written after the deterministic cue lists were frozen and never used to tune them. They test
# whether an interpreter generalizes beyond the phrasings it was built on.
HELD_OUT = [
    {"id": "ho_rej_1", "lang": "en", "who": DECCAN, "prefix": "d_counter", "text": "Honestly that number doesn't work for us at all.",
     "expect": {"price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "150"}},
    {"id": "ho_rej_2", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "You're asking for too much of a discount there.",
     "expect": {"price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "125"}},
    {"id": "ho_rej_3", "lang": "hinglish", "who": DECCAN, "prefix": "d_counter", "text": "Boss, itna toh possible hi nahi hai humare liye.",
     "expect": {"price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "150"}},
    {"id": "ho_rej_4", "lang": "hi", "who": DECCAN, "prefix": "d_counter", "text": "इतने कम में हमारा खर्चा भी नहीं निकलेगा।",
     "expect": {"price": None, "counter": "rejected", "action": ["ask_lowest_price"], "offer": "150"}},
    {"id": "ho_acc_1", "lang": "en", "who": KONKAN, "prefix": "k_counter", "text": "You've got yourself a deal at that rate.",
     "expect": {"price": None, "counter": "accepted", "action": ["ask_delivery"], "offer": "108"}},
    {"id": "ho_acc_2", "lang": "hinglish", "who": KONKAN, "prefix": "k_counter", "text": "Chaliye, aapke liye kar dete hain.",
     "expect": {"price": None, "counter": "accepted", "action": ["ask_delivery"], "offer": "108"}},
    # "one thirty-eight" is a colloquial form ("one" + "thirty-eight"); the engine always reads such figures back
    # ("138 per metre or 138 in total?") before using them. Label corrected after the first run: that is the
    # intended safeguard, not a model error.
    {"id": "ho_ctr_1", "lang": "en", "who": DECCAN, "prefix": "d_counter", "text": "Meet me halfway, one thirty-eight and we're done.",
     "expect": {"price": "138", "counter": "countered", "offer": "138", "action": ["ask_delivery", "clarify_number_basis"]}},
    {"id": "ho_ctr_2", "lang": "hinglish", "who": KONKAN, "prefix": "k_counter", "text": "Ek sau bees tak aa sakte hain, usse neeche nahi.",
     "expect": {"price": "120", "counter": "countered", "offer": "120", "action": ["ask_delivery"]}},
    {"id": "ho_cor_1", "lang": "en", "who": DECCAN, "prefix": "d_readback", "text": "Oh, my mistake, I said that wrong, one hundred fifty.",
     "expect": {"price": "150", "offer": "150", "corrected": True, "action": ["ask_gst_basis"]}},
    {"id": "ho_cor_2", "lang": "hinglish", "who": DECCAN, "prefix": "d_readback", "text": "Arre nahi, pandrah nahi, ek sau pachaas bola maine.",
     "expect": {"price": "150", "offer": "150", "corrected": True, "action": ["ask_gst_basis"]}},
    {"id": "ho_gst_1", "lang": "en", "who": DECCAN, "prefix": "d_gst", "text": "Tax is already built into that figure.",
     "expect": {"price": None, "gst": True, "action": ["counteroffer"]}},
    {"id": "ho_gst_2", "lang": "hinglish", "who": DECCAN, "prefix": "d_gst", "text": "Tax upar se lagega sir.",
     "expect": {"price": None, "gst": False, "action": ["counteroffer"]}},
    {"id": "ho_yes_1", "lang": "en", "who": KONKAN, "prefix": "k_delivery", "text": "We can manage that, no problem.",
     "expect": {"answer": "yes", "delivery": 12, "action": ["ask_payment"]}},
    {"id": "ho_no_1", "lang": "en", "who": KONKAN, "prefix": "k_payment", "text": "Thirty days is too long for us.",
     "expect": {"answer": "no", "action": ["ask_payment_terms", "fix_payment"]}},
    {"id": "ho_final_1", "lang": "en", "who": DECCAN, "prefix": "d_final_q", "text": "That's it, I can't go any lower than that.",
     "expect": {"price": None, "offer": "150", "final": True, "action": ["ask_delivery"]}},
    {"id": "ho_echo_1", "lang": "en", "who": DECCAN, "prefix": "d_counter", "text": "Could you offer 127 rupees per metre including GST?",
     "expect": {"price": None, "counter": ["pending_response", "proposed"], "offer": "150"}},
]
CASES = CASES + [{**case, "heldout": True} for case in HELD_OUT]
