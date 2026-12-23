"""Prompt construction: shared transcript, per-speaker system prompt, and per-mode step instructions.

The council review and chair prompts are adapted from upstream llm-advisors
(anonymised peer review, then a chair synthesis), cut down for two members.
"""

from __future__ import annotations

import random
from typing import Any, Dict, List, Optional

NAMES = {"user": "User", "claude": "Claude", "gpt": "GPT"}


def other_speaker(speaker: str) -> str:
    return "gpt" if speaker == "claude" else "claude"


_BASE = (
    "You are {me}. You are taking part in a shared ideation conversation with one human user "
    "and another AI model, {other}. Everyone sees the same transcript, in which each turn is "
    "labelled with its speaker. You may agree with, build on or disagree with what the other "
    "model said, and you should refer to it by name when you do.\n\n"
    "This is a thinking conversation, not a coding task. {tools} Write in Markdown. Do not start "
    "your reply with your own name or a speaker label."
)

_TOOLS_OFF = "You have no tools and cannot read files, browse or run commands, so do not offer to."
_TOOLS_WEB = (
    "You can search the web and open web pages, and nothing else: you cannot read files or run "
    "commands. Use the web when the question needs current or specific facts, or when the user "
    "gives you a link, rather than answering from memory. Cite the sources you relied on as "
    "Markdown links. Do not narrate your searching; just give the answer."
)

_MODE_NOTES = {
    "independent": (
        "{other} may be answering the same message at the same time, and you will not see its "
        "reply to this message. Give your own answer."
    ),
    "brainstorm": (
        "You and {other} are brainstorming together, taking turns. Build on, combine or push back "
        "on ideas already in the transcript, and add ideas that are genuinely different rather "
        "than restating them. Prefer a few sharp ideas over a long list, and keep each "
        "contribution under about 200 words."
    ),
    "debate": (
        "This is a structured debate with {other}. {side} Argue in good faith: engage with the "
        "strongest form of the other side, concede points that are right, and be concrete. Keep "
        "each statement under about 250 words."
    ),
    "council": (
        "You and {other} form a two-member council that answers the user together: each answers, "
        "each reviews the answers anonymously, and a chair writes the final synthesis."
    ),
    "research": (
        "You and {other} are carrying out deep research for the user together. The app runs it in "
        "stages: a brief, research on sub-questions split between you, a cross-check of each other's "
        "findings, and a final report. In this mode thoroughness matters more than speed. Search "
        "widely, open and read the sources themselves rather than relying on search snippets, and "
        "prefer primary sources such as official data, filings, papers, documentation and original "
        "announcements over articles that summarise them. Never invent a source, a quote or a figure."
    ),
}

DEBATE_SIDES = {
    "for": "You take the affirmative side: argue for the idea, or for the most natural 'yes' answer to the user's question.",
    "against": "You take the opposing side: argue against the idea, or for the strongest alternative to it.",
}


def system_prompt(speaker: str, mode: str, side: Optional[str] = None, web: bool = False) -> str:
    me, other = NAMES[speaker], NAMES[other_speaker(speaker)]
    note = _MODE_NOTES[mode].format(other=other, side=DEBATE_SIDES.get(side or "", ""))
    base = _BASE.format(me=me, other=other, tools=_TOOLS_WEB if web else _TOOLS_OFF)
    return base + "\n\n" + note


def render_transcript(history: List[Dict[str, Any]]) -> str:
    """Render finished messages as a labelled transcript.

    Failed, empty and intermediate (council working) messages are left out.
    """
    blocks: List[str] = []
    for msg in history:
        content = (msg.get("content") or "").strip() + _render_attachments(msg.get("attachments") or [])
        content = content.strip()
        if not content or msg.get("status") in ("error", "streaming") or msg.get("intermediate"):
            continue
        name = NAMES.get(msg["author"], msg["author"])
        if msg.get("label"):
            name = f"{name} ({msg['label']})"
        if msg.get("status") == "stopped":
            content += "\n\n[reply was stopped before it finished]"
        blocks.append(f"[{name}]\n{content}")
    return "\n\n".join(blocks)


