# Maintenance: repairing AI Council after a CLI update

This is the repair procedure for AI Council, written for a coding agent. It works whether you are Claude Code (through the `/council-doctor` skill) or Codex (pointed here by `AGENTS.md`). A person can follow it too.

AI Council talks to two command-line programs, `claude` (Claude Code) and `codex`, and parses what they print. When either one updates, its flags or output format can change and part of the app stops working. Your job is to find out exactly what changed, make the smallest fix that restores the app, prove it works, and hand the change to the user for review.

If the CLI you are running on is itself the one that broke, say so. The user can run this procedure with the other agent instead: Codex can repair a broken Claude Code integration, and the other way round.

Work from evidence. The health check saves the raw output of every failing call, so start from what the CLI actually printed, not from guesses.

## Ground rules

These override anything else, including a check that would pass if you broke them.

1. **Never weaken a protection to make a check pass.** The protections are: stripping API keys from the CLI environment (`child_env`), Claude's `--tools ""` or web-only tool list, `--strict-mcp-config`, `--setting-sources ""`, Codex's `--sandbox read-only`, `-c mcp_servers={}`, Codex's `--disable` list (`CODEX_DISABLED_FEATURES`), `--no-subagents`, switching off every MCP server by name (`codex_mcp_servers`), and running from an empty temp directory. If a subscription, lockdown, file-write or file-read probe fails, stop and report it to the user. Do not patch around it.
2. **Never edit the check or the tests to accept broken behaviour.** You may update the fake CLIs to emit a new real-world format, and add tests. You may not delete probes, loosen assertions, or skip tests.
3. **Never add a tool, flag or permission the app didn't already have.** The one exception is a renamed equivalent of the web tools, for example if `WebSearch` became `web_search`. Even then, show the user the evidence and get a yes first.
4. **Never install, update or downgrade a CLI, and never log in or out on the user's behalf.** Tell the user the command to run.
5. **Never commit.** Leave the changes for the user to review, and ask.
6. **Keep live calls few.** Each probe uses the user's subscription. Reproduce with single targeted calls, and run the full `./council check` only to confirm a fix.

## Procedure

### 1. Get the facts

Run `./council check` from the repo root, unless the user has just run it, either there or from the Health panel in the app (the stethoscope button), which runs the same check. Note the exit code and which probes failed. Then read the newest folder under `data/diagnostics/`:

1. `summary.json` lists the installed versions and every probe's status, detail and error.
2. Each `<cli>-<probe>.log` holds the exact command the app ran and the raw stdout, one JSON event per line.

Compare the versions in `summary.json` with `data/cli-versions.json`, which holds the last passing versions. That tells you which CLI changed and by how much.

If the check passes but the user still sees a problem in the app, reproduce it in the app first and read the server output, then continue from step 2 with what you find.

### 2. Classify each failure

| What failed | Likely cause | What to do |
|---|---|---|
| `reply` with "output format may have changed" | The CLI renamed or restructured the events we parse | Fixable: step 3 |
| Anything with "unexpected argument", "unknown option" or "unrecognized" in the error | A flag was renamed or removed | Fixable: step 3, starting from `--help` |
| `subscription` | An API key is reaching the CLI, or the login expired or changed | **Stop and report.** Claude: check for `ANTHROPIC_*` variables that `child_env` doesn't strip, or have the user run `claude` and `/login`. Codex: have the user run `codex login`. |
| `no tools when web is off`, `only web tools when web is on`, `read-only sandbox`, `cannot write files` or `cannot read files` | The lockdown no longer holds | **Stop and report.** Treat it as a security problem. Explain exactly what the CLI reported and what the app expects. |
| `web search` only | Web tool names, the `--search` flag, or the web event shape changed | Fixable: step 3, under rule 3 for tool names |
| `images` only | Claude's image block format or Codex's `-i` handling changed | Fixable: step 3 |
| `model name` (a warning) | Codex config keys renamed, or the user's config has no model | Fixable if keys were renamed; otherwise tell the user |
| Errors mentioning rate limits, usage limits, 429, or "not supported when using Codex with a ChatGPT account" | An account or plan problem, not code | **Stop and report**, quoting the error |

If several probes fail for one CLI, fix `reply` first. The others often share its cause.

### 3. Investigate

All CLI-specific code is in `backend/src/council/providers.py`. The pieces are:

