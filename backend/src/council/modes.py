"""Each mode is a sequence of steps. Calls within a step run in parallel; steps run in order.

A call builds its prompt when its step starts, from the conversation context
(everything up to and including the user's message) and the replies already
produced earlier in the same turn.

The fixed modes know all their steps up front. Deep research can't: how many
sub-questions there are, and which get sent back for more depth, depend on
earlier results. So a turn runs from a step source, which is asked for the next
step after each one finishes. FixedSteps wraps a plain list.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Protocol, Tuple

from .prompts import (
    NAMES,
    build_prompt,
    council_chair_prompt,
    council_review_prompt,
    other_speaker,
    system_prompt,
)

# The modes a user can pick. "research" starts a research brief; the run itself is started from the brief.
MODES = ("independent", "brainstorm", "debate", "council", "research")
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
    web: bool = False
    # Optional overrides, used by deep research.
    effort: Optional[str] = None  # reasoning effort instead of the configured one
    timeout: Optional[float] = None  # seconds before the call counts as failed
    budget: Optional[int] = None  # prompt budget in characters; folder files are dropped first
    research: bool = False  # counts towards the per-model cap on parallel research calls
    # Turns the final text and web activity into the stored text plus structured data.
    finalize: Optional[Callable[[str, List[Dict[str, str]]], Tuple[str, Optional[Dict[str, Any]]]]] = None


Step = List[Call]


class StepSource(Protocol):
    def next_step(self, turn: Messages) -> Optional[Step]:
        """The next step to run, given every reply produced so far in this turn, or None when done."""
        ...


class FixedSteps:
    def __init__(self, steps: List[Step]):
        self._steps = list(steps)
        self._i = 0

    def next_step(self, turn: Messages) -> Optional[Step]:
        if self._i >= len(self._steps):
            return None
        self._i += 1
        return self._steps[self._i - 1]


def _transcript_call(speaker: str, mode: str, label: Optional[str], instruction: Optional[str],
                     side: Optional[str] = None, web: bool = False) -> Call:
    return Call(
        speaker=speaker,
        system=system_prompt(speaker, mode, side, web),
        prompt=lambda context, turn: build_prompt(context + turn, speaker, instruction),
        label=label,
        web=web,
    )


def _labelled(turn: Messages, label: str) -> Messages:
    return [m for m in turn if m.get("label") == label]


def plan(mode: str, speakers: List[str], web: bool = False) -> List[Step]:
    """speakers[0] leads: it opens a brainstorm, argues for in a debate, and chairs a council.

    With web on, every call may search; council reviews and the chair also get it, so they
    can check claims made in the answers.
    """
    if mode == "independent":
        return [[_transcript_call(s, mode, None, None, web=web) for s in speakers]]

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
                steps.append([_transcript_call(s, mode, f"Round {r}", instruction, web=web)])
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
                steps.append([_transcript_call(s, mode, f"{phase} · {sides[s]}", instruction, sides[s], web)])
        return steps

    if mode == "council":
        answers = [
            Call(
                speaker=s,
                system=system_prompt(s, mode, web=web),
                prompt=(lambda sp: lambda context, turn: build_prompt(
                    context, sp,
                    f"Answer the user's latest message as {NAMES[sp]}. Your answer will be reviewed anonymously."))(s),
                label="Answer",
                intermediate=True,
                web=web,
            )
            for s in (lead, second)
        ]
        reviews = [
            Call(
                speaker=s,
                system=system_prompt(s, mode, web=web),
                prompt=lambda context, turn: council_review_prompt(context, _labelled(turn, "Answer")),
                label="Review",
                intermediate=True,
                web=web,
            )
            for s in (lead, second)
        ]
        chair = Call(
            speaker=lead,
            system=system_prompt(lead, mode, web=web),
            prompt=lambda context, turn: council_chair_prompt(
                context, _labelled(turn, "Answer"), _labelled(turn, "Review"), lead),
            label="Synthesis",
            web=web,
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
