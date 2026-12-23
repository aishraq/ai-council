"""Deep research: a brief turn, then a staged research run that the app drives.

Neither CLI has a deep research feature, and left to themselves the models stop after a
search or two. So depth comes from the app. The lead model first writes a brief that
splits the question into sub-questions. When the user starts the run, each sub-question
is its own call. The app counts the searches, page reads and distinct websites each call
reports and sends a shallow one back. Then each model checks the other's findings, and
the lead writes a cited report. The models get no capability beyond ordinary web access:
all of the extra depth comes from more calls, never from more permissions.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlsplit

from .config import ResearchConfig
from .modes import Call, Messages, Step
from .prompts import NAMES, other_speaker, render_transcript, system_prompt

BRIEF_LABEL = "Research brief"
REPORT_LABEL = "Research report"
CROSS_CHECK_LABEL = "Cross-check"
SELF_CHECK_LABEL = "Self-check"
START_TEXT = "Start research"
TIMEOUT_PREFIX = "Timed out"

MAX_SUB_QUESTIONS = 8
_PLAN_RE = re.compile(r"```research-plan\s*\n(.*?)\n?```", re.DOTALL)
SPEAKERS = ("claude", "gpt")


# Plans


@dataclass
class SubQuestion:
    id: int
    question: str
    assignee: str

    def as_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "question": self.question, "assignee": self.assignee}


def parse_plan(text: str, lead: str) -> Tuple[str, Optional[List[SubQuestion]]]:
    """Split a brief into its readable text and its sub-questions.

    The brief ends with a fenced research-plan block of JSON. The block is removed from the
    text the user sees. A missing or malformed block gives None, and the run then falls back
    to researching the question as a whole.
    """
    match = _PLAN_RE.search(text)
    if not match:
        return text.strip(), None
    clean = (text[:match.start()] + text[match.end():]).strip()
    try:
        raw = json.loads(match.group(1))
    except json.JSONDecodeError:
        return clean, None
    items = raw.get("sub_questions") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return clean, None
    plan: List[SubQuestion] = []
    for item in items:
        if isinstance(item, str):
            question, assignee = item, None
        elif isinstance(item, dict):
            question, assignee = item.get("question"), item.get("assignee")
        else:
            continue
        if not isinstance(question, str) or not question.strip():
            continue
        if assignee not in SPEAKERS:
            # Unassigned or misspelt: alternate, starting with the lead.
            assignee = lead if len(plan) % 2 == 0 else other_speaker(lead)
        plan.append(SubQuestion(len(plan) + 1, question.strip(), assignee))
        if len(plan) == MAX_SUB_QUESTIONS:
            break
    return clean, (plan or None)


def fallback_plan(lead: str) -> List[SubQuestion]:
    """No usable plan: both models research the whole question independently."""
    whole = "The user's research question as a whole, as set out in the brief."
    return [SubQuestion(1, whole, lead), SubQuestion(2, whole, other_speaker(lead))]


def plan_from_brief(brief: Dict[str, Any], lead: str) -> Tuple[List[SubQuestion], bool]:
    """The brief message's stored plan, or the fallback. The flag says whether it fell back."""
    raw = ((brief.get("data") or {}).get("plan")) or []
    plan = [SubQuestion(int(q["id"]), q["question"], q["assignee"]) for q in raw
            if isinstance(q, dict) and q.get("assignee") in SPEAKERS and q.get("question")]
    return (plan, False) if plan else (fallback_plan(lead), True)


# Depth


