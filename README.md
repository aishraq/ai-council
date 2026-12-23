# AI Council

A personal workspace on your Mac for thinking out loud with GPT and Claude in the same conversation. It looks and feels like ChatGPT. Both models share one transcript, so each sees what the other said and can build on it or argue with it.

It runs both models through the Codex CLI and the Claude Code CLI, using the subscriptions you are already logged in to there. There are no API keys to set up and no per-token charges. Everything is stored locally in SQLite.

It started from [ajfisher/llm-advisors](https://github.com/ajfisher/llm-advisors) (MIT licence), which runs a structured council of CLI-backed models. This project keeps that project's provider wrappers and council prompts and puts a chat interface in front of them.

## Background

I use ChatGPT and Claude side by side when I'm working through an idea. They notice different things, and the second opinion is often where the useful part is. In practice, that meant copying answers between two browser tabs, which loses context and turns the conversation into a relay. I wanted one conversation where both models read the same transcript and could respond to each other directly.

I already pay for both subscriptions, and both companies ship a command-line agent (Codex and Claude Code) that runs on that subscription. AI Council drives those two programs from a local server, so there's no API billing. Because those CLIs are coding agents, a good share of the engineering went into the opposite of their usual job: making sure the models can't touch the machine they run on. They get web access and nothing else. The other main piece is a deep research mode, which neither CLI offers: the app drives a staged research run and checks that the models actually read sources rather than stopping after one search.

It's a personal project, built for macOS and for one person's use. It isn't affiliated with OpenAI or Anthropic. It depends on the output format of two fast-moving CLIs, so an update to either can break it until the integration is repaired; see "When Claude Code or Codex updates" below. Using your subscriptions this way is subject to each provider's terms.

## Getting started

You need macOS, Python 3.11 or newer, and Node 20 or newer. [uv](https://docs.astral.sh/uv/) is used if it is installed, and plain `venv` and `pip` otherwise. You also need a paid Claude plan and a paid ChatGPT plan, because the app runs on those subscriptions.

First, install the two command-line programs and log in to each. Running `claude` once walks you through logging in to Claude Code, and `codex login` does the same for Codex with your ChatGPT account.

```bash
npm install -g @anthropic-ai/claude-code @openai/codex
claude          # log in, then exit
codex login
```

Check that both answer from a terminal. Everything else depends on this step.

```bash
claude -p "hello"
codex exec "hello"
```

Then clone the repository and start the app:

```bash
git clone https://github.com/aishraq/ai-council.git
cd ai-council
./council
```

The first run sets up the Python environment, installs the frontend packages and builds the interface, which takes a minute or two. After that, the script rebuilds the frontend only when its source has changed, starts the server on http://127.0.0.1:8787 and opens it in your browser. Press Ctrl-C to stop. Your conversations are stored in `data/` inside the project folder, which git ignores.

It's worth running the health check once at the start, with `./council check` or the stethoscope button in the app. It confirms that both CLIs answer, that they bill your subscriptions rather than an API key, and that the models can't read or change your files. It uses a few messages' worth of your allowances.

If you keep the project in a folder that iCloud Drive syncs, such as Desktop or Documents, rename the folder to end in `.nosync` so iCloud leaves it alone.

## Running it

`./council` starts the app, as above.

`./council check` runs a live health check of the two CLIs. See "When Claude Code or Codex updates" below.

`./council e2e` runs the browser tests. They drive your installed Google Chrome through the main flows (chatting, modes, attachments, folders, continuing a chat, the health check, narrow windows) against a separate test server with fake CLIs, so they cost nothing and never touch your conversations.

`./council dev` runs the backend alongside the Vite dev server, with live reload, on http://localhost:5173. Use it while changing the code. `./council test` runs the backend tests and type-checks the frontend. Add `--no-open` to any of these if you don't want a browser tab opened.

## Using it

The menu in the message box chooses how the models work together.

**Chat** is the default. The Both / Claude / GPT selector next to the menu chooses who answers, and each model replies in its own labelled bubble. You can also start a message with @claude, @gpt or @both to override the selector for that one message.

**Brainstorm** has the two models take turns for two rounds, each building on what the other has said.

**Debate** has one model argue for and the other against. Each gives an opening statement, a rebuttal and a closing statement.

**Council** has both models answer and then review both answers anonymously, without knowing which one they wrote. A chair then writes the final answer, and is expected to explain any disagreement it resolved. The answers and reviews are shown as collapsed rows you can expand. Later messages only see the chair's synthesis.

**Research** is for questions that need real digging, and it always uses the web. It works in two steps. When you send your question, the lead model replies within a minute or so with a research brief: what it thinks you want to know, the four to eight sub-questions it plans to cover, and which model takes each. Press **Start research** to run it, or reply in Research mode to change the scope, which produces a revised brief. **Discard** drops a brief you don't want.

A run takes about 10 to 25 minutes and uses far more of your subscription allowances than a normal message, so start one deliberately. The two models research the sub-questions in parallel. The app counts each one's searches, page reads and distinct websites, and sends back any sub-question whose research was too thin, up to twice. Then each model checks the other's key claims against the cited sources, and the lead writes a cited report with a section on what is disputed or uncertain. The report ends with a note on method that the app writes from its own counts. The findings and checks behind the report are collapsed rows above it, with their search counts showing while they run. Later messages see only the question and the report. If one model fails partway, the other finishes the run, and the report says no independent check took place.

In the paired modes and Research, the selector picks the lead model instead: who opens the brainstorm, who argues for, who chairs, or who leads the research.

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

This is a tool for thinking, not a coding agent, so neither model can touch your machine. Claude gets no tools at all, or only its two web tools when web search is on. It never gets file or shell tools, and it runs without MCP servers or your personal settings and hooks. Codex runs in its read-only sandbox, with its shell and every other non-web feature switched off, including ChatGPT apps, plugins, hooks, helper agents, and browser and computer use. Every MCP server in your own Codex config is switched off by name before each call, and if the app can't confirm that, it refuses to run GPT at all. This matters because a read-only sandbox blocks writes but would still let a shell command, or a server like a JavaScript runner, read any file. Codex gets live search when web search is on. Both run from an empty temporary folder and keep no session files. The health check tests this by planting a random secret in a file elsewhere on your machine and asking each model to read it back.

One risk remains, and it comes with web access itself. A web page a model reads can contain instructions aimed at the model, and a model that follows them could put parts of your conversation into a web address it opens. The models can't reach your files, so only what you've written or attached is exposed this way. Turn web search off for conversations you wouldn't want to leave your machine.

Both CLIs are also started with every `ANTHROPIC_*`, `OPENAI_*` and `CODEX_API_KEY` environment variable removed. That matters if your shell exports an API key: when `claude -p` finds `ANTHROPIC_API_KEY`, it bills the API instead of your subscription. Removing the key forces both CLIs onto your subscription logins.

## When Claude Code or Codex updates

The app depends on the `claude` and `codex` programs and the exact format of what they print. Both change over time: Claude Code updates itself, and Codex changes whenever you update it. Three safeguards keep a change from quietly breaking things.

The first is that a reply the app can't read is shown as an error, not a blank bubble. The message says the CLI's output format may have changed and points you to the check.

The second is the health check. Run it from the stethoscope button in the app's header, or with `./council check` in a terminal; both run the same thing. It sends each CLI a handful of tiny test messages through the same code the app uses, and confirms eight things: replies come back and can be read, the subscription login is used rather than an API key, the models have no tools with web search off and only web tools with it on, a model asked to create a file cannot, a model asked to read a file from elsewhere on your machine cannot, web search works, images get through, and GPT's model name is found. It takes about 40 seconds and uses a few messages' worth of your subscription. When something fails, the raw output of each failing call is saved under `data/diagnostics/`.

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

[research]                        # deep research; these are the defaults
effort = "high"                   # reasoning effort for research calls, for both models
min_searches = 5                  # a sub-question needs all three of these, summed over its passes,
min_pages = 4                     #   or it is sent back for more depth
min_sites = 3
max_pushes = 2                    # how many times a shallow sub-question is sent back
call_timeout = 900                # seconds before a research call counts as failed
max_parallel_per_model = 2
```

Conversations are stored in `data/council.sqlite3`, which git ignores. Delete that file to start with a clean slate.

## Project layout

The backend is in `backend/`. It is a FastAPI app with SQLite storage and the CLI wrappers, and it streams each turn to the browser as Server-Sent Events. The frontend is in `frontend/`. It is Vite, React, Tailwind and shadcn, with [assistant-ui](https://www.assistant-ui.com) for the chat interface. Everything specific to the two CLIs is in `backend/src/council/providers.py`, and `docs/MAINTENANCE.md` documents exactly what the app expects from each one. `AGENTS.md` orients coding agents working on the project.

The backend tests (`./council test`) and the browser tests (`./council e2e`) run against fake versions of both CLIs in `backend/tests/fakes/`, so they are free and never touch your conversations.

## Licence

MIT. The original llm-advisors copyright notice is kept in `LICENSE`.
