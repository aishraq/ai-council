"""Prompt construction: shared transcript plus per-speaker system prompt."""

from __future__ import annotations

from typing import Any, Dict, List

NAMES = {"user": "User", "claude": "Claude", "gpt": "GPT"}


def other_speaker(speaker: str) -> str:
    return "gpt" if speaker == "claude" else "claude"


def system_prompt(speaker: str, mode: str) -> str:
    me, other = NAMES[speaker], NAMES[other_speaker(speaker)]
    base = (
        f"You are {me}. You are taking part in a shared ideation conversation with one human user "
        f"and another AI model, {other}. Everyone sees the same transcript, in which each turn is "
        "labelled with its speaker. You may agree with, build on or disagree with what the other "
        "model said, and you should refer to it by name when you do.\n\n"
        "This is a thinking conversation, not a coding task. You have no tools and cannot read files, "
        "browse or run commands, so do not offer to. Write in Markdown. Do not start your reply with "
        "your own name or a speaker label."
    )
    if mode == "independent":
        base += (
            f"\n\n{other} may be answering the same message at the same time, and you will not see "
            "its reply to this message. Give your own answer."
        )
    return base


def render_transcript(history: List[Dict[str, Any]]) -> str:
    """Render finished messages as a labelled transcript. Failed and empty replies are left out."""
    blocks: List[str] = []
    for msg in history:
        content = (msg.get("content") or "").strip()
        if not content or msg.get("status") in ("error", "streaming"):
            continue
        name = NAMES.get(msg["author"], msg["author"])
        if msg.get("label"):
            name = f"{name} ({msg['label']})"
        if msg.get("status") == "stopped":
            content += "\n\n[reply was stopped before it finished]"
        blocks.append(f"[{name}]\n{content}")
    return "\n\n".join(blocks)


def build_prompt(history: List[Dict[str, Any]], speaker: str) -> str:
    transcript = render_transcript(history)
    return (
        f"<transcript>\n{transcript}\n</transcript>\n\n"
        f"Reply to the user's latest message as {NAMES[speaker]}."
    )
