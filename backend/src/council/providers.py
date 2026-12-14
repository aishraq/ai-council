"""Streaming wrappers around the Claude Code and Codex CLIs.

Both CLIs are run read-only: no tools, no MCP servers, no persisted sessions,
from an empty scratch directory, with API keys stripped from the environment
so the subscription login is used rather than metered API billing.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Union

from .config import ProviderConfig
from .exceptions import ProviderError


# Terminal control handling kept from upstream llm-advisors.
_ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:"
    r"\[[0-?]*[ -/]*[@-~]"
    r"|\][^\x07]*(?:\x07|\x1b\\)"
    r"|[@-Z\\-_]"
    r")"
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Environment variables that would switch the CLIs to API-key billing, or make
# a nested Claude Code think it is running inside another Claude Code session.
_STRIP_ENV_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_", "OPENAI_")
_STRIP_ENV_KEYS = {"CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_PLUGIN_DATA", "CODEX_API_KEY"}

_STDOUT_LINE_LIMIT = 32 * 1024 * 1024


def clean_text(text: str) -> str:
    """Remove terminal control bytes without trimming whitespace (safe for deltas)."""
    if not text:
        return ""
    text = _ANSI_ESCAPE_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return _CONTROL_CHAR_RE.sub("", text)


def sanitize_provider_output(text: str) -> str:
    return clean_text(text).strip()


def child_env(base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = dict(os.environ if base is None else base)
    for key in list(env):
        if key in _STRIP_ENV_KEYS or key.startswith(_STRIP_ENV_PREFIXES):
            del env[key]
    return env


@dataclass
class TextDelta:
    text: str


@dataclass
class Final:
    text: str
    meta: Dict[str, Any] = field(default_factory=dict)


StreamEvent = Union[TextDelta, Final]


async def _stream_process(
    provider: str,
    cmd: List[str],
    stdin_text: str,
    cwd: str,
    env: Dict[str, str],
) -> AsyncIterator[str]:
    """Run a CLI, feed it the prompt on stdin and yield stdout lines as they arrive.

    If the consumer is cancelled, the process is terminated (then killed).
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=_STDOUT_LINE_LIMIT,
        )
    except FileNotFoundError:
        raise ProviderError(provider, f"Command not found: {cmd[0]}")

    stderr_task = asyncio.create_task(proc.stderr.read())
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(stdin_text.encode())
        await proc.stdin.drain()
        proc.stdin.close()

        async for raw in proc.stdout:
            yield raw.decode(errors="replace")

        returncode = await proc.wait()
        if returncode != 0:
            stderr = sanitize_provider_output((await stderr_task).decode(errors="replace"))
            msg = f"CLI exited with code {returncode}"
            if stderr:
                msg += f": {stderr[-1500:]}"
            raise ProviderError(provider, msg, returncode=returncode)
    finally:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        if not stderr_task.done():
            stderr_task.cancel()


def _parse_json_line(line: str) -> Optional[Dict[str, Any]]:
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def claude_command(cfg: ProviderConfig, system: str) -> List[str]:
    cmd = [
        cfg.command,
        "-p",
        "--output-format", "stream-json",
        "--include-partial-messages",
        "--verbose",
        # read-only: no built-in tools, no MCP servers, no user/project settings or hooks
        "--tools", "",
        "--strict-mcp-config",
        "--setting-sources", "",
        "--no-session-persistence",
        "--system-prompt", system,
    ]
    if cfg.model:
        cmd += ["--model", cfg.model]
    if cfg.effort:
        cmd += ["--effort", cfg.effort]
    return cmd


