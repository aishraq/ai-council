"""FastAPI app: conversation CRUD plus a Server-Sent Events stream per turn."""

from __future__ import annotations

import json
import shutil
import tempfile
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import Settings, load_settings
from .modes import MODES
from .orchestrator import ActiveTurn, NotRegenerable, Orchestrator, TurnConflict
from .providers import SPEAKERS, codex_effective_model
from .store import Store


BUSY = "A reply is already being generated in this conversation"


class CreateConversation(BaseModel):
    title: Optional[str] = None


class RenameConversation(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class NewTurn(BaseModel):
    text: str = Field(min_length=1)
    targets: List[str] = Field(default_factory=lambda: ["claude", "gpt"])
    mode: str = "independent"
    web: bool = False


def _sse(payload: Dict[str, Any]) -> str:
    return f"event: {payload['event']}\ndata: {json.dumps(payload['data'])}\n\n"


async def _event_stream(turn: ActiveTurn) -> AsyncIterator[str]:
    async for payload in turn.subscribe():
        yield _sse(payload)


def _sse_response(turn: ActiveTurn) -> StreamingResponse:
    return StreamingResponse(
        _event_stream(turn),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = Store(settings.db_path)
        store.recover_interrupted()
        # An empty directory the CLIs run in, so there is nothing nearby to read.
        sandbox = tempfile.TemporaryDirectory(prefix="ai-council-sandbox-")
        app.state.store = store
        app.state.orchestrator = Orchestrator(store, settings, sandbox.name)
        try:
            yield
        finally:
            await app.state.orchestrator.stop_all()
            store.close()
            sandbox.cleanup()

    app = FastAPI(title="AI Council", lifespan=lifespan)

    def store() -> Store:
        return app.state.store

    def orchestrator() -> Orchestrator:
        return app.state.orchestrator

    def require_conversation(cid: str) -> Dict[str, Any]:
        conv = store().get_conversation(cid)
        if not conv:
            raise HTTPException(404, "Conversation not found")
        return conv

    @app.get("/api/health")
    async def health() -> Dict[str, Any]:
        return {
            "claude": {"available": shutil.which(settings.claude.command) is not None, "model": settings.claude.model},
            "gpt": {"available": shutil.which(settings.codex.command) is not None,
                    "model": codex_effective_model(settings.codex)},
            "modes": list(MODES),
        }

    @app.get("/api/conversations")
    async def list_conversations() -> List[Dict[str, Any]]:
        return store().list_conversations()

    @app.post("/api/conversations", status_code=201)
    async def create_conversation(body: CreateConversation) -> Dict[str, Any]:
        return store().create_conversation(body.title)

    @app.get("/api/conversations/{cid}")
    async def get_conversation(cid: str) -> Dict[str, Any]:
        conv = require_conversation(cid)
        running = orchestrator().running_turn_for(cid)
        return {**conv, "messages": store().list_messages(cid), "running_turn_id": running.id if running else None}

    @app.patch("/api/conversations/{cid}")
    async def rename_conversation(cid: str, body: RenameConversation) -> Dict[str, Any]:
        require_conversation(cid)
        return store().rename_conversation(cid, body.title.strip())  # type: ignore[return-value]

    @app.delete("/api/conversations/{cid}", status_code=204)
    async def delete_conversation(cid: str) -> None:
        require_conversation(cid)
        running = orchestrator().running_turn_for(cid)
        if running and running.task:
            orchestrator().stop_turn(running.id)
            await running.task
        store().delete_conversation(cid)

    @app.post("/api/conversations/{cid}/turns")
    async def new_turn(cid: str, body: NewTurn) -> StreamingResponse:
        require_conversation(cid)
        targets = list(dict.fromkeys(body.targets))
        if not targets or any(t not in SPEAKERS for t in targets):
            raise HTTPException(422, f"targets must be a non-empty subset of {list(SPEAKERS)}")
        if body.mode not in MODES:
            raise HTTPException(422, f"mode must be one of {list(MODES)}")
        try:
            turn = orchestrator().start_turn(cid, body.text, targets, body.mode, body.web)
        except TurnConflict:
            raise HTTPException(409, BUSY)
        return _sse_response(turn)

    @app.post("/api/conversations/{cid}/regenerate")
    async def regenerate_turn(cid: str) -> StreamingResponse:
        require_conversation(cid)
        try:
            turn = orchestrator().regenerate_turn(cid)
        except TurnConflict:
            raise HTTPException(409, BUSY)
        except NotRegenerable as exc:
            raise HTTPException(400, str(exc))
        return _sse_response(turn)

    @app.post("/api/messages/{mid}/regenerate")
    async def regenerate_message(mid: str) -> StreamingResponse:
        if not store().get_message(mid):
            raise HTTPException(404, "Message not found")
        try:
            turn = orchestrator().regenerate_message(mid)
        except TurnConflict:
            raise HTTPException(409, BUSY)
        except NotRegenerable as exc:
            raise HTTPException(400, str(exc))
        return _sse_response(turn)

    @app.get("/api/turns/{tid}/events")
    async def turn_events(tid: str) -> StreamingResponse:
        turn = orchestrator().turns.get(tid)
        if not turn:
            raise HTTPException(404, "Turn not found or already finished")
        return _sse_response(turn)

    @app.post("/api/turns/{tid}/stop")
    async def stop_turn(tid: str) -> Dict[str, Any]:
        return {"stopped": orchestrator().stop_turn(tid)}

    # Mounted last so the API routes above take precedence.
    if (settings.static_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="frontend")

    return app


def main() -> None:
    import uvicorn

    settings = load_settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
