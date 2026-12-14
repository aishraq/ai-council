# AI Council

A personal workspace on your Mac for thinking out loud with GPT and Claude in the same conversation. It looks and feels like ChatGPT. Both models share one transcript, so each sees what the other said and can build on it or argue with it.

It runs both models through the Codex CLI and the Claude Code CLI, using the subscriptions you are already logged in to there. There are no API keys to set up and no per-token charges. Everything is stored locally in SQLite.

It started from [ajfisher/llm-advisors](https://github.com/ajfisher/llm-advisors) (MIT licence), which runs a structured council of CLI-backed models. This project keeps that project's provider wrappers and council prompts and puts a chat interface in front of them.

## Requirements

You need macOS, Python 3.11 or newer, and Node 20 or newer. [uv](https://docs.astral.sh/uv/) is used if it is installed, and plain `venv` and `pip` otherwise.

The `codex` and `claude` commands must be on your PATH and already logged in to your ChatGPT and Claude accounts. Check that `codex exec "hello"` and `claude -p "hello"` both work from a terminal before you start.

## Running it

```bash
./council
```

The first run sets up the Python environment and installs the frontend packages. After that, the script rebuilds the frontend whenever its source has changed, starts the server on http://127.0.0.1:8787 and opens it in your browser. Press Ctrl-C to stop.

`./council dev` runs the backend alongside the Vite dev server, with live reload, on http://localhost:5173. Use it while changing the code. `./council test` runs the backend tests and type-checks the frontend. Add `--no-open` to any of these if you don't want a browser tab opened.

## Using it

The menu in the message box chooses how the models work together.

**Chat** is the default. The Both / Claude / GPT selector next to the menu chooses who answers, and each model replies in its own labelled bubble. You can also start a message with @claude, @gpt or @both to override the selector for that one message.

**Brainstorm** has the two models take turns for two rounds, each building on what the other has said.

**Debate** has one model argue for and the other against. Each gives an opening statement, a rebuttal and a closing statement.

**Council** has both models answer and then review both answers anonymously, without knowing which one they wrote. A chair then writes the final answer, and is expected to explain any disagreement it resolved. The answers and reviews are shown as collapsed rows you can expand. Later messages only see the chair's synthesis.

In the three paired modes the selector picks the lead model instead: who opens the brainstorm, who argues for, or who chairs.

Every reply can be copied. Replies in the most recent turn can be regenerated: in Chat mode the button reruns just that model's reply, and in the other modes it reruns the whole turn. The stop button halts a reply and keeps whatever text had arrived. Closing or reloading the tab does not stop a reply. Open the conversation again and it carries on streaming.

Claude streams its reply as it is written. Codex sends each GPT reply only once it is complete, so GPT shows "thinking…" and then the whole reply appears at once.

## Read-only by design

This is a tool for thinking, not a coding agent, so both models run with no ability to touch your machine. Claude runs with every built-in tool and MCP server turned off and without your personal settings or hooks. Codex runs in its read-only sandbox with MCP servers turned off. Both run from an empty temporary folder and keep no session files.

Both CLIs are also started with every `ANTHROPIC_*`, `OPENAI_*` and `CODEX_API_KEY` environment variable removed. That matters if your shell exports an API key: when `claude -p` finds `ANTHROPIC_API_KEY`, it bills the API instead of your subscription. Removing the key forces both CLIs onto your subscription logins.

## Configuration

Nothing needs configuring. To change the defaults, create `~/.config/ai_council/config.toml`:

```toml
[server]
port = 8787
data_dir = "~/ai-council-data"   # where council.sqlite3 lives; defaults to data/ in this folder

[providers.claude]
model = "opus"                    # any Claude Code model alias or full name
effort = "high"                   # optional

[providers.codex]
model = "gpt-6-sol"               # leave unset to use your Codex config's default
effort = "medium"                 # optional, sets model_reasoning_effort
```

Conversations are stored in `data/council.sqlite3`, which git ignores. Delete that file to start with a clean slate.

## Project layout

The backend is in `backend/`. It is a FastAPI app with SQLite storage and the CLI wrappers, and it streams each turn to the browser as Server-Sent Events. The frontend is in `frontend/`. It is Vite, React, Tailwind and shadcn, with [assistant-ui](https://www.assistant-ui.com) for the chat interface. `PRODUCT.md` describes what the app is for, and `SOLUTION_CONTEXT.md` records the engineering decisions, open items and test results.

## Licence

MIT. The original llm-advisors copyright notice is kept in `LICENSE`.
