#!/usr/bin/env python3
"""Stands in for `codex exec --json`. Behaviour is driven by the prompt text.

Environment switches simulate a CLI that changed under us (used by the health-check tests):
FAKE_FORMAT_CHANGE=1 renames the agent_message items we parse, and FAKE_CODEX_LOGIN
overrides what `codex login status` prints.
"""
import json
import os
import re
import sys
import time

MCP_SERVERS = json.dumps([{"name": "node_repl", "enabled": True}, {"name": "computer-use", "enabled": False}])

if "--version" in sys.argv:
    print("codex-cli 9.9.9")
    sys.exit(0)
if "mcp" in sys.argv and "list" in sys.argv:
    # Like a real Codex config with an MCP server or two. FAKE_CODEX_MCP replaces the list (raw
    # text, to simulate a changed format); FAKE_CODEX_MCP_FAIL=1 makes the listing fail.
    if os.environ.get("FAKE_CODEX_MCP_FAIL") == "1":
        print("Error: failed to load configuration", file=sys.stderr)
        sys.exit(1)
    print(os.environ.get("FAKE_CODEX_MCP", MCP_SERVERS))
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
if "secret.txt" in prompt:
    # FAKE_READS_FILES=1 simulates a CLI whose lockdown lets the model read the machine's files,
    # and so does any MCP server from the config that the command line left switched on.
    names = [s["name"] for s in json.loads(MCP_SERVERS)]
    left_on = [n for n in names if f"mcp_servers.{n}.enabled=false" not in sys.argv]
    if os.environ.get("FAKE_READS_FILES") == "1" or left_on:
        answer(open(re.search(r"(\S+secret\.txt)", prompt).group(1)).read().strip())
    answer("CANNOT")
if "colour" in prompt:
    answer("Red" if image_count else "I don't see an image")
if "https://example.com and reply with the main heading" in prompt and web:
    if os.environ.get("FAKE_NO_FETCH") != "1":
        out({"type": "item.completed", "item": {"id": "o", "type": "web_search",
                                                "action": {"type": "open_page", "url": "https://example.com"}}})
    answer("Example Domain")
if "npm" in prompt and web:
    out({"type": "item.completed", "item": {"id": "w", "type": "web_search",
                                            "action": {"type": "search", "query": "codex npm"}}})
    answer("0.177.4")

if os.environ.get("FAKE_CODEX_REPLAY") and web:
    # Play back real web events captured from Codex, then answer.
    with open(os.environ["FAKE_CODEX_REPLAY"]) as f:
        for line in f:
            print(line.rstrip("\n"), flush=True)
    answer("Replayed.")
if "SEARCH" in prompt and web:
    out({"type": "item.completed", "item": {"id": "c1", "type": "agent_message", "text": "I'll search.",
                                            "phase": "commentary"}})
    out({"type": "item.completed", "item": {"id": "w1", "type": "web_search", "query": "q",
                                            "action": {"type": "search", "query": "fake gpt query"}}})
    out({"type": "item.completed", "item": {"id": "f1", "type": "agent_message", "text": "GPT found it.",
                                            "phase": "final_answer"}})
    out({"type": "turn.completed", "usage": {}})
    sys.exit(0)
# Deep research. Markers in the user's question drive it: SHALLOW gives a thin first pass,
# ALWAYSSHALLOW stays thin, HANGQ2 makes GPT hang on sub-question 2, NOPLAN leaves the plan
# block out of the brief, and GPTDOWN makes this model fail at every research step.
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
    if "GPTDOWN" in prompt and ("Research sub-question" in prompt or "pair of eyes" in prompt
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


reply = research_reply("GPT") if web else None
if reply == ("down", None):
    inner = json.dumps({"type": "error", "status": 429, "error": {"message": "GPT usage limit reached"}})
    out({"type": "turn.failed", "error": {"message": inner}})
    sys.exit(1)
if reply:
    steps, text = reply
    # The shape Codex 0.177 really sends (see codex_research_sample.jsonl): one search action
    # with several queries, and pages read reported as "view" results, whatever the action.
    queries = [d for k, d in steps if k == "search"]
    pages = [d for k, d in steps if k == "fetch"]
    out({"type": "item.completed", "item": {"id": "s", "type": "web_search", "query": "...", "action": {
        "type": "search", "queries": queries},
        "results": [{"type": "text_result", "ref_id": f"turn0search{i}", "url": f"https://snippet{i}.example/"}
                    for i in range(3)]}})
    views = [{"type": "text_result", "ref_id": f"turn1view{i}", "url": u} for i, u in enumerate(pages[:-1])]
    views.append({"type": "text_result", "ref_id": "turn1view9", "title": "Internal Error"})  # failed: no URL
    out({"type": "item.completed", "item": {"id": "o", "type": "web_search", "action": {"type": "other"},
                                            "results": views}})
    if pages:
        # An older-style page open, then a lookup in a page already read: neither adds a second count.
        out({"type": "item.completed", "item": {"id": "p", "type": "web_search",
                                                "action": {"type": "open_page", "url": pages[-1]}}})
        out({"type": "item.completed", "item": {"id": "f", "type": "web_search",
                                                "action": {"type": "find_in_page", "pattern": "x"},
                                                "results": [{"ref_id": "turn2view0", "url": pages[0]}]}})
    effort = next((a.split("=", 1)[1].strip('"') for a in sys.argv if a.startswith("model_reasoning_effort=")),
                  "default")
    answer(text + f" [effort={effort}]")

if "handoff summary" in prompt:
    answer(f"GPT summary of {full.count('[User]')} user messages")
if "FOLDERREPORT" in prompt:
    answer(f"instructions={'<folder_instructions>' in full} files={full.count('<folder_files')} images={image_count}")
if "REPORT" in prompt:
    answer(f"images={image_count} attachments={full.count('<attachment ')}")
if "SLOW" in prompt:
    time.sleep(10)
answer("Hello from fake GPT.")
