"""Each mode is a list of steps. Calls within a step run in parallel; steps run in order.

A call builds its prompt when its step starts, from the conversation context
(everything up to and including the user's message) and the replies already
produced earlier in the same turn.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from .prompts import (
    NAMES,
    build_prompt,
    council_chair_prompt,
    council_review_prompt,
    other_speaker,
    system_prompt,
)

MODES = ("independent", "brainstorm", "debate", "council")
BRAINSTORM_ROUNDS = 2

Messages = List[Dict[str, Any]]
PromptFn = Callable[[Messages, Messages], str]


@dataclass
class Call:
    speaker: str
    system: str
    prompt: PromptFn
    label: Optional[str] = None
    intermediate: bool = False


Step = List[Call]


def _transcript_call(speaker: str, mode: str, label: Optional[str], instruction: Optional[str],
                     side: Optional[str] = None) -> Call:
    return Call(
        speaker=speaker,
        system=system_prompt(speaker, mode, side),
        prompt=lambda context, turn: build_prompt(context + turn, speaker, instruction),
        label=label,
    )


def _labelled(turn: Messages, label: str) -> Messages:
    return [m for m in turn if m.get("label") == label]


def plan(mode: str, speakers: List[str]) -> List[Step]:
    """speakers[0] leads: it opens a brainstorm, argues for in a debate, and chairs a council."""
    if mode == "independent":
        return [[_transcript_call(s, mode, None, None) for s in speakers]]

    lead = speakers[0]
    second = other_speaker(lead)

    if mode == "brainstorm":
        steps: List[Step] = []
        for r in range(1, BRAINSTORM_ROUNDS + 1):
            for s in (lead, second):
                if r == 1 and s == lead:
                    instruction = f"Open the brainstorm as {NAMES[s]} with your first ideas."
                else:
                    instruction = (
                        f"Brainstorm round {r} of {BRAINSTORM_ROUNDS}. Build on what has been said so far "
                        f"and add your contribution as {NAMES[s]}."
                    )
                steps.append([_transcript_call(s, mode, f"Round {r}", instruction)])
        return steps

    if mode == "debate":
        sides = {lead: "for", second: "against"}
        phases = [
            ("Opening", "Give your opening statement as {me}, arguing {side}."),
            ("Rebuttal", "Give your rebuttal to {other}'s opening statement."),
            ("Closing", "Give your closing statement. Say honestly which of {other}'s points landed and where you still disagree."),
        ]
        steps = []
        for phase, template in phases:
            for s in (lead, second):
                instruction = template.format(me=NAMES[s], other=NAMES[other_speaker(s)], side=sides[s])
                steps.append([_transcript_call(s, mode, f"{phase} · {sides[s]}", instruction, sides[s])])
        return steps

    if mode == "council":
        answers = [
            Call(
                speaker=s,
                system=system_prompt(s, mode),
                prompt=(lambda sp: lambda context, turn: build_prompt(
                    context, sp,
                    f"Answer the user's latest message as {NAMES[sp]}. Your answer will be reviewed anonymously."))(s),
                label="Answer",
                intermediate=True,
            )
            for s in (lead, second)
        ]
        reviews = [
            Call(
                speaker=s,
                system=system_prompt(s, mode),
                prompt=lambda context, turn: council_review_prompt(context, _labelled(turn, "Answer")),
                label="Review",
                intermediate=True,
            )
            for s in (lead, second)
        ]
        chair = Call(
            speaker=lead,
            system=system_prompt(lead, mode),
            prompt=lambda context, turn: council_chair_prompt(
                context, _labelled(turn, "Answer"), _labelled(turn, "Review"), lead),
            label="Synthesis",
        )
        return [answers, reviews, [chair]]

    raise ValueError(f"Unknown mode: {mode}")


def speakers_for(mode: str, targets: List[str]) -> List[str]:
    """Independent mode answers with exactly the targets; the others always use both models, lead first."""
    targets = list(dict.fromkeys(targets))
    if mode == "independent":
        return targets
    lead = targets[0]
    return [lead, other_speaker(lead)]
