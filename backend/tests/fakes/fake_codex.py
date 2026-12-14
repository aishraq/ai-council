#!/usr/bin/env python3
"""Stands in for `codex exec --json`. Behaviour is driven by the prompt text."""
import json
import sys
import time

# Only the latest user message decides behaviour; earlier turns are history.
prompt = sys.stdin.read().rsplit("[User]\n", 1)[-1]


def out(obj):
    print(json.dumps(obj), flush=True)


out({"type": "thread.started", "thread_id": "fake"})
out({"type": "item.completed", "item": {"id": "item_0", "type": "error", "message": "deprecated config"}})
out({"type": "turn.started"})
if "FAIL" in prompt:
    inner = json.dumps({"type": "error", "status": 400, "error": {"message": "model not supported"}})
    out({"type": "turn.failed", "error": {"message": inner}})
    sys.exit(1)
if "SEARCH" in prompt and "--search" in sys.argv[1:sys.argv.index("exec")]:
    out({"type": "item.completed", "item": {"id": "c1", "type": "agent_message", "text": "I'll search.",
                                            "phase": "commentary"}})
    out({"type": "item.completed", "item": {"id": "w1", "type": "web_search", "query": "q",
                                            "action": {"type": "search", "query": "fake gpt query"}}})
    out({"type": "item.completed", "item": {"id": "f1", "type": "agent_message", "text": "GPT found it.",
                                            "phase": "final_answer"}})
    out({"type": "turn.completed", "usage": {}})
    sys.exit(0)
if "SLOW" in prompt:
    time.sleep(10)
out({"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": "Hello from fake GPT."}})
out({"type": "turn.completed", "usage": {"output_tokens": 5}})
