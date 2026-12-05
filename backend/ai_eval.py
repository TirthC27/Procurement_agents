from functools import partial
import json
import os
import time
from urllib.parse import urljoin

from pymongo import MongoClient

from groq_ai import ai_chat, client, get_attachment_text
from demo_models import ModelFailure
from tender_evidence import policy_passages, tender_evaluation, tender_models, tender_snapshot

mongo_client = MongoClient(os.environ.get("MONGODB_URI"))
db = mongo_client["db"]


def evaluate_indexed_bid(database, submission, bid_text):
    snapshot = tender_snapshot(database, submission["tender_id"])
    trace = []
    models = tender_models(trace.append)
    passages = policy_passages(database, models, snapshot)
    result = {"document_ids": snapshot, "trace": trace, **tender_evaluation(models, passages, bid_text)}
    update = database.submissions.update_one({"_id": submission["_id"], "attachments": submission.get("attachments", [])},
                                             {"$set": {"evaluation.tender_evidence": result}})
    if not update.matched_count:
        raise ValueError("The supplier submission changed during evaluation.")
    return result


def validated_stage_fields(response, stage):
    data = json.loads(response)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object.")
    score = data.get(f"{stage}_score")
    reasoning = data.get(f"{stage}_reasoning")
    if type(score) not in (int, float) or not 0 <= score <= 100:
        raise ValueError("Expected a score between 0 and 100.")
    if not isinstance(reasoning, str) or not reasoning.strip():
        raise ValueError("Expected nonempty evaluation reasoning.")
    known_fields = {
        "elegibility": {"elegibility"},
        "technical": {"technical_sku", "technical_checklist"},
        "financial": {"financial_sku", "financial_checklist", "financial"},
        "legal": {"legal"},
    }
    allowed = known_fields[stage] | {f"{stage}_score", f"{stage}_reasoning"}
    return {f"evaluation.{key}": value for key, value in data.items() if key in allowed}


