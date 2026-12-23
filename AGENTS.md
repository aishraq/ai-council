# AI Council: notes for coding agents

AI Council is a local web app for ideation with GPT and Claude in one conversation. It drives the `codex` and `claude` command-line programs, using the user's existing subscriptions, instead of calling model APIs. `README.md` explains what it does and how to use it. `docs/MAINTENANCE.md` describes exactly what the app expects from each CLI.

## Layout

The backend is in `backend/` (Python, FastAPI, SQLite). Everything specific to the two CLIs lives in `backend/src/council/providers.py`. The frontend is in `frontend/` (Vite, React, Tailwind, shadcn, assistant-ui).

## Running and testing

Use the `./council` script at the repo root. `./council` serves the app on http://127.0.0.1:8787, `./council dev` runs it with live reload, `./council test` runs the offline backend tests and the frontend type-check, and `./council check` runs a live health check of the two CLIs. Run `./council test` after any change. The tests use fake CLIs in `backend/tests/fakes/` and cost nothing.

## When a CLI update breaks something

If `./council check` fails, or replies error with "output format may have changed", follow `docs/MAINTENANCE.md`. Its ground rules are binding. In particular, never weaken the protections that keep the models away from the user's files, shell and API billing, even if that would make a check pass.

## Protections not to weaken

The models must never be able to read or change files or run commands. Every CLI call gets an environment with API keys removed, runs from an empty temporary directory, and gets either no tools or only web search and page fetching. Codex always runs with `--sandbox read-only`, with every non-web feature switched off through `--disable`, with `--no-subagents`, and with each MCP server from the user's Codex config switched off by name. The read-only sandbox alone still lets a shell command or an MCP server read any file. Changes to `child_env`, `claude_command` or `codex_command` in `providers.py` that loosen any of this need the user's explicit approval.