def hostname(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


@dataclass
class Depth:
    searches: int = 0
    urls: Set[str] = field(default_factory=set)
    sites: Set[str] = field(default_factory=set)

    @property
    def pages(self) -> int:
        """Distinct pages read: reading the same page again doesn't add depth."""
        return len(self.urls)

    def add(self, activity: List[Dict[str, str]]) -> "Depth":
        for step in activity or []:
            if step.get("kind") == "search":
                self.searches += 1
            elif step.get("kind") == "fetch":
                url = step.get("detail", "")
                self.urls.add(url)
                # Distinct sites come from pages actually opened: Claude's search events carry
                # the query but never the result URLs.
                host = hostname(url)
                if host:
                    self.sites.add(host)
        return self

    def enough(self, cfg: ResearchConfig) -> bool:
        return self.searches >= cfg.min_searches and self.pages >= cfg.min_pages and len(self.sites) >= cfg.min_sites

    def describe(self) -> str:
        return (f"{self.searches} {'search' if self.searches == 1 else 'searches'}, "
                f"{self.pages} {'page' if self.pages == 1 else 'pages'} read, "
                f"{len(self.sites)} distinct {'website' if len(self.sites) == 1 else 'websites'}")


# Prompt pieces


def trimmed_transcript(context: Messages, limit: int) -> str:
    """The conversation as a transcript, keeping the most recent part if it is too long."""
    text = render_transcript(context)
    if len(text) <= limit:
        return text
    return "[earlier conversation omitted]\n\n" + text[-limit:]


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "\n\n[cut for length]"


def _brief_block(brief_text: str, plan: List[SubQuestion]) -> str:
    lines = "\n".join(f"Q{q.id} ({NAMES[q.assignee]}): {q.question}" for q in plan)
    return f"<research_brief>\n{brief_text.strip()}\n\nSub-questions:\n{lines}\n</research_brief>"


_PLAN_INSTRUCTIONS = (
    "End your reply with the plan in a fenced block tagged research-plan, holding JSON in exactly this "
    "shape:\n\n"
    "```research-plan\n"
    '{"sub_questions": [{"question": "...", "assignee": "claude"}, {"question": "...", "assignee": "gpt"}]}\n'
    "```\n\n"
    f"Use between 4 and {MAX_SUB_QUESTIONS} sub-questions. Each must be specific enough to research on "
    "its own, and together they must cover what the user needs. Split them evenly between \"claude\" and "
    "\"gpt\". The app removes this block before the user sees your reply, so list the sub-questions in "
    "your prose as well."
)


def brief_prompt(context: Messages, cfg: ResearchConfig, speaker: str,
                 previous: Optional[Dict[str, Any]] = None) -> str:
    transcript = trimmed_transcript(context, cfg.transcript_chars)
    if previous:
        plan, _ = plan_from_brief(previous, speaker)
        head = (
            f"{_brief_block(previous.get('content') or '', plan)}\n\n"
            "Above is the research brief you wrote earlier. The user's latest message responds to it: it may "
            "answer your questions, narrow or widen the scope, or change the emphasis. Write a revised brief "
            "that keeps everything from the earlier one the user didn't change."
        )
    else:
        head = (
            f"The user wants deep research on their latest message. You are {NAMES[speaker]}, leading it. "
            "Before any research starts, write a short research brief for the user to approve."
        )
    return (
        f"<transcript>\n{transcript}\n</transcript>\n\n{head}\n\n"
        "The brief should say in a sentence or two what you understand the user wants to know and why, "
        "then list the sub-questions you plan to research and which of you takes each. If anything is "
        "genuinely unclear and would change the research, ask about it in a short section headed "
        "**Questions for you**; otherwise leave that section out. Keep the brief under about 250 words. "
        "Don't research the question itself yet. A search or two to understand the topic is fine.\n\n"
        + _PLAN_INSTRUCTIONS
    )


_FINDINGS_FORMAT = (
    "Return findings, not an essay. Use a section headed **Findings** with one bullet per claim. Each "
    "bullet gives the claim, then the source as a Markdown link, then a short quote or figure from that "
    "source in quotation marks, then your confidence (high, medium or low). Follow it with a section "
    "headed **Gaps** naming what you couldn't establish, and why. Keep it under about 1,500 words."
)


def findings_prompt(context_text: str, brief_block: str, q: SubQuestion, speaker: str,
                    previous: Optional[str] = None, depth: Optional[Depth] = None,
                    cfg: Optional[ResearchConfig] = None) -> str:
    base = (
        f"<transcript>\n{context_text}\n</transcript>\n\n{brief_block}\n\n"
        f"You are {NAMES[speaker]}. Research sub-question Q{q.id} thoroughly:\n\n{q.question}\n\n"
    )
    if previous is None:
        return base + (
            "Run several different searches, open and read the most authoritative pages, and go to the "
            "primary source behind any important claim. Check figures against a second source where you can. "
            + _FINDINGS_FORMAT
        )
    assert depth is not None and cfg is not None
    return base + (
        f"<previous_findings>\n{previous}\n</previous_findings>\n\n"
        f"This sub-question was sent back for more depth. Across your work on it so far the app counted "
        f"{depth.describe()}. The minimum for this research is {cfg.min_searches} searches, {cfg.min_pages} "
        f"pages read and {cfg.min_sites} distinct websites. Keep going: open the primary sources behind your "
        "weakest claims, look for evidence that would contradict them, and fill the gaps you listed. Then "
        "return your complete revised findings, not only the additions. " + _FINDINGS_FORMAT
    )


def _findings_block(findings: List[Tuple[SubQuestion, Dict[str, Any]]], limit: int) -> str:
    return "\n\n".join(
        f'<findings sub_question="Q{q.id}" by="{NAMES[m["author"]]}">\nQ{q.id}: {q.question}\n\n'
        f"{_clip(m['content'], limit)}\n</findings>"
        for q, m in findings
    )


def check_prompt(context_text: str, brief_block: str, findings: List[Tuple[SubQuestion, Dict[str, Any]]],
                 speaker: str, own: bool, limit: int) -> str:
    whose = "your own findings" if own else f"{NAMES[other_speaker(speaker)]}'s findings"
    intro = (
        "The other model couldn't take part, so there is no independent check. Re-verify your own most "
        "important claims as if someone else had made them."
        if own else
        f"Check {whose}. You are the second pair of eyes."
    )
    return (
        f"<transcript>\n{context_text}\n</transcript>\n\n{brief_block}\n\n"
        f"{_findings_block(findings, limit)}\n\n"
        f"You are {NAMES[speaker]}. {intro} Pick the claims the final report will lean on most, at least "
        "six and at most fifteen, and check each against its cited source, reopening the page where you "
        "need to. Look for a second source on the important figures.\n\n"
        "List each claim under one of three headings: **Confirmed** (the source says it), **Disputed** "
        "(the source doesn't support it, or a better source contradicts it; give that source as a link) or "
        "**Unverifiable** (the source couldn't be opened or doesn't address it). End with a section "
        "headed **Missing** for anything important no one covered. Be brief."
    )


def report_prompt(context_text: str, brief_block: str, findings: List[Tuple[SubQuestion, Dict[str, Any]]],
                  checks: List[Dict[str, Any]], speaker: str, limit: int) -> str:
    checks_text = "\n\n".join(
        f'<check by="{NAMES[m["author"]]}" kind="{m.get("label")}">\n{_clip(m["content"], limit)}\n</check>'
        for m in checks
    ) or "(no checks were produced)"
    return (
        f"<transcript>\n{context_text}\n</transcript>\n\n{brief_block}\n\n"
        f"{_findings_block(findings, limit) or '(no findings were produced)'}\n\n{checks_text}\n\n"
        f"You are {NAMES[speaker]}. Write the final research report for the user, based only on the "
        "findings and checks above. Open with a direct answer to the user's question and the key findings, "
        "in a short paragraph or two. Then organise the body by theme, not by sub-question. Cite sources "
        "inline as Markdown links, using only sources that appear in the findings. Leave out claims the "
        "checks marked as disputed unless you present them as disputed. Then add a section headed "
        "**Disputed or uncertain** saying which sources disagree and what the evidence supports. Don't add "
        "a section on method; the app adds one. Write for an intelligent reader in clear prose, and use "
        "tables only where several items genuinely need comparing."
    )


# The brief turn


def _brief_finalize(lead: str):
    def finalize(text: str, activity: List[Dict[str, str]]) -> Tuple[str, Optional[Dict[str, Any]]]:
        clean, plan = parse_plan(text, lead)
        return clean, {"plan": [q.as_dict() for q in plan] if plan else None}
    return finalize


def brief_step(lead: str, cfg: ResearchConfig, previous: Optional[Dict[str, Any]] = None) -> Step:
    return [Call(
        speaker=lead,
        system=system_prompt(lead, "research", web=True),
        prompt=lambda context, turn: brief_prompt(context, cfg, lead, previous),
        label=BRIEF_LABEL,
        intermediate=True,
        web=True,
        timeout=cfg.call_timeout,
        budget=cfg.budget_chars,
        finalize=_brief_finalize(lead),
    )]


# The research run


@dataclass
class _Item:
    q: SubQuestion
    assignee: str
    passes: List[Dict[str, Any]] = field(default_factory=list)
    depth: Depth = field(default_factory=Depth)
    pushes: int = 0
    retries: int = 0
    reassigned: bool = False
    action: Optional[str] = "initial"  # "initial", "retry", "push", or None when settled
    failed: bool = False

    @property
    def best(self) -> Optional[Dict[str, Any]]:
        """The latest pass that produced usable findings."""
        for msg in reversed(self.passes):
            if msg.get("status") == "complete" and (msg.get("content") or "").strip():
                return msg
        return None


def _usable(msg: Optional[Dict[str, Any]]) -> bool:
    return bool(msg) and msg.get("status") == "complete" and bool((msg.get("content") or "").strip())


def _timed_out(msg: Dict[str, Any]) -> bool:
    return msg.get("status") == "error" and (msg.get("error") or "").startswith(TIMEOUT_PREFIX)


class ResearchRun:
    """A step source for the research run. Each next_step call first records the last step's results."""

    def __init__(self, *, lead: str, brief: Dict[str, Any], context: Messages, cfg: ResearchConfig):
        self.lead = lead
        self.cfg = cfg
        self.plan, self.fell_back = plan_from_brief(brief, lead)
        self.brief_block = _brief_block(brief.get("content") or "", self.plan)
        self.context_text = trimmed_transcript(context, cfg.transcript_chars)
        self.items = [_Item(q, q.assignee) for q in self.plan]
        self.down: Set[str] = set()  # models that failed with an error other than a timeout
        self.phase = "research"
        self.pending: List[Tuple[str, Optional[_Item]]] = []
        self.checks: List[Dict[str, Any]] = []
        self.self_checked = False
        self.report_writers: List[str] = []
        self.report: Optional[Dict[str, Any]] = None
        self.activity: List[Tuple[str, List[Dict[str, str]]]] = []  # (speaker, activity) of every call
        self.started = time.monotonic()

    # bookkeeping

    def _alive(self) -> List[str]:
        return [s for s in (self.lead, other_speaker(self.lead)) if s not in self.down]

    def _record(self, kind: str, item: Optional[_Item], msg: Dict[str, Any]) -> None:
        self.activity.append((msg["author"], msg.get("activity") or []))
        if msg.get("status") == "error" and not _timed_out(msg):
            self.down.add(msg["author"])
        if kind == "check":
            if _usable(msg):
                self.checks.append(msg)
            return
        if kind == "report":
            self.report = msg
            return
        assert item is not None
        item.passes.append(msg)
        item.depth.add(msg.get("activity") or [])
        if _usable(msg):
            if not item.depth.enough(self.cfg) and item.pushes < self.cfg.max_pushes:
                item.pushes += 1
                item.action = "push"
            else:
                item.action = None
        elif msg.get("status") == "stopped":
            item.action, item.failed = None, item.best is None
        elif _timed_out(msg) and item.retries < 1 and msg["author"] not in self.down:
            item.retries += 1
            item.action = "retry"
        else:
            self._hand_over(item)

    def _hand_over(self, item: _Item) -> None:
        """Give a failed sub-question to the other model, once; keep earlier findings if there are any."""
        other = other_speaker(item.assignee)
        if item.best is not None:
            item.action = None
        elif not item.reassigned and other not in self.down:
            item.assignee, item.reassigned, item.retries = other, True, 0
            item.action = "initial"
        else:
            item.action, item.failed = None, True

    # steps

    def next_step(self, turn: Messages) -> Optional[Step]:
        if self.pending:
            for (kind, item), msg in zip(self.pending, turn[-len(self.pending):]):
                self._record(kind, item, msg)
            self.pending = []

        if self.phase == "research":
            step = self._research_step()
            if step:
                return step
            self.phase = "check"
        if self.phase == "check":
            self.phase = "report"
            step = self._check_step()
            if step:
                return step
        if self.phase == "report":
            return self._report_step()
        return None

    def _research_step(self) -> Step:
        calls: Step = []
        for item in self.items:
            if item.action is None:
                continue
            if item.assignee in self.down:
                self._hand_over(item)
                if item.action is None:
                    continue
            pass_no = len([m for m in item.passes if m["author"] == item.assignee]) + 1
            label = f"Findings · Q{item.q.id}" + (f" · pass {pass_no}" if pass_no > 1 else "")
            previous = item.best["content"] if item.action == "push" and item.best else None
            calls.append(self._call(item.assignee, label, self._findings_prompt(item, previous),
                                    self._findings_finalize(item.q)))
            self.pending.append(("findings", item))
        return calls

    def _findings_prompt(self, item: _Item, previous: Optional[str]):
        speaker, q = item.assignee, item.q
        depth = Depth(item.depth.searches, set(item.depth.urls), set(item.depth.sites))
        text = None if previous is None else _clip(previous, self.cfg.findings_chars)
        return lambda context, turn: findings_prompt(self.context_text, self.brief_block, q, speaker, text, depth,
                                                     self.cfg)

    @staticmethod
    def _findings_finalize(q: SubQuestion):
        def finalize(text: str, activity: List[Dict[str, str]]) -> Tuple[str, Optional[Dict[str, Any]]]:
            return f"**Q{q.id}.** {q.question}\n\n{text}", {"sub_question": q.id}
        return finalize

    def findings(self, by: Optional[str] = None) -> List[Tuple[_Item, Dict[str, Any]]]:
        out = []
        for item in self.items:
            best = item.best
            if best is not None and (by is None or best["author"] == by):
                out.append((item, best))
        return out

    def _check_step(self) -> Step:
        alive = self._alive()
        limit = self.cfg.findings_chars
        calls: Step = []
        if len(alive) == 2:
            for speaker in alive:
                theirs = [(i.q, m) for i, m in self.findings(by=other_speaker(speaker))]
                if theirs:
                    calls.append(self._call(speaker, CROSS_CHECK_LABEL, self._check_prompt(theirs, speaker, False,
                                                                                            limit)))
                    self.pending.append(("check", None))
        elif len(alive) == 1 and self.findings():
            speaker = alive[0]
            self.self_checked = True
            mine = [(i.q, m) for i, m in self.findings()]
            calls.append(self._call(speaker, SELF_CHECK_LABEL, self._check_prompt(mine, speaker, True, limit)))
            self.pending.append(("check", None))
        return calls

    def _check_prompt(self, findings, speaker: str, own: bool, limit: int):
        return lambda context, turn: check_prompt(self.context_text, self.brief_block, findings, speaker, own, limit)

    def _report_step(self) -> Optional[Step]:
        if self.report is not None and _usable(self.report):
            self.phase = "done"
            return None
        writer = next((s for s in self._alive() if s not in self.report_writers), None)
        if writer is None or not self.findings():
            self.phase = "done"
            return None
        self.report_writers.append(writer)
        self.report = None
        findings = [(i.q, m) for i, m in self.findings()]
        checks = list(self.checks)
        limit = self.cfg.findings_chars
        call = self._call(
            writer, REPORT_LABEL,
            lambda context, turn: report_prompt(self.context_text, self.brief_block, findings, checks, writer, limit),
            self._report_finalize(writer), intermediate=False)
        self.pending.append(("report", None))
        return [call]

    def _call(self, speaker: str, label: str, prompt, finalize=None, intermediate: bool = True) -> Call:
        return Call(
            speaker=speaker,
            system=system_prompt(speaker, "research", web=True),
            prompt=prompt,
            label=label,
            intermediate=intermediate,
            web=True,
            effort=self.cfg.effort,
            timeout=self.cfg.call_timeout,
            budget=self.cfg.budget_chars,
            research=True,
            finalize=finalize,
        )

    # the method note

    def _report_finalize(self, writer: str):
        def finalize(text: str, activity: List[Dict[str, str]]) -> Tuple[str, Optional[Dict[str, Any]]]:
            return text.rstrip() + "\n\n" + self.method_note(writer, activity), {"research": True}
        return finalize

    def method_note(self, writer: str, report_activity: List[Dict[str, str]]) -> str:
        """Written by the app from its own counts, never by the model."""
        per: Dict[str, Depth] = {}
        for speaker, activity in self.activity + [(writer, report_activity)]:
            per.setdefault(speaker, Depth()).add(activity)
        minutes = max(1, round((time.monotonic() - self.started) / 60))
        parts = [
            f"{NAMES[s]} ran {d.describe()}" for s, d in per.items() if d.searches or d.pages
        ]
        lines = [
            f"**How this was researched.** {len(self.items)} sub-questions, about {minutes} "
            f"{'minute' if minutes == 1 else 'minutes'} in all. "
            + ("; ".join(parts) + "." if parts else "No web activity was reported.")
        ]
        pushed = sum(1 for i in self.items if i.pushes)
        if pushed:
            lines.append(f"{pushed} of {len(self.items)} sub-questions were sent back for more depth.")
        shallow = [f"Q{i.q.id}" for i in self.items if i.best is not None and not i.depth.enough(self.cfg)]
        if shallow:
            lines.append(f"{', '.join(shallow)} still fell short of the depth target after being sent back.")
        failed = [f"Q{i.q.id}" for i in self.items if i.best is None]
        if failed:
            lines.append(f"No findings came back for {', '.join(failed)}, so the report doesn't cover "
                         f"{'it' if len(failed) == 1 else 'them'}.")
        if self.down:
            lines.append(f"{' and '.join(NAMES[s] for s in sorted(self.down))} failed during the run, so only "
                         f"{NAMES[writer]} completed the research.")
        if self.self_checked:
            lines.append("No independent cross-check took place; the findings were only self-checked.")
        elif len(self.checks) == 2:
            lines.append("Each model cross-checked the other's key claims against their sources.")
        elif self.checks:
            lines.append("Only one model's findings were cross-checked.")
        else:
            lines.append("No cross-check was completed.")
        if self.fell_back:
            lines.append("The brief had no usable list of sub-questions, so each model researched the question "
                         "as a whole.")
        return "---\n\n" + " ".join(lines)
