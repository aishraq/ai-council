"""FastAPI app: conversation CRUD plus a Server-Sent Events stream per turn."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional

from pathlib import Path

from urllib.parse import urlsplit

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .attachments import ACCEPT, MAX_UPLOAD_BYTES, UnsupportedAttachment, extract
from .check import REPAIR_HINT, Probe, installed_versions, perform_check, read_checked_versions
from .config import Settings, load_settings
from .continuation import SUMMARY_LABEL, summarise
from .exceptions import ProviderError
from .modes import MODES
from .orchestrator import ActiveTurn, NotRegenerable, NotStartable, Orchestrator, TurnConflict
from .providers import SPEAKERS, codex_effective_model
from .store import Store, new_id


BUSY = "A reply is already being generated in this conversation"


MAX_FOLDER_TEXT_CHARS = 250_000  # all of a folder's files together; they ride along with every message


class CreateConversation(BaseModel):
    title: Optional[str] = None
    folder_id: Optional[str] = None


class UpdateConversation(BaseModel):
    """Rename and/or move. Send folder_id: null to take a conversation out of its folder."""
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    folder_id: Optional[str] = None


class CreateFolder(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class UpdateFolder(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    instructions: Optional[str] = Field(default=None, max_length=20_000)


class FolderFile(BaseModel):
    attachment_id: str


class StartResearch(BaseModel):
    brief_id: str


class NewTurn(BaseModel):
    text: str = ""
    targets: List[str] = Field(default_factory=lambda: ["claude", "gpt"])
    mode: str = "independent"
    web: bool = False
    attachment_ids: List[str] = Field(default_factory=list)


def _hostname(value: str) -> str:
    """Host name from a Host header or Origin URL, without port or brackets."""
    if "://" in value:
        return (urlsplit(value).hostname or "").lower()
    if value.startswith("["):
        return value[1:].split("]", 1)[0].lower()
    return value.rsplit(":", 1)[0].lower() if value.count(":") == 1 else value.lower()


def _is_local_request(request: Request, allowed_hosts) -> bool:
    if _hostname(request.headers.get("host", "")) not in allowed_hosts:
        return False
    if request.headers.get("sec-fetch-site") == "cross-site":
        return False
    origin = request.headers.get("origin")
    # "null" comes from sandboxed frames and local files; the app's own page never sends it.
    if origin and (origin == "null" or _hostname(origin) not in allowed_hosts):
        return False
    return True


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
        settings.attachments_dir.mkdir(parents=True, exist_ok=True)
        app.state.store = store
        app.state.orchestrator = Orchestrator(store, settings, sandbox.name)
        try:
            yield
        finally:
            await app.state.orchestrator.stop_all()
            store.close()
            sandbox.cleanup()

    app = FastAPI(title="AI Council", lifespan=lifespan)
    check_lock = asyncio.Lock()

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        """Only this app's own page may use the API.

        The server listens on localhost, but any website open in the browser can still send it
        requests. Three checks close that: the Host must be a local name (stops DNS rebinding),
        the browser must not label the request cross-site, and any Origin must be local.
        """
        if not _is_local_request(request, settings.allowed_hosts):
            return JSONResponse({"detail": "Requests from other sites are not allowed"}, status_code=403)
        return await call_next(request)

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
        installed = await installed_versions(settings)
        checked = read_checked_versions(settings) or {}
        changed = [cli for cli in ("claude", "codex") if installed.get(cli) and installed[cli] != checked.get(cli)]
        return {
            "versions": {"installed": installed, "checked": checked, "changed": changed},
            "claude": {"available": shutil.which(settings.claude.command) is not None, "model": settings.claude.model},
            "gpt": {"available": shutil.which(settings.codex.command) is not None,
                    "model": codex_effective_model(settings.codex)},
            "modes": list(MODES),
            "attachments": {"accept": ACCEPT, "max_bytes": MAX_UPLOAD_BYTES},
        }

    @app.get("/api/conversations")
    async def list_conversations() -> List[Dict[str, Any]]:
        return store().list_conversations()

    def require_folder(fid: str) -> Dict[str, Any]:
        folder = store().get_folder(fid)
        if not folder:
            raise HTTPException(404, "Folder not found")
        return folder

    @app.post("/api/conversations", status_code=201)
    async def create_conversation(body: CreateConversation) -> Dict[str, Any]:
        if body.folder_id:
            require_folder(body.folder_id)
        return store().create_conversation(body.title, body.folder_id)

    @app.get("/api/conversations/{cid}")
    async def get_conversation(cid: str) -> Dict[str, Any]:
        conv = require_conversation(cid)
        running = orchestrator().running_turn_for(cid)
        return {**conv, "messages": store().list_messages(cid), "running_turn_id": running.id if running else None}

    @app.patch("/api/conversations/{cid}")
    async def update_conversation(cid: str, body: UpdateConversation) -> Dict[str, Any]:
        conv = require_conversation(cid)
        if body.title is not None:
            conv = store().rename_conversation(cid, body.title.strip())  # type: ignore[assignment]
        if "folder_id" in body.model_fields_set:
            if body.folder_id:
                require_folder(body.folder_id)
            conv = store().move_conversation(cid, body.folder_id)  # type: ignore[assignment]
        return conv

    @app.post("/api/conversations/{cid}/continue", status_code=201)
    async def continue_conversation(cid: str) -> Dict[str, Any]:
        """Start a new conversation (same folder) whose first message summarises this one."""
        conv = require_conversation(cid)
        if orchestrator().running_turn_for(cid):
            raise HTTPException(409, BUSY)
        history = store().list_messages(cid, include_text=True)
        if not any(m["role"] == "user" for m in history):
            raise HTTPException(400, "There's nothing to carry over yet")
        try:
            text, author, model = await summarise(history, settings, orchestrator().sandbox_dir)
        except ProviderError as exc:
            raise HTTPException(502, str(exc))

        title = conv["title"] if conv["title"].endswith("(continued)") else f"{conv['title']} (continued)"
        new = store().create_conversation(title[:200], conv.get("folder_id"), continued_from=cid)
        turn = store().create_turn(new["id"], "summary", [author])
        store().add_message(new["id"], turn["id"], role="assistant", author=author, content=text,
                            status="complete", label=SUMMARY_LABEL, model=model)
        store().finish_turn(turn["id"], "complete")
        return store().get_conversation(new["id"])  # type: ignore[return-value]

    # folders

    @app.get("/api/folders")
    async def list_folders() -> List[Dict[str, Any]]:
        return store().list_folders()

    @app.post("/api/folders", status_code=201)
    async def create_folder(body: CreateFolder) -> Dict[str, Any]:
        return store().create_folder(body.name.strip())

    @app.get("/api/folders/{fid}")
    async def get_folder(fid: str) -> Dict[str, Any]:
        return {**require_folder(fid), "max_text_chars": MAX_FOLDER_TEXT_CHARS}

    @app.patch("/api/folders/{fid}")
    async def update_folder(fid: str, body: UpdateFolder) -> Dict[str, Any]:
        require_folder(fid)
        name = body.name.strip() if body.name is not None else None
        return store().update_folder(fid, name=name, instructions=body.instructions)  # type: ignore[return-value]

    @app.delete("/api/folders/{fid}", status_code=204)
    async def delete_folder(fid: str) -> None:
        """Deletes the folder and its files. Its conversations are kept, unfiled."""
        require_folder(fid)
        for name in store().delete_folder(fid):
            (settings.attachments_dir / name).unlink(missing_ok=True)

    @app.post("/api/folders/{fid}/files", status_code=201)
    async def add_folder_file(fid: str, body: FolderFile) -> Dict[str, Any]:
        folder = require_folder(fid)
        chars = store().unused_attachment_chars(body.attachment_id)
        if chars is None:
            raise HTTPException(404, "Upload the file first; it can't already belong to a message or folder")
        if folder["text_chars"] + chars > MAX_FOLDER_TEXT_CHARS:
            raise HTTPException(413, f"A folder's files can hold at most {MAX_FOLDER_TEXT_CHARS:,} characters of text "
                                     f"in total, because they are sent with every message. This file would take it "
                                     f"to {folder['text_chars'] + chars:,}.")
        store().add_folder_attachment(fid, body.attachment_id)
        return {**require_folder(fid), "max_text_chars": MAX_FOLDER_TEXT_CHARS}

    @app.delete("/api/folders/{fid}/files/{aid}")
    async def remove_folder_file(fid: str, aid: str) -> Dict[str, Any]:
        require_folder(fid)
        filename = store().remove_folder_attachment(fid, aid)
        if filename is None:
            raise HTTPException(404, "File not found in this folder")
        (settings.attachments_dir / filename).unlink(missing_ok=True)
        return {**require_folder(fid), "max_text_chars": MAX_FOLDER_TEXT_CHARS}

    @app.delete("/api/conversations/{cid}", status_code=204)
    async def delete_conversation(cid: str) -> None:
        require_conversation(cid)
        running = orchestrator().running_turn_for(cid)
        if running and running.task:
            orchestrator().stop_turn(running.id)
            await running.task
        files = store().conversation_attachment_files(cid)
        store().delete_conversation(cid)
        for name in files:
            (settings.attachments_dir / name).unlink(missing_ok=True)

    @app.post("/api/conversations/{cid}/turns")
    async def new_turn(cid: str, body: NewTurn) -> StreamingResponse:
        require_conversation(cid)
        if not body.text.strip() and not body.attachment_ids:
            raise HTTPException(422, "Send some text or at least one attachment")
        targets = list(dict.fromkeys(body.targets))
        if not targets or any(t not in SPEAKERS for t in targets):
            raise HTTPException(422, f"targets must be a non-empty subset of {list(SPEAKERS)}")
        if body.mode not in MODES:
            raise HTTPException(422, f"mode must be one of {list(MODES)}")
        try:
            turn = orchestrator().start_turn(cid, body.text, targets, body.mode, body.web, body.attachment_ids)
        except TurnConflict:
            raise HTTPException(409, BUSY)
        return _sse_response(turn)

    @app.post("/api/conversations/{cid}/research/start")
    async def start_research(cid: str, body: StartResearch) -> StreamingResponse:
        """Carry out the research brief waiting at the end of the chat. Takes 10 to 25 minutes."""
        require_conversation(cid)
        try:
            turn = orchestrator().start_research(cid, body.brief_id)
        except TurnConflict:
            raise HTTPException(409, BUSY)
        except NotStartable as exc:
            raise HTTPException(400, str(exc))
        return _sse_response(turn)

    @app.post("/api/conversations/{cid}/research/discard", status_code=204)
    async def discard_brief(cid: str) -> None:
        require_conversation(cid)
        try:
            orchestrator().discard_brief(cid)
        except TurnConflict:
            raise HTTPException(409, BUSY)
        except NotStartable as exc:
            raise HTTPException(400, str(exc))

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

    @app.post("/api/check")
    async def run_health_check() -> StreamingResponse:
        """The same live check as `./council check`, streamed probe by probe for the Health panel."""
        if check_lock.locked():
            raise HTTPException(409, "A health check is already running")

        async def events() -> AsyncIterator[str]:
            async with check_lock:
                queue: asyncio.Queue = asyncio.Queue()
                versions = await installed_versions(settings)
                yield _sse({"event": "started", "data": {"versions": versions}})

                def on_probe(probe: Probe) -> None:
                    queue.put_nowait({k: getattr(probe, k) for k in ("cli", "name", "status", "detail", "seconds", "error")})

                task = asyncio.create_task(perform_check(settings, on_probe, versions))
                try:
                    while not task.done() or not queue.empty():
                        getter = asyncio.create_task(queue.get())
                        done, _ = await asyncio.wait({getter, task}, return_when=asyncio.FIRST_COMPLETED)
                        if getter in done:
                            yield _sse({"event": "probe", "data": getter.result()})
                        else:
                            getter.cancel()
                    result = task.result()
                finally:
                    if not task.done():  # the browser went away mid-check: stop the CLIs
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                yield _sse({"event": "done", "data": {
                    "ok": result.ok,
                    "diagnostics": str(result.diagnostics.relative_to(settings.data_dir.parent))
                    if result.diagnostics and settings.data_dir.parent in result.diagnostics.parents
                    else (str(result.diagnostics) if result.diagnostics else None),
                    "repair_hint": None if result.ok else REPAIR_HINT,
                }})

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/attachments", status_code=201)
    async def upload_attachment(file: UploadFile = File(...)) -> Dict[str, Any]:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        name = Path(file.filename or "file").name
        try:
            info = extract(name, data, file.content_type)
        except UnsupportedAttachment as exc:
            raise HTTPException(415, str(exc))
        aid = new_id()
        filename = aid + Path(name).suffix.lower()
        (settings.attachments_dir / filename).write_bytes(data)
        row = store().add_attachment(attachment_id=aid, name=name, mime=info.mime, size=len(data),
                                     kind=info.kind, filename=filename, text=info.text, truncated=info.truncated)
        return {k: v for k, v in row.items() if k != "filename"}

    @app.get("/api/attachments/{aid}/content")
    async def attachment_content(aid: str) -> FileResponse:
        row = store().get_attachment(aid)
        if not row:
            raise HTTPException(404, "Attachment not found")
        # Shown inline, but never as a live page: a text file is always plain text whatever type the
        # browser declared on upload, so an attached .html or .svg can't run script with the app's
        # API. The sandbox policy is a second lock in case a browser renders it anyway.
        mime = row["mime"]
        if not (mime.startswith("image/") or mime == "application/pdf"):
            mime = "text/plain; charset=utf-8"
        headers = {"X-Content-Type-Options": "nosniff"}
        if mime != "application/pdf":  # Chrome's PDF viewer doesn't work inside a sandbox
            headers["Content-Security-Policy"] = "sandbox"
        return FileResponse(settings.attachments_dir / row["filename"], media_type=mime, filename=row["name"],
                            content_disposition_type="inline", headers=headers)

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
