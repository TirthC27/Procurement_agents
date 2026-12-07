"""Why do the GLM endpoints return incomplete responses? Tries request variants (thinking off, more tokens, json_object)
on one agent prompt and reports finish reason, latency and whether the output validates. No secrets printed."""
import json
import sys
from pathlib import Path
from time import perf_counter

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(HERE))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")
import negotiation_intelligence as ni  # noqa: E402
import voice_agent as va  # noqa: E402
from demo_models import DemoModels, ModelFailure  # noqa: E402
from run_agent_conversations import KONKAN, new_state  # noqa: E402

models = DemoModels(lambda entry: None)
state = new_state("SUP-03", KONKAN)
system = va.SYSTEM.replace("{language_rule}", va.LANGUAGE_RULE["en"])
user = json.dumps(va.context(state, "Our price is 125 rupees per metre, excluding GST."), ensure_ascii=False, default=str)
schema = {"type": "json_schema", "json_schema": {"name": "agentturn", "strict": True, "schema": va.AgentTurn.model_json_schema()}}
variants = {
    "schema_4k": {"response_format": schema, "max_completion_tokens": 4000},
    "schema_4k_effort_low": {"response_format": schema, "max_completion_tokens": 4000, "reasoning_effort": "low"},
    "schema_4k_effort_none": {"response_format": schema, "max_completion_tokens": 4000, "reasoning_effort": "none"},
    "schema_4k_nothink_kwargs": {"response_format": schema, "max_completion_tokens": 4000, "chat_template_kwargs": {"enable_thinking": False}},
    "schema_4k_thinking_disabled": {"response_format": schema, "max_completion_tokens": 4000, "thinking": {"type": "disabled"}},
    "json_object_4k_nothink": {"response_format": {"type": "json_object"}, "max_completion_tokens": 4000,
                               "chat_template_kwargs": {"enable_thinking": False}, "compact": True},
}
for model in sys.argv[1:] or ["zai-org/GLM-5.4", "zai-org/GLM-5.3-Flash:relay"]:
    for name, extra in variants.items():
        extra = dict(extra)
        compact = extra.pop("compact", False)
        body = {"model": model, "temperature": 0, "messages": [
            {"role": "system", "content": system + (ni.COMPACT_SCHEMA["AgentTurn"] if compact else "")},
            {"role": "user", "content": user}], **extra}
        started = perf_counter()
        try:
            reply, meta = models.post_sie("chat/completions", body)
            choice = reply["choices"][0]
            content = choice["message"].get("content") or ""
            try:
                va.AgentTurn.model_validate_json(ni._strip(content))  # noqa: SLF001
                valid = True
            except Exception:  # noqa: BLE001
                valid = False
            print(model, name, round((perf_counter() - started) * 1000), "ms finish", choice.get("finish_reason"),
                  "valid", valid, "usage", json.dumps(reply.get("usage"))[:160], "| reply:", content[-160:].replace("\n", " "))
        except ModelFailure as error:
            print(model, name, round((perf_counter() - started) * 1000), "ms ERROR", str(error)[:200])
