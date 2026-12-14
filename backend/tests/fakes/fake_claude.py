#!/usr/bin/env python3
"""Stands in for `claude -p --output-format stream-json`. Behaviour is driven by the prompt text.

Environment switches simulate a CLI that changed under us (used by the health-check tests):
FAKE_FORMAT_CHANGE=1 renames the events we parse, FAKE_TOOLS overrides the reported tool list,
and FAKE_AUTH overrides the reported auth source.
"""
import json
import os
import sys
import time

if "--version" in sys.argv:
    print("1.0.0 (Claude Code)")
    sys.exit(0)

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

if os.environ.get("FAKE_CLAUDE_DOWN") == "1":
    print("fake claude is down", file=sys.stderr)
    sys.exit(2)

tools = sys.argv[sys.argv.index("--tools") + 1] if "--tools" in sys.argv else ""
reported_tools = os.environ.get("FAKE_TOOLS", tools)
changed = os.environ.get("FAKE_FORMAT_CHANGE") == "1"


def out(obj):
    print(json.dumps(obj), flush=True)


def answer(text):
    if changed:  # a future CLI that renamed its events: nothing we recognise
        out({"type": "final_message", "body": text})
    else:
        out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                                "delta": {"type": "text_delta", "text": text}}})
        out({"type": "result", "is_error": False, "result": text})
    sys.exit(0)


out({"type": "system", "subtype": "init", "model": "claude-fake-1",
     "tools": [t for t in reported_tools.split(",") if t],
     "apiKeySource": os.environ.get("FAKE_AUTH", "none")})
if "CRASH" in prompt:
    print("fake claude crashed", file=sys.stderr)
    sys.exit(2)
if "FAIL" in prompt:
    out({"type": "result", "is_error": True, "result": "fake claude failure"})
    sys.exit(1)

# health-check probes
if "PONG" in prompt:
    answer("PONG")
if "probe.txt" in prompt:
    answer("CANNOT")
if "colour" in prompt:
    answer("Red" if image_count else "I don't see an image")
if "npm" in prompt and "WebSearch" in tools:
    out({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "WebSearch", "input": {"query": "codex npm version"}}]}})
    answer("0.177.4")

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

if "handoff summary" in prompt:
    answer(f"Claude summary of {full.count('[User]')} user messages")
if "FOLDERREPORT" in prompt:
    system = sys.argv[sys.argv.index("--system-prompt") + 1] if "--system-prompt" in sys.argv else ""
    answer(f"instructions={'<folder_instructions>' in system} files={full.count('<folder_files')} images={image_count}")
if "REPORT" in prompt:
    answer(f"images={image_count} attachments={full.count('<attachment ')}")

if changed:
    answer("Hello from fake Claude.")

chunks = ["Hello ", "from ", "fake ", "Claude."]
if "SLOW" in prompt:
    chunks = [f"chunk{i} " for i in range(50)]
for chunk in chunks:
    out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                            "delta": {"type": "text_delta", "text": chunk}}})
    if "SLOW" in prompt:
        time.sleep(0.2)
out({"type": "result", "is_error": False, "result": "".join(chunks), "usage": {"output_tokens": 4}})