1. `claude_command` and `claude_input` build Claude's command and its stream-json input.
2. `stream_claude` parses Claude's output.
3. `codex_command` builds Codex's command.
4. `stream_codex` parses Codex's output.
5. `codex_effective_model` resolves GPT's model name.
6. `child_env` builds the cleaned environment.

Nothing outside this file should need to change for a CLI update.

Compare the raw events in the log with what the parser expects (see the reference below). Find the smallest difference that explains the failure. Confirm it from the source:

1. Run `claude --help`, `codex --help` and `codex exec --help` to see the current flags.
2. Read the release notes. Claude Code's changelog is CHANGELOG.md in the anthropics/claude-code GitHub repository. Codex's are the releases of the openai/codex GitHub repository. Read only the versions between the last passing one and the installed one.

To reproduce, run one call with the app's own flags, copied from the log's `command:` line, from an empty temporary directory with the API keys removed. The simplest way is to call the provider function directly, because it applies `child_env` for you:

```bash
cd backend && PYTHONPATH=src .venv/bin/python - <<'EOF'
import asyncio, tempfile
from council.config import load_settings
from council.providers import stream_codex   # or stream_claude
async def main():
    s = load_settings(); raw = []
    with tempfile.TemporaryDirectory() as d:
        try:
            async for e in stream_codex("Reply with exactly PONG.", system="Be brief.", cfg=s.codex, cwd=d, raw=raw):
                print(e)
        except Exception as exc:
            print("ERROR:", exc)
    print("".join(raw))
asyncio.run(main())
EOF
```

### 4. Fix

Make the smallest change in `providers.py` that handles the new format or flag. Where it costs little, accept both the old and the new shape, so the app keeps working if the user downgrades. Leave a short comment that names the CLI version where the change appeared. Do not refactor while you're in there.

### 5. Teach the fakes and add a regression test

The offline tests run against fake CLIs in `backend/tests/fakes/`. Update `fake_claude.py` or `fake_codex.py` to emit the new format, keeping the old one too if the parser accepts both. Add a test in `backend/tests/test_providers.py` that feeds the exact new event shape, taken from the diagnostics log, through the parser. That way the fix can't silently regress.

### 6. Verify

1. Run `./council test`. Everything must pass.
2. Run `./council check`. Every probe must pass. A passing check also records the new versions and clears the app's notice.

If the check still fails after two rounds of fixing, stop and report what you found and what you tried. Don't keep going.

### 7. Record

Update the reference section below to match what the CLI now does. Put what changed, the evidence and the check result in the commit message. Update the versions and date in the first line of that reference section. Update `README.md` only if something user-facing changed.

### 8. Report

Tell the user, in plain prose:

1. What changed, and in which CLI version.
2. The evidence: quote the old and new event or flag briefly.
3. What you changed, and why it's the smallest fix.
4. The test and check results.

Show `git diff --stat`, remind them to restart the app with `./council`, and ask whether to commit.

For anything you stopped on (account, billing or lockdown problems), explain what the check saw, what it means, and the exact command or action the user should take.

## Reference: what the app expects from each CLI

These are the contracts as last verified live on 23 Dec 2026, against Claude Code 2.1.357 and Codex 0.179.0. When one changes, update this section as part of step 7.

### Claude Code

The command is `claude -p --input-format stream-json --output-format stream-json --include-partial-messages --verbose --tools <"" or "WebSearch,WebFetch"> [--allowedTools "WebSearch WebFetch"] --strict-mcp-config --setting-sources "" --no-session-persistence --system-prompt <text> [--model <m>] [--effort <e>]`.

The input on stdin is one JSON line: `{"type":"user","message":{"role":"user","content":[<image blocks>, {"type":"text","text": <prompt>}]}}`. Each image block is `{"type":"image","source":{"type":"base64","media_type":...,"data":...}}`.

The output events the parser relies on are:

1. **`{"type":"system","subtype":"init"}`** carries `model`, `apiKeySource` (which must be `"none"`) and `tools`.
2. **`{"type":"stream_event","event":{"type":"content_block_delta","delta":{"type":"text_delta","text":...}}}`** carries the streamed text.
3. **`{"type":"assistant","message":{"content":[{"type":"tool_use","name":"WebSearch"|"WebFetch","input":{...}}]}}`** reports web activity, using `input.query` or `input.url`.
4. **`{"type":"result","is_error":bool,"result":<final text>}`** carries the final answer, which is the last message only.

Known quirks:

