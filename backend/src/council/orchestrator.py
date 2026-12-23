"""Runs turns: one user message, then the replies the chosen mode calls for.

A turn runs as a background task that outlives any single HTTP connection.
Events are buffered so a client that reconnects can replay the turn so far.
Stopping a turn cancels the task, which terminates the CLI processes and keeps
whatever text had arrived; steps that had not started are simply never run.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from typing import Any, AsyncIterator, Dict, List, Optional

from .config import Settings
from .exceptions import ProviderError
from .modes import Call, FixedSteps, Step, StepSource, plan, speakers_for
from .prompts import folder_prompt_prefix, folder_system_note
from .providers import Activity, Final, TextDelta, stream_speaker
from .research import BRIEF_LABEL, START_TEXT, TIMEOUT_PREFIX, ResearchRun, brief_step
from .store import DEFAULT_TITLE, Store, new_id

BRIEF_MODE = "research_brief"  # a turn that writes or revises a research brief
RESEARCH_MODE = "research"  # a turn that carries out a brief


class TurnConflict(Exception):
    """A turn is already running in this conversation."""


class NotRegenerable(Exception):
    """The requested message or turn cannot be regenerated."""


class NotStartable(Exception):
    """There is no research brief that can be started or discarded."""


@dataclass
class ActiveTurn:
    id: str
    conversation_id: str
    events: List[Dict[str, Any]] = field(default_factory=list)
    subscribers: List[asyncio.Queue] = field(default_factory=list)
    task: Optional[asyncio.Task] = None
    done: bool = False
    # The conversation's folder (instructions and files, with text), read when the turn starts.
    folder: Optional[Dict[str, Any]] = None

    def emit(self, event: str, **data: Any) -> None:
        payload = {"event": event, "data": data}
        self.events.append(payload)
        for q in self.subscribers:
            q.put_nowait(payload)

    def close(self) -> None:
        self.done = True
        for q in self.subscribers:
            q.put_nowait(None)

    async def subscribe(self) -> AsyncIterator[Dict[str, Any]]:
        """Replay everything so far, then follow live events until the turn ends."""
        queue: asyncio.Queue = asyncio.Queue()
        backlog = list(self.events)
        finished = self.done
        if not finished:
            self.subscribers.append(queue)
        try:
            for payload in backlog:
                yield payload
            if finished:
                return
            while True:
                payload = await queue.get()
                if payload is None:
                    return
                yield payload
        finally:
            if queue in self.subscribers:
                self.subscribers.remove(queue)


MAX_IMAGES_PER_CALL = 10


def _public(msg: Dict[str, Any]) -> Dict[str, Any]:
    """A message as sent to the browser: attachment text and file names stay on the server."""
    atts = [{k: v for k, v in a.items() if k not in ("text", "filename")} for a in msg.get("attachments") or []]
    return {**msg, "attachments": atts}


def _title_from(text: str) -> str:
    first_line = text.strip().splitlines()[0] if text.strip() else DEFAULT_TITLE
    return first_line if len(first_line) <= 60 else first_line[:57].rstrip() + "..."


class Orchestrator:
    def __init__(self, store: Store, settings: Settings, sandbox_dir: str):
        self.store = store
        self.settings = settings
        self.sandbox_dir = sandbox_dir
        self.turns: Dict[str, ActiveTurn] = {}
        self._running_by_conversation: Dict[str, str] = {}

    def running_turn_for(self, conversation_id: str) -> Optional[ActiveTurn]:
        tid = self._running_by_conversation.get(conversation_id)
        return self.turns.get(tid) if tid else None

    def _begin(self, turn_id: str, conversation_id: str) -> ActiveTurn:
        if self.running_turn_for(conversation_id):
            raise TurnConflict(conversation_id)
        turn = ActiveTurn(id=turn_id, conversation_id=conversation_id)
        conversation = self.store.get_conversation(conversation_id) or {}
        if conversation.get("folder_id"):
            turn.folder = self.store.get_folder(conversation["folder_id"], include_text=True)
        self.turns[turn.id] = turn
        self._running_by_conversation[conversation_id] = turn.id
        return turn

    # starting turns

    def start_turn(self, conversation_id: str, text: str, targets: List[str], mode: str,
                   web: bool = False, attachment_ids: Optional[List[str]] = None) -> ActiveTurn:
        if self.running_turn_for(conversation_id):
            raise TurnConflict(conversation_id)

        conversation = self.store.get_conversation(conversation_id)
        if conversation and conversation["title"] == DEFAULT_TITLE:
            first = self.store.get_attachment(attachment_ids[0]) if attachment_ids else None
            self.store.rename_conversation(conversation_id, _title_from(text or (first or {}).get("name", "")))

        speakers = speakers_for(mode, targets)
        if mode == RESEARCH_MODE:
            # Typing in Research mode writes a brief, or revises the brief the chat is waiting on.
            mode, web = BRIEF_MODE, True
        turn_row = self.store.create_turn(conversation_id, mode, speakers, web)
        turn = self._begin(turn_row["id"], conversation_id)
        user_msg = self.store.add_message(conversation_id, turn.id, role="user", author="user", content=text)
        user_msg["attachments"] = self.store.link_attachments(user_msg["id"], attachment_ids or [])
        context = self.store.list_messages(conversation_id, include_text=True)

        turn.emit("turn_started", turn_id=turn.id, conversation_id=conversation_id, mode=mode,
                  user_message=_public(user_msg), messages=[])
        turn.task = asyncio.create_task(self._run(turn, context, self._source(turn_row, context)))
        return turn

    # research briefs

    def _source(self, turn_row: Dict[str, Any], context: List[Dict[str, Any]]) -> StepSource:
        """The steps a turn runs, from its stored mode."""
        mode, targets = turn_row["mode"], turn_row["targets"]
        cfg = self.settings.research
        if mode == BRIEF_MODE:
            return FixedSteps([brief_step(targets[0], cfg, self._previous_brief(turn_row))])
        if mode == RESEARCH_MODE:
            brief = self.store.get_message(turn_row["brief_id"] or "")
            if not brief:
                raise NotRegenerable("The research brief this run carried out no longer exists")
            return ResearchRun(lead=targets[0], brief=brief, context=context, cfg=cfg)
        return FixedSteps(plan(mode, targets, turn_row["web"]))

    def _previous_brief(self, turn_row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """If this brief turn answers an earlier brief that is still waiting, that brief, so it can be revised."""
        before = self.store.turn_before(turn_row["conversation_id"], turn_row["id"])
        if not before or before["mode"] != BRIEF_MODE or before["status"] != "complete":
            return None
        return self._brief_of(before["id"])

    def _brief_of(self, turn_id: str) -> Optional[Dict[str, Any]]:
        for msg in self.store.turn_messages(turn_id):
            if msg["label"] == BRIEF_LABEL and msg["status"] == "complete" and msg["content"].strip():
                return msg
        return None

    def _waiting_brief(self, conversation_id: str) -> Dict[str, Any]:
        """The brief at the end of the chat that hasn't been started or discarded."""
        last = self.store.last_turn(conversation_id)
        brief = self._brief_of(last["id"]) if last and last["mode"] == BRIEF_MODE else None
        if not last or not brief or last["status"] != "complete":
            raise NotStartable("There is no research brief waiting to be started")
        return {"turn": last, "brief": brief}

    def start_research(self, conversation_id: str, brief_id: str) -> ActiveTurn:
        """Carry out the waiting brief: a new turn whose user message is a hidden "Start research"."""
        if self.running_turn_for(conversation_id):
            raise TurnConflict(conversation_id)
        waiting = self._waiting_brief(conversation_id)
        if waiting["brief"]["id"] != brief_id:
            raise NotStartable("Only the latest research brief can be started")
        turn_row = self.store.create_turn(conversation_id, RESEARCH_MODE, waiting["turn"]["targets"], True,
                                          brief_id=brief_id)
        turn = self._begin(turn_row["id"], conversation_id)
        # Hidden from transcripts like the brief itself, so later turns see the question and the report only.
        user_msg = self.store.add_message(conversation_id, turn.id, role="user", author="user", content=START_TEXT,
                                          intermediate=True)
        user_msg["attachments"] = []
        context = self.store.list_messages(conversation_id, include_text=True)
        turn.emit("turn_started", turn_id=turn.id, conversation_id=conversation_id, mode=RESEARCH_MODE,
                  user_message=_public(user_msg), messages=[])
        turn.task = asyncio.create_task(self._run(turn, context, self._source(turn_row, context)))
        return turn

    def discard_brief(self, conversation_id: str) -> None:
        if self.running_turn_for(conversation_id):
            raise TurnConflict(conversation_id)
        self.store.finish_turn(self._waiting_brief(conversation_id)["turn"]["id"], "discarded")

    def regenerate_turn(self, conversation_id: str) -> ActiveTurn:
        """Re-run the latest turn from scratch with the same mode and speakers."""
        last = self.store.last_turn(conversation_id)
        if not last:
            raise NotRegenerable("This conversation has no turns yet")
        if last["mode"] == "summary":
            raise NotRegenerable("The carried-over summary can't be regenerated; continue from the original chat again")
        if last["mode"] == RESEARCH_MODE and not self.store.get_message(last.get("brief_id") or ""):
            raise NotRegenerable("The research brief this run carried out no longer exists")
        turn = self._begin(last["id"], conversation_id)
        self.store.delete_turn_replies(last["id"])
        self.store.finish_turn(last["id"], "running")
        context = self.store.list_messages(conversation_id, include_text=True)
        # The user's message ends the context, so the turn's own replies were just removed from it.
        user_msg = next(m for m in reversed(context) if m["turn_id"] == last["id"] and m["role"] == "user")
        context = context[: context.index(user_msg) + 1]

        turn.emit("turn_started", turn_id=turn.id, conversation_id=conversation_id, mode=last["mode"],
                  user_message=_public(user_msg), messages=[])
        turn.task = asyncio.create_task(self._run(turn, context, self._source(last, context)))
        return turn

    def regenerate_message(self, message_id: str) -> ActiveTurn:
        """Re-run one model's reply in the latest turn, in place. Independent mode only."""
        msg = self.store.get_message(message_id)
        if not msg or msg["role"] != "assistant":
            raise NotRegenerable("Only model replies can be regenerated")
        cid = msg["conversation_id"]
        last = self.store.last_turn(cid)
        if not last or last["id"] != msg["turn_id"]:
            raise NotRegenerable("Only replies in the latest turn can be regenerated")
        if last["mode"] != "independent":
            raise NotRegenerable("In this mode, regenerate the whole turn instead")

        # A fresh in-memory id: this is a run, not a new turn in the database.
        turn = self._begin(new_id(), cid)
        all_msgs = self.store.list_messages(cid, include_text=True)
        user_index = max(i for i, m in enumerate(all_msgs) if m["turn_id"] == last["id"] and m["role"] == "user")
        context = all_msgs[: user_index + 1]

        self.store.update_message(message_id, content="", status="streaming", error=None, duration_ms=None,
                                  activity=[])
        reset = self.store.get_message(message_id)
        turn.emit("turn_started", turn_id=turn.id, conversation_id=cid, mode="independent",
                  user_message=_public(context[-1]), messages=[reset])
        steps = FixedSteps(plan("independent", [msg["author"]], last["web"]))
        turn.task = asyncio.create_task(self._run(turn, context, steps, reuse={msg["author"]: message_id}))
        return turn

    # stopping

    def stop_turn(self, turn_id: str) -> bool:
        turn = self.turns.get(turn_id)
        if not turn or turn.done or not turn.task:
            return False
        turn.task.cancel()
        return True

    async def stop_all(self) -> None:
        tasks = [t.task for t in self.turns.values() if t.task and not t.done]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # running

    async def _run(self, turn: ActiveTurn, context: List[Dict[str, Any]], source: StepSource,
                   reuse: Optional[Dict[str, str]] = None) -> None:
        # The user's message is last in the context, and its turn_id is this turn's row in the database.
        db_turn_id = context[-1]["turn_id"]
        turn_msgs: List[Dict[str, Any]] = []
        status = "complete"
        tasks: List[asyncio.Task] = []
        # Caps parallel research calls per model, so a run can't open a burst of CLI processes at once.
        limits = {s: asyncio.Semaphore(max(1, self.settings.research.max_parallel_per_model))
                  for s in ("claude", "gpt")}
        try:
            while True:
                step = source.next_step(turn_msgs)
                if not step:
                    break
                placeholders = []
                for call in step:
                    if reuse and call.speaker in reuse:
                        msg = self.store.get_message(reuse[call.speaker])
                    else:
                        msg = self.store.add_message(
                            turn.conversation_id, db_turn_id,
                            role="assistant", author=call.speaker, status="streaming",
                            label=call.label, intermediate=call.intermediate,
                        )
                        turn.emit("message_started", message=msg)
                    placeholders.append(msg)
                tasks = [
                    asyncio.create_task(self._run_call(turn, call, msg, context, list(turn_msgs),
                                                       limits[call.speaker] if call.research else None))
                    for call, msg in zip(step, placeholders)
                ]
                await asyncio.gather(*tasks)
                turn_msgs.extend(self.store.get_message(m["id"]) for m in placeholders)
        except asyncio.CancelledError:
            status = "stopped"
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        except Exception:  # a bug in a step source must not leave the turn running forever
            status = "error"
            raise
        finally:
            self.store.finish_turn(db_turn_id, status)
            self._running_by_conversation.pop(turn.conversation_id, None)
            turn.emit("turn_done", turn_id=turn.id, status=status)
            turn.close()
            # Keep a finished turn around briefly so late reconnects can replay it.
            asyncio.get_running_loop().call_later(60, self.turns.pop, turn.id, None)

    def _images(self, context: List[Dict[str, Any]], folder: Optional[Dict[str, Any]] = None):
        """The folder's images, then every image the user has shared in this conversation; newest kept if capped."""
        folder_atts = (folder or {}).get("attachments") or []
        message_atts = [a for m in context if m["role"] == "user" for a in m.get("attachments") or []]
        images = [
            (self.settings.attachments_dir / a["filename"], a["mime"])
            for a in folder_atts + message_atts if a["kind"] == "image"
        ]
        return [(p, mime) for p, mime in images if p.exists()][-MAX_IMAGES_PER_CALL:]

    def _prompt(self, turn: ActiveTurn, call: Call, context: List[Dict[str, Any]],
                turn_msgs: List[Dict[str, Any]]) -> str:
        """The call's prompt with the folder's files in front, within the call's budget if it has one."""
        body = call.prompt(context, turn_msgs)
        prefix = folder_prompt_prefix(turn.folder)
        if call.budget is not None:
            if len(body) > call.budget:
                raise ProviderError(call.speaker, f"This step's prompt is {len(body):,} characters, over the "
                                                  f"{call.budget:,} the research budget allows.")
            if len(prefix) + len(body) > call.budget:
                # Folder files go first: the step's own material matters more.
                prefix = "<folder_files omitted=\"too large to fit alongside this research step\" />\n\n"
        return prefix + body

    async def _run_call(self, turn: ActiveTurn, call: Call, msg: Dict[str, Any],
                        context: List[Dict[str, Any]], turn_msgs: List[Dict[str, Any]],
                        limit: Optional[asyncio.Semaphore] = None) -> None:
        if limit is not None:
            async with limit:
                return await self._run_call(turn, call, msg, context, turn_msgs)
        started = time.perf_counter()
        text = ""
        model: Optional[str] = None
        status = "streaming"
        error: Optional[str] = None
        activity: List[Dict[str, str]] = []
        data: Optional[Dict[str, Any]] = None
        usage: Optional[Dict[str, Any]] = None
        claude, codex = self.settings.claude, self.settings.codex
        if call.effort:
            claude, codex = replace(claude, effort=call.effort), replace(codex, effort=call.effort)

        try:
            stream = stream_speaker(
                call.speaker,
                self._prompt(turn, call, context, turn_msgs),
                system=call.system + folder_system_note(turn.folder),
                claude=claude,
                codex=codex,
                cwd=self.sandbox_dir,
                web=call.web,
                images=self._images(context, turn.folder),
            )
            async with aclosing(stream) as events, asyncio.timeout(call.timeout):
                async for event in events:
                    if isinstance(event, TextDelta):
                        text += event.text
                        turn.emit("delta", message_id=msg["id"], text=event.text)
                    elif isinstance(event, Activity):
                        # Text before a web step is narration ("let me check"); the answer follows it.
                        reset = bool(text)
                        text = ""
                        activity.append({"kind": event.kind, "detail": event.detail})
                        turn.emit("activity", message_id=msg["id"], kind=event.kind, detail=event.detail,
                                  reset=reset)
                    elif isinstance(event, Final):
                        text = event.text
                        model = event.meta.get("model")
                        usage = event.meta.get("usage")
            status = "complete"
            if call.finalize:
                text, data = call.finalize(text, activity)
            if call.research and usage:
                # Token use as the CLI reports it, so research runs can be costed.
                data = {**(data or {}), "usage": usage}
        except asyncio.CancelledError:
            status = "stopped"
            raise
        except TimeoutError:
            # Counted as a failure, not a finished reply: what's left after the last web step is
            # usually a line of narration, not findings.
            secs = call.timeout or 0
            took = f"{round(secs / 60)} minutes" if secs >= 120 else f"{secs:g} seconds"
            status, error = "error", f"{TIMEOUT_PREFIX} after {took}"
        except ProviderError as exc:
            status, error = "error", str(exc)
        except Exception as exc:  # keep the other speakers running whatever happens here
            status, error = "error", f"{type(exc).__name__}: {exc}"
        finally:
            duration_ms = int((time.perf_counter() - started) * 1000)
            self.store.update_message(msg["id"], content=text, status=status, error=error,
                                      model=model, duration_ms=duration_ms, activity=activity,
                                      **({"data": data} if data is not None else {}))
            turn.emit("message_done", message_id=msg["id"], status=status, content=text,
                      error=error, model=model, duration_ms=duration_ms)