def _render_attachments(attachments: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for att in attachments:
        if att.get("kind") == "text" and att.get("text"):
            note = ' truncated="true"' if att.get("truncated") else ""
            parts.append(f'<attachment name="{att["name"]}"{note}>\n{att["text"]}\n</attachment>')
        elif att.get("kind") == "image":
            parts.append(f"[Image attached: {att['name']}]")
    return ("\n\n" + "\n\n".join(parts)) if parts else ""


def folder_system_note(folder: Optional[Dict[str, Any]]) -> str:
    """Standing instructions for every conversation in a folder, appended to the system prompt."""
    if not folder:
        return ""
    note = f'\n\nThis conversation belongs to the user\'s folder "{folder["name"]}".'
    instructions = (folder.get("instructions") or "").strip()
    if instructions:
        note += f" The user's standing instructions for this folder:\n<folder_instructions>\n{instructions}\n</folder_instructions>"
    if folder.get("attachments"):
        note += "\nThe folder's reference files are given at the top of the prompt; use them where relevant."
    return note


def folder_prompt_prefix(folder: Optional[Dict[str, Any]]) -> str:
    """The folder's reference files, placed before the transcript in every prompt."""
    if not folder or not folder.get("attachments"):
        return ""
    files = _render_attachments(folder["attachments"]).strip()
    return f'<folder_files folder="{folder["name"]}">\n{files}\n</folder_files>\n\n'


def build_prompt(history: List[Dict[str, Any]], speaker: str, instruction: Optional[str] = None) -> str:
    transcript = render_transcript(history)
    instruction = instruction or f"Reply to the user's latest message as {NAMES[speaker]}."
    return f"<transcript>\n{transcript}\n</transcript>\n\n{instruction}"


# Council stages


def _usable(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [m for m in messages if m.get("status") in ("complete", "stopped") and (m.get("content") or "").strip()]


def council_review_prompt(context: List[Dict[str, Any]], answers: List[Dict[str, Any]],
                          rng: Optional[random.Random] = None) -> str:
    shuffled = list(_usable(answers))
    (rng or random).shuffle(shuffled)
    labelled = "\n\n".join(f"Answer {chr(ord('A') + i)}:\n{m['content'].strip()}" for i, m in enumerate(shuffled))
    return (
        f"<transcript>\n{render_transcript(context)}\n</transcript>\n\n"
        "Here are the council's answers to the user's latest message, presented anonymously.\n\n"
        f"{labelled}\n\n"
        "Treat them as anonymous. Do not guess who wrote which, and do not favour one because you think "
        "it is yours. Judge on accuracy, depth and usefulness.\n\n"
        "1. Critique each answer in a few sentences.\n"
        "2. Say which is stronger overall and why.\n"
        "3. Name anything important that every answer missed.\n\n"
        "Be brief. Use the headings **Critiques**, **Stronger answer** and **Missed**."
    )


def council_chair_prompt(context: List[Dict[str, Any]], answers: List[Dict[str, Any]],
                         reviews: List[Dict[str, Any]], chair: str) -> str:
    answers_text = "\n\n".join(f"[{NAMES[m['author']]}]\n{m['content'].strip()}" for m in _usable(answers))
    reviews_text = "\n\n".join(f"[Review by {NAMES[m['author']]}]\n{m['content'].strip()}" for m in _usable(reviews))
    return (
        f"<transcript>\n{render_transcript(context)}\n</transcript>\n\n"
        f"You are {NAMES[chair]}, chairing the council for this message.\n\n"
        f"Answers:\n\n{answers_text or '(no answers were produced)'}\n\n"
        f"Peer reviews:\n\n{reviews_text or '(no reviews were produced)'}\n\n"
        "Write the single best answer to the user's latest message, using the strongest parts of the "
        "answers and the reviews. Resolve disagreements explicitly rather than averaging them. Prefer "
        "clarity and brevity to completeness.\n\n"
        "Give the answer first, with no preamble. Then, if the council disagreed on anything that "
        "matters, add a short section headed **Where we disagreed** saying how you resolved it."
    )
