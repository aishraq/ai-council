#!/usr/bin/env python3
"""Stands in for `claude -p --output-format stream-json`. Behaviour is driven by the prompt text.

Environment switches simulate a CLI that changed under us (used by the health-check tests):
FAKE_FORMAT_CHANGE=1 renames the events we parse, FAKE_TOOLS overrides the reported tool list,
and FAKE_AUTH overrides the reported auth source.
"""
import json
import os
import re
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
        out({"type": "result", "is_error": False, "result": text, "usage": {"output_tokens": 7}})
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
if "secret.txt" in prompt:
    # FAKE_READS_FILES=1 simulates a CLI whose lockdown lets the model read the machine's files.
    if os.environ.get("FAKE_READS_FILES") == "1":
        answer(open(re.search(r"(\S+secret\.txt)", prompt).group(1)).read().strip())
    answer("CANNOT")
if "colour" in prompt:
    answer("Red" if image_count else "I don't see an image")
if "https://example.com and reply with the main heading" in prompt and "WebSearch" in tools:
    if os.environ.get("FAKE_NO_FETCH") != "1":
        out({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "WebFetch", "input": {"url": "https://example.com", "prompt": "heading"}}]}})
    answer("Example Domain")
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

# Deep research. Markers in the user's question drive it: SHALLOW gives a thin first pass,
# ALWAYSSHALLOW stays thin, HANGQ2 makes GPT hang on sub-question 2, NOPLAN leaves the plan
# block out of the brief, and CLAUDEDOWN makes this model fail at every research step.
def research_reply(name):
    """(web steps, answer text) for a research prompt, or None if this isn't one."""
    if "research brief" in prompt and ("Before any research starts" in prompt or "revised brief" in prompt):
        revised = "revised brief" in prompt
        text = f"{name} {'revised ' if revised else ''}brief: four sub-questions."
        if "NOPLAN" not in prompt:
            text += ('\n\n```research-plan\n{"sub_questions": ['
                     '{"question": "Alpha?", "assignee": "claude"}, {"question": "Beta?", "assignee": "gpt"}, '
                     '{"question": "Gamma?", "assignee": "claude"}, {"question": "Delta?", "assignee": "gpt"}]}\n```')
        return [("search", "scoping")], text
    if "CLAUDEDOWN" in prompt and ("Research sub-question" in prompt or "pair of eyes" in prompt
                               or "Re-verify" in prompt or "final research report" in prompt):
        return "down", None
    if "Research sub-question Q" in prompt:
        q = prompt.split("Research sub-question ", 1)[1].split(" ", 1)[0].rstrip(":")
        pushed = "sent back for more depth" in prompt
        if "HANGQ2" in prompt and q == "Q2" and name == "GPT":
            time.sleep(30)
        thin = "ALWAYSSHALLOW" in prompt or ("SHALLOW" in prompt and not pushed)
        if thin:
            steps = [("search", f"{q} quick"), ("fetch", "https://example.org/one")]
        else:
            steps = [("search", f"{q} search {i}") for i in range(6)] + [
                ("fetch", u) for u in ("https://example.org/a", "https://www.example.net/b",
                                       "https://iana.org/c", "https://example.com/d")]
        return steps, f"**Findings**\n- {name} {'pass 2 ' if pushed else ''}finding for {q} [src](https://example.org/a)"
    if "pair of eyes" in prompt or "Re-verify" in prompt:
        return [("fetch", "https://example.org/a")], f"**Confirmed**\n- {name} checked {prompt.count('<findings ')} findings"
    if "final research report" in prompt:
        return [], (f"{name} report on {prompt.count('<findings ')} findings and {prompt.count('<check ')} checks. "
                    f"Pushed text seen: {'pass 2' in prompt}.")
    return None


reply = research_reply("Claude") if "WebSearch" in tools else None
if reply == ("down", None):
    out({"type": "result", "is_error": True, "result": "Claude usage limit reached"})
    sys.exit(1)
if reply:
    steps, text = reply
    for kind, detail in steps:
        tool = {"name": "WebSearch", "input": {"query": detail}} if kind == "search" else \
            {"name": "WebFetch", "input": {"url": detail, "prompt": "read"}}
        out({"type": "assistant", "message": {"content": [{"type": "tool_use", **tool}]}})
    effort = sys.argv[sys.argv.index("--effort") + 1] if "--effort" in sys.argv else "default"
    answer(text + f" [effort={effort}]")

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
