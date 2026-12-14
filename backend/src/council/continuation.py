"""Continue a long conversation in a fresh one, carrying over a summary.

Every message resends the whole conversation, so long chats get slow, use more of the
subscription allowances, and eventually exceed GPT's context window. Continuing starts a
new conversation (same folder) whose first message is a handoff summary of the old one.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .config import Settings
from .exceptions import ProviderError
from .prompts import render_transcript
from .providers import Final, stream_claude, stream_codex

SUMMARY_LABEL = "Summary of earlier chat"

SUMMARY_SYSTEM = (
    "You write handoff summaries so that a conversation between a user and two AI models (Claude and GPT) "
    "can continue in a fresh chat without losing anything that matters. Write in Markdown. You have no tools."
)

SUMMARY_INSTRUCTIONS = """Write a handoff summary of the conversation above, so it can continue in a new chat where this summary is all that carries over.

Keep the specifics: names, numbers, dates, links, decisions and their reasons. Where Claude and GPT disagreed, say who held which position. Include what any attached files contained, as far as it mattered.

Use these sections, leaving out any that would be empty:

**Goal**: what the user is trying to achieve.
**Key facts and context**: what has been established.
**Decisions so far**: what was settled, and why.
**Ideas and options still on the table**
**Where Claude and GPT differed**
**Open questions and next steps**

Be complete but compact: aim for under 600 words unless the conversation genuinely needs more. Do not add advice of your own, and do not start with a preamble."""


def summary_prompt(history: List[Dict[str, Any]]) -> str:
    return f"<transcript>\n{render_transcript(history)}\n</transcript>\n\n{SUMMARY_INSTRUCTIONS}"


async def summarise(history: List[Dict[str, Any]], settings: Settings, cwd: str) -> Tuple[str, str, Optional[str]]:
    """Summarise with Claude (larger context window), falling back to GPT. Returns (text, author, model)."""
    prompt = summary_prompt(history)
    errors = []
    for author, stream in (
        ("claude", lambda: stream_claude(prompt, system=SUMMARY_SYSTEM, cfg=settings.claude, cwd=cwd)),
        ("gpt", lambda: stream_codex(prompt, system=SUMMARY_SYSTEM, cfg=settings.codex, cwd=cwd)),
    ):
        try:
            async for event in stream():
                if isinstance(event, Final):
                    return event.text, author, event.meta.get("model")
        except ProviderError as exc:
            errors.append(str(exc))
    raise ProviderError("summary", "Neither model could write the summary. " + " | ".join(errors))