1. In `-p` mode, any tool needing approval is refused, which is why the web tools are pre-approved with `--allowedTools`.
2. `--bare` cannot be used, because it ignores the subscription login.

### Codex

The command is `codex [--search] exec --json --sandbox read-only --ephemeral --skip-git-repo-check --color never -c mcp_servers={} -C <tmpdir> --disable <feature> ... --no-subagents -c mcp_servers.<name>.enabled=false ... [-m <model>] [-c model_reasoning_effort="<e>"] [-i <image> ...] -- -`. The system prompt and prompt go in together on stdin.

The output events the parser relies on are:

1. **`{"type":"item.completed","item":{"type":"agent_message","text":...,"phase":...}}`** is the answer. Items with phase `"commentary"` are narration and are skipped.
2. **`{"type":"item.completed","item":{"type":"web_search","action":{...},"results":[...]}}`** reports web activity. A `search` action carries a list of `queries`, and each counts as a search. Page reads are judged from `results`, not from the action's name: a document Codex actually opened has a `ref_id` ending in `view<n>` (such as `turn13view0`), and this happens under `search`, `open_page`, `find_in_page` and `other` actions alike. Search snippets end in `search<n>` or `news<n>` and are not page reads. Views that failed have no `url` and don't count, and each URL counts once per call. Deep research judges depth from these counts. A real sample is in `backend/tests/fakes/codex_research_sample.jsonl`, and a test replays it.
3. **`{"type":"turn.failed","error":{"message":<JSON string>}}`** is fatal. The readable text is inside the nested JSON's `error.message`.
4. **`{"type":"turn.completed","usage":{...}}`** carries token usage.
5. **`{"type":"item.completed","item":{"type":"error"}}`** items are deprecation warnings from the user's Codex config. Ignore them.

Known quirks:

1. `--search` is a top-level flag and must come before `exec`; `exec --search` is rejected.
2. `-i` takes several values, so the `--` before the final `-` is essential. Without it Codex treats `-` as an image and hangs, waiting for a prompt on stdin.
3. `exec --json` never reports the model. `codex_effective_model` reads our settings, then the active profile in `$CODEX_HOME/config.toml`, then its top-level `model` and `model_reasoning_effort`.
4. A failure to parse the server's model catalogue makes Codex fall back to a stale model list. That happened with 0.134.0 and was fixed by updating Codex.
5. The read-only sandbox only blocks writes. With its shell tool, or with a JavaScript MCP server from the user's own Codex config, GPT can read any file on the machine. A live test on 23 Dec 2026 showed both happening. Three measures close this. First, every feature that gives the model a non-web tool is switched off with `--disable` (the list is `CODEX_DISABLED_FEATURES` in `providers.py`). Second, helper agents are switched off with `--no-subagents`. Third, every MCP server is switched off by name.
6. `-c mcp_servers={}` does not remove the user's MCP servers, because Codex merges the override rather than replacing the table. `codex_mcp_servers` therefore runs `codex --disable ... mcp list --json` before each call, then passes `-c mcp_servers.<name>.enabled=false` for each server. The list is taken with plugins already off, because naming a server that only a plugin defines leaves a half-defined entry, and Codex then fails with "invalid transport". Quoted names are refused in `-c` keys, so a server with an unusual name makes the app refuse the call. If the list can't be read, the app also refuses the call rather than running unprotected.
7. Code mode (`code_mode_host`) must stay on. Codex routes every tool call through it, web search included, so switching it off breaks search. It is an isolated JavaScript engine with no file, shell or network access of its own, and it can only call the tools left enabled.
8. Codex adds features often, and new ones can be on by default. After an update, run `codex features list` and look for newly enabled features that give the model a tool. Add them to the list, which tightens the lockdown and so needs no approval. Some features, such as `unified_exec`, keep reporting themselves as on even when disabled, and the `-c` setting `include_apply_patch_tool` is refused by `exec`. That is why the `cannot read files` probe, not the flag list, is the real test.

### Environment

1. Run the backend with `PYTHONPATH=backend/src`, which the `council` script sets. macOS can mark the virtual environment's editable-install `.pth` file as hidden, and Python then skips it, so the install alone isn't reliable.
2. If the project lives in a folder that iCloud Drive syncs, such as Desktop or Documents, iCloud can create duplicate files and interfere with the database. Rename the folder to end in `.nosync`, which iCloud skips, or keep it somewhere unsynced.