def evaluate_submission_async(bid_id):
    """Placeholder function for AI evaluation logic"""
    if client is None:
        return

    # Direct connection to DB for async thread

    time.sleep(2)  # Ensure DB write has likely completed
    
    submission = db.submissions.find_one({'bid_id': bid_id})
    if not submission:
        return
    
    tender = db.tenders.find_one({'tender_id': submission['tender_id']})
    
    if not tender:
        print(f"AI EVAL : Tender {submission['tender_id']} not found for bid {bid_id}")
        return


    # Simulate evaluation process
    time.sleep(5)  # Simulate time-consuming evaluation

    server_url = os.getenv("SERVER_URL", "")
    attachments = [urljoin(server_url, attachment["url"]) for attachment in submission.get("attachments", [])]
    bid_text = get_attachment_text(attachments)
    evaluate = partial(ai_chat, attachment_text=bid_text)
    if tender.get("intelligence_documents"):
        try:
            evaluate_indexed_bid(db, submission, bid_text)
        except (ValueError, ModelFailure) as error:
            db.submissions.update_one({"_id": submission["_id"]}, {
                "$set": {"evaluation.tender_evidence": {"coverage": "unavailable", "needs_review": True, "error": str(error)}}
            })
    
    
    # elegibility agent
    if not 'elegibility_reasoning' in submission.get('evaluation', {}):
        resp = evaluate(
            """You will be provided with:
1. A complete bid document.
2. A requirement schema defining evaluation criteria and structure.

Your task:
* Read and interpret the bid document thoroughly and precisely.
* For each eligibility requirement, determine if it is met (true) or not met (false).
* Calculate an Elegibility Score (0–100) based on compliance with eligibility requirements.
* Provide concise Elegibility Reasoning (2–3 lines) explaining the score.

Output constraints:
* Generate output only in the exact JSON format provided.
* Do not alter structure.
* Output must be valid provided JSON only.

The bid document and requirements will be provided in the next message.

json output format (strictly follow this) -
{
"elegibility": [true, false, true],
    "elegibility_score": 85,
    "elegibility_reasoning": "The bidder has over 5 years of experience and holds ISO 9001 certification but has only supplied to 2 large corporations in the last 2 years, which does not meet the requirement of at least 3.",
}
""",
            user_prompt=
                f"elegibility_requirements : {tender['requirements'].get('eligibility', tender['requirements'].get('elegibility', []))}",
            temp=0)
        resp = resp.replace('```json', '').replace('```', '')

        # save evaluation back to submission
        try:
            update_fields = validated_stage_fields(resp, "elegibility")
            db.submissions.update_one(
                {'bid_id': bid_id},
                {'$set': update_fields}
            )
        except Exception as e:
            print(f"Error parsing elegibility JSON for bid {bid_id}: {e}")
        print(f"AI EVAL : Completed elegibility evaluation for bid {bid_id}")

    time.sleep(10)
    # technical agent
    if not 'technical_reasoning' in submission.get('evaluation', {}):
        resp = evaluate(
            """You will be provided with:

    1. A complete bid document.
    2. A requirement schema defining evaluation criteria and structure.

    Your task:

    **Revised and Final Instruction (Incorporating SKU & Checklist Matching)**

    You will be provided with:

    1. A complete bid document.
    2. A requirement schema defining structure, evaluation rules, SKUs, and checklist items.
    3. A query containing all constraints and scoring logic.

    Your responsibilities:

    * Read and interpret the bid document **thoroughly and precisely**.
    * Perform **two independent matches**:

    1. **SKU Matching** – Match bidder-provided SKUs against required SKUs.
    2. **Checklist Matching** – Verify each checklist point against explicit statements in the bid.

    Matching rules:

    * For **each checklist item**:

    * If the requirement is **explicitly fulfilled or agreed** in the bid → mark `true`
    * If **missing, unclear, conditional, or not stated** → mark `false` (default)
    * No assumptions, inference, or benefit of doubt.

    Scoring:

    * Generate a **Technical Score (0–100)** based on:

    * Degree of SKU compliance
    * Degree of checklist compliance
    * Partial matches must reduce the score proportionally
    * Full compliance across SKUs and checklist = 100
    * Any deviation, ambiguity, or omission must reduce the score

    Reasoning:

    * Provide **Technical Reasoning** explaining:

    * Why the score was assigned
    * Why the ranking (if applicable) was given
    * Length: **2–3 lines maximum**
    * Reasoning must be strictly requirement-driven and evidence-based

    Output constraints:

    * Generate output **only in the exact JSON format provided**
    * Do **not** alter structure, keys, order, or nesting
    * Modify **values only**
    * No markdown
    * No explanations outside JSON
    * Output must be **valid JSON only**

    The bid document, schema, checklist, and evaluation rules will be provided in the next message.



    json output format (strictly follow this) - 

    {
    \"technical_sku\": {
            \"Intel Core processors\": [true, false],
            \"SSD Storage\": [true, true],
            \"RAM\": [true, false, true],
            \"Printer Technology\": [false, true]
            },
            \"technical_checklist\": [true, true, false],
            \"technical_score\": 80,
            \"technical_reasoning\": \"Meets most technical specifications but falls short on the processor generation and printer type requirements. Delivery time and installation requirements are met, but the maintenance period is only 1 year instead of the required 2 years.\"
    },
    \"technical_checklist\": [
        true, false, true, true
        ],
    }""",
        user_prompt=f"technical_checklist:{tender['requirements']['technical_checklist']}, technical_sku:{tender['requirements']['technical_sku']}",
        temp=0)
        resp = resp.replace('```json', '').replace('```', '')

        # save evaluation back to submission
        try:
            update_fields = validated_stage_fields(resp, "technical")
            db.submissions.update_one(
                {'bid_id': bid_id},
                {'$set': update_fields}
            )
        except Exception as e:
            print(f"Error parsing evaluation JSON for bid {bid_id}: {e}")

        print(f"AI EVAL : Completed technical evaluation for bid {bid_id}")

    time.sleep(10)
    # financial agent
    if not 'financial_reasoning' in submission.get('evaluation', {}):
        resp = evaluate(
            """You will be provided with:

    1. A complete bid document.
    2. A requirement schema defining evaluation criteria and structure.

    Your task:
    * Read and interpret the bid document thoroughly and precisely.
    * Extract financial details as per the requirement schema.
    * Calculate a Financial Score (0–100) based on compliance with financial requirements.
    * Provide concise Financial Reasoning (2–3 lines) explaining the score.
    
    Output constraints:
    * Generate output only in the exact JSON format provided.
    * Do not alter structure.(but can change items - keys)
    * Output must be valid provided JSON only.
    The bid document and requirements will be provided in the next message.

    json output format (strictly follow this) -
    {
        "financial": {
        "Intel Core processors": {
            "rate_per_unit": 30000,
            "quantity": 50,
            "total_cost": 1500000
        },
        "SSD Storage": {
            "rate_per_unit": 10000,
            "quantity": 50,
            "total_cost": 500000
        },
        "RAM": {
            "rate_per_unit": 16000,
            "quantity": 100,
            "total_cost": 1600000
        },
        "Printer Technology": {
            "rate_per_unit": 50000,
            "quantity": 20,
            "total_cost": 1000000
        },
        "others": {
            "transportation": 50000,
            "installation": 50000,
            "warranty": 100000
        },
        "total_budget": 4800000
        },

        "financial_checklist": [true, true, true],

        "financial_score": 95,
        "financial_reasoning": "The bid amount is within the acceptable range."
    }""",
        user_prompt=f"financial_checklist:{tender['requirements'].get('financial_checklist', [])}    you must extract+calculate Financial pricing and cost based on the given bid submission PDF for the following items - {list(tender['requirements'].get('technical_sku', {}).keys())}",
        temp=0)
        
        resp = resp.replace('```json', '').replace('```', '')

        # save evaluation back to submission
        try:
            update_fields = validated_stage_fields(resp, "financial")
            db.submissions.update_one(
                {'bid_id': bid_id},
                {'$set': update_fields}
            )
        except Exception as e:
            print(f"Error parsing financial evaluation JSON for bid {bid_id}: {e}")

        print(f"AI EVAL : Completed evaluation for bid {bid_id}")

    time.sleep(10)
    # legal agent
    if not 'legal_reasoning' in submission.get('evaluation', {}):
        resp = evaluate(
            """You will be provided with:
1. A complete bid document.
2. A requirement schema defining evaluation criteria and structure.

Your task:
The bid document and requirements will be provided in the next message.


json output format (strictly follow this) -
{
"legal": [true, true],
"legal_score": 100,
"legal_reasoning": "The bidder complies with all local and national regulations and the products are 85% made in India."
}""",
        user_prompt=f"legal_requirements:{tender['requirements'].get('legal', [])}",
        temp=0)
        
        resp = resp.replace('```json', '').replace('```', '')

        # save evaluation back to submission
        try:
            update_fields = validated_stage_fields(resp, "legal")
            db.submissions.update_one(
                {'bid_id': bid_id},
                {'$set': update_fields}
            )
        except Exception as e:
            print(f"Error parsing legal evaluation JSON for bid {bid_id}: {e}")

        print(f"AI EVAL : Completed legal evaluation for bid {bid_id}")
    
    evaluation = db.submissions.find_one({"bid_id": bid_id}).get("evaluation", {})
    scores = [evaluation.get(f"{stage}_score") for stage in ("elegibility", "technical", "financial", "legal")]
    update = {"$unset": {
        "evaluation.verification": "", "evaluation.verification_score": "", "evaluation.verification_reasoning": "",
    }}
    if all(type(score) in (int, float) and 0 <= score <= 100 for score in scores):
        update["$set"] = {"evaluation_score": sum(scores) / len(scores), "evaluation_state": "assessment_complete"}
    else:
        update["$unset"]["evaluation_score"] = ""
        update["$set"] = {"evaluation_state": "assessment_incomplete"}
    db.submissions.update_one({"bid_id": bid_id}, update)


if __name__ == "__main__":
    system_prompt = "You are an AI assistant that processes file attachments and answers questions based on their content."
    user_prompt = " What is this paper related to? What is the title of it? You answer in few words as minimal as possible"
    file_attachments = [
        "https://arxiv.org/pdf/1706.03762",
    ]
    response = ai_chat(system_prompt, user_prompt, file_attachments, temp=0)
    print("AI Response:", response)
