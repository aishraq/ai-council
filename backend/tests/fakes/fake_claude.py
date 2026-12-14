#!/usr/bin/env python3
"""Stands in for `claude -p --output-format stream-json`. Behaviour is driven by the prompt text."""
import json
import sys
import time

# The prompt arrives as one stream-json user message: image blocks, then the text.
raw = sys.stdin.read()
try:
    blocks = json.loads(raw.splitlines()[0])["message"]["content"]
    full = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    image_count = sum(1 for b in blocks if b.get("type") == "image")
except (ValueError, KeyError, IndexError):
    full, image_count = raw, 0
# Only the latest user message decides behaviour; earlier turns are history.
prompt = full.rsplit("[User]\n", 1)[-1]


def out(obj):
    print(json.dumps(obj), flush=True)


out({"type": "system", "subtype": "init", "model": "claude-fake-1", "tools": []})
if "CRASH" in prompt:
    print("fake claude crashed", file=sys.stderr)
    sys.exit(2)
if "FAIL" in prompt:
    out({"type": "result", "is_error": True, "result": "fake claude failure"})
    sys.exit(1)

tools = sys.argv[sys.argv.index("--tools") + 1] if "--tools" in sys.argv else ""
if "SEARCH" in prompt and "WebSearch" in tools:
    # Narrate, search, then answer: only the last message is the reply.
    out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                            "delta": {"type": "text_delta", "text": "Let me look that up."}}})
    out({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "Let me look that up."},
        {"type": "tool_use", "name": "WebSearch", "input": {"query": "fake query"}}]}})
    out({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "WebFetch", "input": {"url": "https://example.com/a", "prompt": "x"}}]}})
    out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                            "delta": {"type": "text_delta", "text": "Found it [source](https://example.com/a)."}}})
    out({"type": "result", "is_error": False, "result": "Found it [source](https://example.com/a)."})
    sys.exit(0)

if "REPORT" in prompt:
    report = f"images={image_count} attachments={full.count('<attachment ')}"
    out({"type": "result", "is_error": False, "result": report})
    sys.exit(0)

chunks = ["Hello ", "from ", "fake ", "Claude."]
if "SLOW" in prompt:
    chunks = [f"chunk{i} " for i in range(50)]
for chunk in chunks:
    out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                            "delta": {"type": "text_delta", "text": chunk}}})
    if "SLOW" in prompt:
        time.sleep(0.2)
out({"type": "result", "is_error": False, "result": "".join(chunks), "usage": {"output_tokens": 4}})
