#!/usr/bin/env python3
"""Stands in for `claude -p --output-format stream-json`. Behaviour is driven by the prompt text."""
import json
import sys
import time

# Only the latest user message decides behaviour; earlier turns are history.
prompt = sys.stdin.read().rsplit("[User]\n", 1)[-1]


def out(obj):
    print(json.dumps(obj), flush=True)


out({"type": "system", "subtype": "init", "model": "claude-fake-1", "tools": []})
if "CRASH" in prompt:
    print("fake claude crashed", file=sys.stderr)
    sys.exit(2)
if "FAIL" in prompt:
    out({"type": "result", "is_error": True, "result": "fake claude failure"})
    sys.exit(1)

chunks = ["Hello ", "from ", "fake ", "Claude."]
if "SLOW" in prompt:
    chunks = [f"chunk{i} " for i in range(50)]
for chunk in chunks:
    out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                            "delta": {"type": "text_delta", "text": chunk}}})
    if "SLOW" in prompt:
        time.sleep(0.2)
out({"type": "result", "is_error": False, "result": "".join(chunks), "usage": {"output_tokens": 4}})
