"""Print the conversations stored by run_agent_conversations.py. Usage: show_conversations.py file.json [scenario]"""
import json
import sys
from pathlib import Path

data = json.loads((Path(__file__).resolve().parent / sys.argv[1]).read_text(encoding="utf-8"))
only = sys.argv[2] if len(sys.argv) > 2 else None
for result in data["results"]:
    if only and only not in result["scenario"] and only not in result["model"]:
        continue
    print(f"== {result['scenario']} · {result['model']} · checks {result['checks']} · errors {result['errors']}")
    for turn in result["turns"]:
        print(f"  S: {turn['supplier']}")
        print(f"  B: {turn['buyer']}")
        print(f"     [{turn['action']} | pending {turn['pending']} | {turn['latency_ms']} ms | calls {turn['model_calls']}"
              f" | repair {turn['repair']} | fallback {turn['fallback']} | issues {turn['issues']}]")
