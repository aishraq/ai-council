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
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional

from .config import Settings
from .exceptions import ProviderError
from .modes import Call, Step, plan, speakers_for
from .prompts import folder_prompt_prefix, folder_system_note
from .providers import Activity, Final, TextDelta, stream_speaker
from .store import DEFAULT_TITLE, Store, new_id


class TurnConflict(Exception):
    """A turn is already running in this conversation."""


class NotRegenerable(Exception):
    """The requested message or turn cannot be regenerated."""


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
        turn_row = self.store.create_turn(conversation_id, mode, speakers, web)
        turn = self._begin(turn_row["id"], conversation_id)
        user_msg = self.store.add_message(conversation_id, turn.id, role="user", author="user", content=text)
        user_msg["attachments"] = self.store.link_attachments(user_msg["id"], attachment_ids or [])
        context = self.store.list_messages(conversation_id, include_text=True)

        turn.emit("turn_started", turn_id=turn.id, conversation_id=conversation_id, mode=mode,
                  user_message=_public(user_msg), messages=[])
        turn.task = asyncio.create_task(self._run(turn, context, plan(mode, speakers, web)))
        return turn

    def regenerate_turn(self, conversation_id: str) -> ActiveTurn:
        """Re-run the latest turn from scratch with the same mode and speakers."""
        last = self.store.last_turn(conversation_id)
        if not last:
            raise NotRegenerable("This conversation has no turns yet")
        if last["mode"] == "summary":
            raise NotRegenerable("The carried-over summary can't be regenerated; continue from the original chat again")
        turn = self._begin(last["id"], conversation_id)
        self.store.delete_turn_replies(last["id"])
        self.store.finish_turn(last["id"], "running")
        context = self.store.list_messages(conversation_id, include_text=True)
        user_msg = context[-1]

        turn.emit("turn_started", turn_id=turn.id, conversation_id=conversation_id, mode=last["mode"],
                  user_message=_public(user_msg), messages=[])
        turn.task = asyncio.create_task(self._run(turn, context, plan(last["mode"], last["targets"], last["web"])))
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
        step = plan("independent", [msg["author"]], last["web"])
        turn.task = asyncio.create_task(self._run(turn, context, step, reuse={msg["author"]: message_id}))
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

    async def _run(self, turn: ActiveTurn, context: List[Dict[str, Any]], steps: List[Step],
                   reuse: Optional[Dict[str, str]] = None) -> None:
        # The user's message is last in the context, and its turn_id is this turn's row in the database.
        db_turn_id = context[-1]["turn_id"]
        turn_msgs: List[Dict[str, Any]] = []
        status = "complete"
        tasks: List[asyncio.Task] = []
        try:
            for step in steps:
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
                    asyncio.create_task(self._run_call(turn, call, msg, context, list(turn_msgs)))
                    for call, msg in zip(step, placeholders)
                ]
                await asyncio.gather(*tasks)
                turn_msgs.extend(self.store.get_message(m["id"]) for m in placeholders)
        except asyncio.CancelledError:
            status = "stopped"
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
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

    async def _run_call(self, turn: ActiveTurn, call: Call, msg: Dict[str, Any],
                        context: List[Dict[str, Any]], turn_msgs: List[Dict[str, Any]]) -> None:
        started = time.perf_counter()
        text = ""
        model: Optional[str] = None
        status = "streaming"
        error: Optional[str] = None
        activity: List[Dict[str, str]] = []

        try:
            stream = stream_speaker(
                call.speaker,
                folder_prompt_prefix(turn.folder) + call.prompt(context, turn_msgs),
                system=call.system + folder_system_note(turn.folder),
                claude=self.settings.claude,
                codex=self.settings.codex,
                cwd=self.sandbox_dir,
                web=call.web,
                images=self._images(context, turn.folder),
            )
            async with aclosing(stream) as events:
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
            status = "complete"
        except asyncio.CancelledError:
            status = "stopped"
            raise
        except ProviderError as exc:
            status, error = "error", str(exc)
        except Exception as exc:  # keep the other speakers running whatever happens here
            status, error = "error", f"{type(exc).__name__}: {exc}"
        finally:
            duration_ms = int((time.perf_counter() - started) * 1000)
            self.store.update_message(msg["id"], content=text, status=status, error=error,
                                      model=model, duration_ms=duration_ms, activity=activity)
            turn.emit("message_done", message_id=msg["id"], status=status, content=text,
                      error=error, model=model, duration_ms=duration_ms)
