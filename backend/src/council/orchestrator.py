"""Runs a turn: one user message, one or more model replies streamed concurrently.

A turn runs as a background task that outlives any single HTTP connection.
Events are buffered so a client that reconnects can replay the turn so far.
Stopping a turn cancels the task, which terminates the CLI processes and keeps
whatever text had arrived.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional

from .config import Settings
from .exceptions import ProviderError
from .prompts import build_prompt, system_prompt
from .providers import Final, TextDelta, stream_speaker
from .store import DEFAULT_TITLE, Store

MODES = ("independent",)


class TurnConflict(Exception):
    """A turn is already running in this conversation."""


@dataclass
class ActiveTurn:
    id: str
    conversation_id: str
    events: List[Dict[str, Any]] = field(default_factory=list)
    subscribers: List[asyncio.Queue] = field(default_factory=list)
    task: Optional[asyncio.Task] = None
    done: bool = False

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

    def start_turn(self, conversation_id: str, text: str, targets: List[str], mode: str) -> ActiveTurn:
        if self.running_turn_for(conversation_id):
            raise TurnConflict(conversation_id)

        conversation = self.store.get_conversation(conversation_id)
        if conversation and conversation["title"] == DEFAULT_TITLE:
            self.store.rename_conversation(conversation_id, _title_from(text))

        turn_row = self.store.create_turn(conversation_id, mode, targets)
        turn = ActiveTurn(id=turn_row["id"], conversation_id=conversation_id)

        user_msg = self.store.add_message(conversation_id, turn.id, role="user", author="user", content=text)
        # Snapshot history now, so concurrent replies in this turn cannot see each other.
        history = self.store.list_messages(conversation_id)
        placeholders = [
            self.store.add_message(conversation_id, turn.id, role="assistant", author=speaker, status="streaming")
            for speaker in targets
        ]

        turn.emit("turn_started", turn_id=turn.id, conversation_id=conversation_id, mode=mode,
                  user_message=user_msg, messages=placeholders)

        self.turns[turn.id] = turn
        self._running_by_conversation[conversation_id] = turn.id
        turn.task = asyncio.create_task(self._run(turn, history, placeholders, mode))
        return turn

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

    async def _run(self, turn: ActiveTurn, history: List[Dict[str, Any]],
                   placeholders: List[Dict[str, Any]], mode: str) -> None:
        tasks = [asyncio.create_task(self._run_speaker(turn, msg, history, mode)) for msg in placeholders]
        status = "complete"
        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            status = "stopped"
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self.store.finish_turn(turn.id, status)
            self._running_by_conversation.pop(turn.conversation_id, None)
            turn.emit("turn_done", turn_id=turn.id, status=status)
            turn.close()
            # Keep a finished turn around briefly so late reconnects can replay it.
            asyncio.get_running_loop().call_later(60, self.turns.pop, turn.id, None)

    async def _run_speaker(self, turn: ActiveTurn, msg: Dict[str, Any],
                           history: List[Dict[str, Any]], mode: str) -> None:
        speaker = msg["author"]
        started = time.perf_counter()
        text = ""
        model: Optional[str] = None
        status = "streaming"
        error: Optional[str] = None

        stream = stream_speaker(
            speaker,
            build_prompt(history, speaker),
            system=system_prompt(speaker, mode),
            claude=self.settings.claude,
            codex=self.settings.codex,
            cwd=self.sandbox_dir,
        )
        try:
            async with aclosing(stream) as events:
                async for event in events:
                    if isinstance(event, TextDelta):
                        text += event.text
                        turn.emit("delta", message_id=msg["id"], text=event.text)
                    elif isinstance(event, Final):
                        text = event.text
                        model = event.meta.get("model")
            status = "complete"
        except asyncio.CancelledError:
            status = "stopped"
            raise
        except ProviderError as exc:
            status, error = "error", str(exc)
        except Exception as exc:  # keep the other speaker running whatever happens here
            status, error = "error", f"{type(exc).__name__}: {exc}"
        finally:
            duration_ms = int((time.perf_counter() - started) * 1000)
            self.store.update_message(msg["id"], content=text, status=status, error=error,
                                      model=model, duration_ms=duration_ms)
            turn.emit("message_done", message_id=msg["id"], status=status, content=text,
                      error=error, model=model, duration_ms=duration_ms)
