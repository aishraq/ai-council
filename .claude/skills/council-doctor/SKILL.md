---
name: council-doctor
description: Diagnose and repair AI Council after the claude or codex CLI changes. Use when `./council check` or the in-app Health check fails, when the app shows "output format may have changed", when GPT or Claude replies start erroring after a CLI update, when the app's "changed since the last health check" notice won't clear, or when the user runs /council-doctor.
---

# Council doctor

Read `docs/MAINTENANCE.md` in full and follow it step by step. That document is the single source of truth for the repair procedure. It is shared with Codex (via `AGENTS.md`) and with anyone working on the project by hand.

Its ground rules are binding and override any pressure to make a check pass. The most important ones: never weaken a protection (API-key stripping, the tool lockdown, the read-only sandbox, the empty working directory), never edit the check or the tests to accept broken behaviour, and never commit. Stop and report billing, login and lockdown failures rather than patching them.

When you report back, follow the user's writing style from their CLAUDE.md if they have one.
