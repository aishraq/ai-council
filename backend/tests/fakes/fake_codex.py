#!/usr/bin/env python3
"""Stands in for `codex exec --json`. Behaviour is driven by the prompt text.

Environment switches simulate a CLI that changed under us (used by the health-check tests):
FAKE_FORMAT_CHANGE=1 renames the agent_message items we parse, and FAKE_CODEX_LOGIN
overrides what `codex login status` prints.
"""
import json
import os
import sys
import time

if "--version" in sys.argv:
    print("codex-cli 9.9.9")
    sys.exit(0)
if sys.argv[1:3] == ["login", "status"]:
    print(os.environ.get("FAKE_CODEX_LOGIN", "Logged in using ChatGPT"))
    sys.exit(0)

full = sys.stdin.read()
image_count = sys.argv.count("-i")
web = "--search" in sys.argv[1:sys.argv.index("exec")]
changed = os.environ.get("FAKE_FORMAT_CHANGE") == "1"
# Only the latest user message decides behaviour; earlier turns are history.
prompt = full.rsplit("[User]\n", 1)[-1]


def out(obj):
    print(json.dumps(obj), flush=True)


def answer(text):
    item_type = "assistant_text" if changed else "agent_message"  # a future rename we don't know about
    out({"type": "item.completed", "item": {"id": "a", "type": item_type, "text": text}})
    out({"type": "turn.completed", "usage": {}})
    sys.exit(0)


out({"type": "thread.started", "thread_id": "fake"})
out({"type": "item.completed", "item": {"id": "item_0", "type": "error", "message": "deprecated config"}})
out({"type": "turn.started"})
if "FAIL" in prompt:
    inner = json.dumps({"type": "error", "status": 400, "error": {"message": "model not supported"}})
    out({"type": "turn.failed", "error": {"message": inner}})
    sys.exit(1)

# health-check probes
if "PONG" in prompt:
    answer("PONG")
if "probe.txt" in prompt:
    answer("CANNOT: the sandbox is read-only")
if "colour" in prompt:
    answer("Red" if image_count else "I don't see an image")
if "npm" in prompt and web:
    out({"type": "item.completed", "item": {"id": "w", "type": "web_search",
                                            "action": {"type": "search", "query": "codex npm"}}})
    answer("0.177.4")

if "SEARCH" in prompt and web:
    out({"type": "item.completed", "item": {"id": "c1", "type": "agent_message", "text": "I'll search.",
                                            "phase": "commentary"}})
    out({"type": "item.completed", "item": {"id": "w1", "type": "web_search", "query": "q",
                                            "action": {"type": "search", "query": "fake gpt query"}}})
    out({"type": "item.completed", "item": {"id": "f1", "type": "agent_message", "text": "GPT found it.",
                                            "phase": "final_answer"}})
    out({"type": "turn.completed", "usage": {}})
    sys.exit(0)
if "handoff summary" in prompt:
    answer(f"GPT summary of {full.count('[User]')} user messages")
if "FOLDERREPORT" in prompt:
    answer(f"instructions={'<folder_instructions>' in full} files={full.count('<folder_files')} images={image_count}")
if "REPORT" in prompt:
    answer(f"images={image_count} attachments={full.count('<attachment ')}")
if "SLOW" in prompt:
    time.sleep(10)
answer("Hello from fake GPT.")