async def stream_claude(
    prompt: str,
    *,
    system: str,
    cfg: ProviderConfig,
    cwd: str,
    env: Optional[Dict[str, str]] = None,
) -> AsyncIterator[StreamEvent]:
    """Stream text deltas from Claude Code, then a Final with the full reply."""
    cmd = claude_command(cfg, system)
    started = time.perf_counter()
    parts: List[str] = []
    meta: Dict[str, Any] = {"model": cfg.model}
    result_text: Optional[str] = None

    async with aclosing(_stream_process("claude", cmd, prompt, cwd, env or child_env())) as lines:
        async for line in lines:
            event = _parse_json_line(line)
            if event is None:
                continue
            kind = event.get("type")
            if kind == "system" and event.get("subtype") == "init":
                meta["model"] = event.get("model") or meta["model"]
            elif kind == "stream_event":
                inner = event.get("event") or {}
                delta = inner.get("delta") or {}
                if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    text = clean_text(delta.get("text", ""))
                    if text:
                        parts.append(text)
                        yield TextDelta(text)
            elif kind == "result":
                if event.get("is_error"):
                    detail = event.get("result") or event.get("subtype") or "unknown error"
                    raise ProviderError("claude", str(detail))
                if isinstance(event.get("result"), str):
                    result_text = event["result"]
                meta["usage"] = event.get("usage")

    meta["duration_seconds"] = time.perf_counter() - started
    final = result_text if result_text is not None else "".join(parts)
    yield Final(sanitize_provider_output(final), meta)


def codex_command(cfg: ProviderConfig, cwd: str) -> List[str]:
    cmd = [
        cfg.command,
        "exec",
        "--json",
        # read-only: sandboxed, no persisted session, no MCP servers
        "--sandbox", "read-only",
        "--ephemeral",
        "--skip-git-repo-check",
        "--color", "never",
        "-c", "mcp_servers={}",
        "-C", cwd,
    ]
    if cfg.model:
        cmd += ["-m", cfg.model]
    if cfg.effort:
        cmd += ["-c", f'model_reasoning_effort="{cfg.effort}"']
    cmd.append("-")  # prompt from stdin
    return cmd


def _codex_error_message(raw: object) -> str:
    """Codex nests the API error as a JSON string; dig out the readable part."""
    if not isinstance(raw, str):
        return str(raw)
    try:
        data = json.loads(raw)
        return str(data.get("error", {}).get("message") or raw)
    except (json.JSONDecodeError, AttributeError):
        return raw


async def stream_codex(
    prompt: str,
    *,
    system: str,
    cfg: ProviderConfig,
    cwd: str,
    env: Optional[Dict[str, str]] = None,
) -> AsyncIterator[StreamEvent]:
    """Codex exec reports whole messages, not token deltas; each one is yielded as it completes."""
    cmd = codex_command(cfg, cwd)
    started = time.perf_counter()
    parts: List[str] = []
    meta: Dict[str, Any] = {"model": cfg.model}
    full_prompt = f"{system}\n\n{prompt}"

    async with aclosing(_stream_process("codex", cmd, full_prompt, cwd, env or child_env())) as lines:
        async for line in lines:
            event = _parse_json_line(line)
            if event is None:
                continue
            kind = event.get("type")
            if kind == "item.completed":
                item = event.get("item") or {}
                # "error" items are config deprecation warnings and are not fatal
                if item.get("type") == "agent_message":
                    text = clean_text(item.get("text", ""))
                    if text:
                        chunk = f"\n\n{text}" if parts else text
                        parts.append(chunk)
                        yield TextDelta(chunk)
            elif kind == "turn.completed":
                meta["usage"] = event.get("usage")
            elif kind == "turn.failed":
                error = event.get("error") or {}
                raise ProviderError("codex", _codex_error_message(error.get("message")))

    meta["duration_seconds"] = time.perf_counter() - started
    yield Final(sanitize_provider_output("".join(parts)), meta)


SPEAKERS = ("claude", "gpt")


def stream_speaker(speaker: str, prompt: str, *, system: str, claude: ProviderConfig,
                   codex: ProviderConfig, cwd: str) -> AsyncIterator[StreamEvent]:
    if speaker == "claude":
        return stream_claude(prompt, system=system, cfg=claude, cwd=cwd)
    if speaker == "gpt":
        return stream_codex(prompt, system=system, cfg=codex, cwd=cwd)
    raise ValueError(f"Unknown speaker: {speaker}")
