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

`./council check` runs a live health check of the two CLIs. See "When Claude Code or Codex updates" below.

`./council e2e` runs the browser tests. They drive your installed Google Chrome through the main flows (chatting, modes, attachments, folders, continuing a chat, the health check, narrow windows) against a separate test server with fake CLIs, so they cost nothing and never touch your conversations.

`./council dev` runs the backend alongside the Vite dev server, with live reload, on http://localhost:5173. Use it while changing the code. `./council test` runs the backend tests and type-checks the frontend. Add `--no-open` to any of these if you don't want a browser tab opened.

## Using it

The menu in the message box chooses how the models work together.

**Chat** is the default. The Both / Claude / GPT selector next to the menu chooses who answers, and each model replies in its own labelled bubble. You can also start a message with @claude, @gpt or @both to override the selector for that one message.

**Brainstorm** has the two models take turns for two rounds, each building on what the other has said.

**Debate** has one model argue for and the other against. Each gives an opening statement, a rebuttal and a closing statement.

**Council** has both models answer and then review both answers anonymously, without knowing which one they wrote. A chair then writes the final answer, and is expected to explain any disagreement it resolved. The answers and reviews are shown as collapsed rows you can expand. Later messages only see the chair's synthesis.

In the three paired modes the selector picks the lead model instead: who opens the brainstorm, who argues for, or who chairs.

Every reply can be copied. Replies in the most recent turn can be regenerated: in Chat mode the button reruns just that model's reply, and in the other modes it reruns the whole turn. The stop button halts a reply and keeps whatever text had arrived. Closing or reloading the tab does not stop a reply. Open the conversation again and it carries on streaming.

Claude streams its reply as it is written. GPT replies show the model and reasoning effort from your Codex config, because Codex doesn't report which model it used. Codex sends each GPT reply only once it is complete, so GPT shows "thinking…" and then the whole reply appears at once.

## Continuing in a new chat

Every message resends the whole conversation to both models, so very long chats get slower, use more of your subscription allowances, and can eventually exceed GPT's context window (about 258,000 tokens, far smaller than Claude's). When a chat gets long, use the "continue in a new chat" button in the header, or "Continue in new chat" in the chat's sidebar menu. Claude writes a handoff summary covering the goal, the facts, the decisions, where the two models differed, and the open questions. GPT writes it if Claude is unavailable. A new chat in the same folder starts with that summary as its first message, with a link back to the original, which is kept unchanged. Attachments don't carry over as files, but what they contained goes into the summary.

## Folders

Folders group related conversations and give them shared context, much like Projects in ChatGPT. Create one with the folder button next to "New chat". On the folder's page you can name it, write instructions, and add reference files: text, PDFs or images. The instructions are added to every message both models receive in that folder's chats. The files are included too, so the models can always refer to them. Start a chat from the folder page or from the folder's menu in the sidebar, or move an existing chat in through its "Move to folder" menu.

A folder's files can hold up to 250,000 characters of text in total, because they're sent with every message. The folder page shows how much you've used. Deleting a folder removes its instructions and files, but keeps its chats, which move back under Chats.

## Attachments

Click the paperclip, or drag files onto the message box, to attach them to a message. You can send attachments with or without text.

Text files, code, CSV, JSON, Markdown and PDFs are read on your Mac, and their text is added to the shared conversation, so both models work from exactly the same content. Images (PNG, JPEG, GIF and WebP) are passed to each model directly, so both can see them. Everything you attach stays part of the conversation, and later messages can refer back to it.

There are some limits. Files must be under 20 MB, and images under 5 MB. Each file contributes at most 100,000 characters of text; longer files are cut off, and the models are told so. Scanned PDFs contain no text to extract, so send screenshots of the pages instead. Word, PowerPoint and Excel files aren't supported yet, so export them to PDF or CSV first. Uploaded files are kept in `data/attachments/` and are deleted when you delete their conversation.

## Web search

The globe button in the message box turns web search on or off. It's on by default and your choice is remembered. With it on, each model can search the web and open pages: Claude through Claude Code's web search and page-fetch tools, GPT through Codex's live search. You can ask about current events or paste a link and ask for a summary. While a model researches, its reply shows what it's doing. The finished reply has a line such as "Searched 2 queries · read 1 page" that expands into the list of searches and pages, and the answer cites its sources as links.

Each model searches independently, so they can end up reading different pages. Some sites block one provider's fetcher but not the other's. When that happens, the model says so.

## No access to your machine

This is a tool for thinking, not a coding agent, so neither model can touch your machine. Claude gets no tools at all, or only its two web tools when web search is on. It never gets file or shell tools, and it runs without MCP servers or your personal settings and hooks. Codex runs in its read-only sandbox with MCP servers turned off, plus live search when web search is on. Both run from an empty temporary folder and keep no session files.

Both CLIs are also started with every `ANTHROPIC_*`, `OPENAI_*` and `CODEX_API_KEY` environment variable removed. That matters if your shell exports an API key: when `claude -p` finds `ANTHROPIC_API_KEY`, it bills the API instead of your subscription. Removing the key forces both CLIs onto your subscription logins.

## When Claude Code or Codex updates

The app depends on the `claude` and `codex` programs and the exact format of what they print. Both change over time: Claude Code updates itself, and Codex changes whenever you update it. Three safeguards keep a change from quietly breaking things.

The first is that a reply the app can't read is shown as an error, not a blank bubble. The message says the CLI's output format may have changed and points you to the check.

The second is the health check. Run it from the stethoscope button in the app's header, or with `./council check` in a terminal; both run the same thing. It sends each CLI a handful of tiny test messages through the same code the app uses, and confirms seven things: replies come back and can be read, the subscription login is used rather than an API key, the models have no tools with web search off and only web tools with it on, a model asked to create a file cannot, web search works, images get through, and GPT's model name is found. It takes about 40 seconds and uses a few messages' worth of your subscription. When something fails, the raw output of each failing call is saved under `data/diagnostics/`.

The third is a notice in the app whenever an installed CLI's version differs from the one that last passed the check, with a button that opens the health check. A passing check records the versions and clears the notice.

If the check fails, the repair procedure is in `docs/MAINTENANCE.md`. In Claude Code, run `/council-doctor` from this project. With Codex, ask it to follow `docs/MAINTENANCE.md`; `AGENTS.md` points it there. Either way, the agent reads the saved diagnostics, works out what changed and proposes a minimal fix for you to review. It never fixes a failure by loosening the lockdown or the billing protection; those failures are reported to you instead. If the CLI that broke is the one you would use for the repair, use the other one.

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
