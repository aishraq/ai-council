"""Streaming wrappers around the Claude Code and Codex CLIs.

Both CLIs run without file or shell access: no MCP servers, no persisted
sessions, from an empty scratch directory, with API keys stripped from the
environment so the subscription login is used rather than metered API billing.
With web access on, the only tools they get are web search and page fetching.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import subprocess
import time
import tomllib
from contextlib import aclosing
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Union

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
class Activity:
    """A web step the model took: kind is "search" (detail = query) or "fetch" (detail = URL)."""

    kind: str
    detail: str


@dataclass
class Final:
    text: str
    meta: Dict[str, Any] = field(default_factory=dict)


StreamEvent = Union[TextDelta, Activity, Final]


async def _stream_process(
    provider: str,
    cmd: List[str],
    stdin_text: str,
    cwd: str,
    env: Dict[str, str],
    raw: Optional[List[str]] = None,
) -> AsyncIterator[str]:
    """Run a CLI, feed it the prompt on stdin and yield stdout lines as they arrive.

    If the consumer is cancelled, the process is terminated (then killed).
    If `raw` is given, every stdout line is also appended to it (used by the health check
    to save evidence when something fails).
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

        async for line_bytes in proc.stdout:
            line = line_bytes.decode(errors="replace")
            if raw is not None:
                raw.append(line)
            yield line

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


def unreadable(provider: str) -> ProviderError:
    """The CLI exited normally but nothing in its output looked like an answer.

    This is how a change to the CLI's output format shows up, so say so rather than
    returning an empty reply.
    """
    name = "Claude Code" if provider == "claude" else "Codex"
    return ProviderError(
        provider,
        f"{name} finished, but the app couldn't find a reply in its output. Its output format may have "
        f"changed in a recent update. Run ./council check to diagnose.",
    )


def _parse_json_line(line: str) -> Optional[Dict[str, Any]]:
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


CLAUDE_WEB_TOOLS = "WebSearch,WebFetch"


def claude_command(cfg: ProviderConfig, system: str, web: bool = False) -> List[str]:
    cmd = [
        cfg.command,
        "-p",
        "--input-format", "stream-json",  # the prompt goes in as a message, so images can ride along
        "--output-format", "stream-json",
        "--include-partial-messages",
        "--verbose",
        # Only the web tools when web access is on, otherwise no tools at all. Never file or
        # shell tools, no MCP servers, no user/project settings or hooks.
        "--tools", CLAUDE_WEB_TOOLS if web else "",
    ]
    if web:
        # Pre-approve the web tools; in -p mode anything needing approval would be refused.
        cmd += ["--allowedTools", CLAUDE_WEB_TOOLS.replace(",", " ")]
    cmd += [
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


Image = tuple  # (path, mime)


def claude_input(prompt: str, images: Optional[List[Image]] = None) -> str:
    """One stream-json user message: the images as base64 blocks, then the prompt text."""
    blocks: List[Dict[str, Any]] = [
        {"type": "image", "source": {"type": "base64", "media_type": mime,
                                     "data": base64.b64encode(Path(path).read_bytes()).decode()}}
        for path, mime in images or []
    ]
    blocks.append({"type": "text", "text": prompt})
    return json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}) + "\n"


async def stream_claude(
    prompt: str,
    *,
    system: str,
    cfg: ProviderConfig,
    cwd: str,
    env: Optional[Dict[str, str]] = None,
    web: bool = False,
    images: Optional[List[Image]] = None,
    raw: Optional[List[str]] = None,
) -> AsyncIterator[StreamEvent]:
    """Stream text deltas and web activity from Claude Code, then a Final with the reply.

    The Final text is Claude's last message only, so narration before a tool call
    ("let me look that up") does not end up in the answer.
    """
    cmd = claude_command(cfg, system, web)
    started = time.perf_counter()
    parts: List[str] = []
    meta: Dict[str, Any] = {"model": cfg.model}
    result_text: Optional[str] = None

    stdin = claude_input(prompt, images)
    async with aclosing(_stream_process("claude", cmd, stdin, cwd, env or child_env(), raw)) as lines:
        async for line in lines:
            event = _parse_json_line(line)
            if event is None:
                continue
            kind = event.get("type")
            if kind == "system" and event.get("subtype") == "init":
                meta["model"] = event.get("model") or meta["model"]
                # What Claude Code says about itself; the health check verifies both.
                meta["auth"] = event.get("apiKeySource")
                meta["tools"] = event.get("tools")
            elif kind == "stream_event":
                inner = event.get("event") or {}
                delta = inner.get("delta") or {}
                if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    text = clean_text(delta.get("text", ""))
                    if text:
                        parts.append(text)
                        yield TextDelta(text)
            elif kind == "assistant":
                for block in (event.get("message") or {}).get("content") or []:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    tool_input = block.get("input") or {}
                    if block.get("name") == "WebSearch" and tool_input.get("query"):
                        yield Activity("search", str(tool_input["query"]))
                    elif block.get("name") == "WebFetch" and tool_input.get("url"):
                        yield Activity("fetch", str(tool_input["url"]))
            elif kind == "result":
                if event.get("is_error"):
                    detail = event.get("result") or event.get("subtype") or "unknown error"
                    raise ProviderError("claude", str(detail))
                if isinstance(event.get("result"), str):
                    result_text = event["result"]
                meta["usage"] = event.get("usage")

    meta["duration_seconds"] = time.perf_counter() - started
    final = sanitize_provider_output(result_text if result_text is not None else "".join(parts))
    if not final:
        raise unreadable("claude")
    yield Final(final, meta)


# Codex features switched off on every call. The read-only sandbox only blocks writes: with the
# shell tool, code mode or a JavaScript MCP server, GPT could still read any file on the machine
# (SSH keys, shell profiles, Codex's own login). The others would reach past the app's web-only
# lockdown in other ways: ChatGPT apps and plugins (the user's connected accounts), the user's
# Codex hooks, browser and computer use, reading images from disk, image generation and helper
# agents. Web search is controlled separately by --search. Code mode stays on: Codex now routes
# every tool call, web search included, through its isolated JavaScript runner, which has no file,
# shell or network access of its own and can only call the tools left above. Some features report
# themselves on whatever we ask (unified_exec does), so the health check's file-read probe is the
# real proof.
CODEX_DISABLED_FEATURES = (
    "shell_tool", "unified_exec", "view_image", "apps", "plugins", "remote_plugin",
    "hooks", "browser_use", "browser_use_external", "computer_use", "in_app_browser", "image_generation",
    "multi_agent", "goals", "sleep_tool", "tool_suggest", "skill_mcp_dependency_install",
    "external_agent_memory_import",
)

# `-c mcp_servers={}` does not remove servers defined in the user's Codex config: the override is
# merged, not replaced. Each server has to be switched off by name, and a name is only safe to put
# in a -c key if it is plain (Codex refuses quoted keys there). The list is taken with the features
# above already off, which drops servers that plugins add; naming one of those would leave a
# half-defined entry that stops Codex loading its config.
_PLAIN_MCP_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


def _codex_disable_flags() -> List[str]:
    return [arg for feature in CODEX_DISABLED_FEATURES for arg in ("--disable", feature)]


async def codex_mcp_servers(cfg: ProviderConfig, cwd: str, env: Optional[Dict[str, str]] = None) -> List[str]:
    """The name of every MCP server Codex would load, so each can be switched off.

    Fails closed: if the list can't be read, or a name can't be switched off safely, the call is
    refused rather than run with servers that might give the model file or shell access.
    """
    def refuse(why: str) -> ProviderError:
        return ProviderError("codex", f"Refusing to run: couldn't confirm Codex's MCP servers are off ({why}).")

    # A plain subprocess in a thread: quick, and nothing is left behind if the caller is cancelled.
    try:
        proc = await asyncio.to_thread(
            subprocess.run, [cfg.command, *_codex_disable_flags(), "mcp", "list", "--json"], capture_output=True, cwd=cwd,
            env=env or child_env(), timeout=30)
    except FileNotFoundError:
        raise ProviderError("codex", f"Command not found: {cfg.command}")
    except subprocess.TimeoutExpired:
        raise refuse("`codex mcp list` timed out")
    out, err = proc.stdout, proc.stderr
    if proc.returncode != 0:
        raise refuse(f"`codex mcp list` failed: {sanitize_provider_output(err.decode(errors='replace'))[:200]}")
    try:
        names = [str(server["name"]) for server in json.loads(out)]
    except (ValueError, TypeError, KeyError):
        raise refuse("`codex mcp list --json` printed something unexpected")
    odd = [n for n in names if not _PLAIN_MCP_NAME.match(n)]
    if odd:
        raise refuse(f"server names that can't be switched off by flag: {odd}")
    return names


def codex_command(cfg: ProviderConfig, cwd: str, web: bool = False,
                  images: Optional[List[Image]] = None, mcp_servers: Sequence[str] = ()) -> List[str]:
    # --search is a top-level flag: it must come before the exec subcommand.
    cmd = [cfg.command] + (["--search"] if web else []) + [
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
    cmd += _codex_disable_flags()
    cmd += ["--no-subagents"]
    for name in mcp_servers:
        cmd += ["-c", f"mcp_servers.{name}.enabled=false"]
    if cfg.model:
        cmd += ["-m", cfg.model]
    if cfg.effort:
        cmd += ["-c", f'model_reasoning_effort="{cfg.effort}"']
    for path, _mime in images or []:
        cmd += ["-i", str(path)]
    # "--" stops -i (which takes several values) from swallowing "-", the prompt-from-stdin marker.
    cmd += ["--", "-"]
    return cmd


def codex_effective_model(cfg: ProviderConfig, codex_home: Optional[Path] = None) -> Optional[str]:
    """The model and reasoning effort Codex will use, as a display string like "gpt-6-sol (medium)".

    `codex exec --json` never reports the model, so this mirrors Codex's own resolution:
    our explicit settings first, then the active profile in ~/.codex/config.toml, then its
    top-level defaults. Read on every call so edits to the Codex config show up immediately.
    """
    model, effort = cfg.model, cfg.effort
    if model is None or effort is None:
        home = codex_home or Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        try:
            data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        profile = data.get("profiles", {}).get(data.get("profile", ""), {})
        for layer in (profile, data):
            if model is None and isinstance(layer.get("model"), str):
                model = layer["model"]
            if effort is None and isinstance(layer.get("model_reasoning_effort"), str):
                effort = layer["model_reasoning_effort"]
    if model and effort:
        return f"{model} ({effort})"
    return model


_CODEX_PAGE_VIEW = re.compile(r"view\d+$")


def _codex_web_activity(item: Dict[str, Any], pages_seen: set) -> List[Activity]:
    """The searches and page reads in one Codex web_search item.

    A search action can carry several queries, and each is a search. Page reads are judged
    from the item's results, not its action name: Codex marks a document it actually opened
    with a reference ending in "view<n>" (search snippets end in "search<n>" or "news<n>"),
    whether the action is open_page, find_in_page, search or "other". Views that failed have
    no URL and don't count, and a page counts once however often it is viewed. Deep research
    judges depth from these counts, so they must neither miss reading nor inflate it. Older
    Codex versions sent no results; there, only an open_page action with a URL is a page read.
    """
    out: List[Activity] = []
    action = item.get("action") or {}
    if action.get("type") == "search":
        queries = [q for q in action.get("queries") or [] if isinstance(q, str) and q.strip()]
        if not queries and (action.get("query") or item.get("query")):
            queries = [str(action.get("query") or item.get("query"))]
        out += [Activity("search", q) for q in queries]
    urls = [r.get("url") for r in item.get("results") or []
            if isinstance(r, dict) and _CODEX_PAGE_VIEW.search(str(r.get("ref_id") or "")) and r.get("url")]
    if action.get("type") == "open_page" and action.get("url"):
        urls.append(action["url"])
    for url in urls:
        if url not in pages_seen:
            pages_seen.add(url)
            out.append(Activity("fetch", str(url)))
    return out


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
    web: bool = False,
    images: Optional[List[Image]] = None,
    raw: Optional[List[str]] = None,
) -> AsyncIterator[StreamEvent]:
    """Codex exec reports whole messages, not token deltas; each one is yielded as it completes.

    Messages in the "commentary" phase are narration between steps and are left out.
    """
    servers = await codex_mcp_servers(cfg, cwd, env)
    cmd = codex_command(cfg, cwd, web, images, servers)
    started = time.perf_counter()
    parts: List[str] = []
    meta: Dict[str, Any] = {"model": codex_effective_model(cfg)}
    full_prompt = f"{system}\n\n{prompt}"
    pages_seen: set = set()

    async with aclosing(_stream_process("codex", cmd, full_prompt, cwd, env or child_env(), raw)) as lines:
        async for line in lines:
            event = _parse_json_line(line)
            if event is None:
                continue
            kind = event.get("type")
            if kind == "item.completed":
                item = event.get("item") or {}
                # "error" items are config deprecation warnings and are not fatal
                if item.get("type") == "web_search":
                    for activity in _codex_web_activity(item, pages_seen):
                        yield activity
                elif item.get("type") == "agent_message" and item.get("phase") != "commentary":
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
    final = sanitize_provider_output("".join(parts))
    if not final:
        raise unreadable("codex")
    yield Final(final, meta)


async def cli_version(command: str) -> Optional[str]:
    """`<command> --version`, or None if it can't be run."""
    try:
        proc = await asyncio.create_subprocess_exec(
            command, "--version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env=child_env())
    except OSError:
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return None
    text = sanitize_provider_output(out.decode(errors="replace"))
    return text.splitlines()[0] if text else None


SPEAKERS = ("claude", "gpt")


def stream_speaker(speaker: str, prompt: str, *, system: str, claude: ProviderConfig,
                   codex: ProviderConfig, cwd: str, web: bool = False,
                   images: Optional[List[Image]] = None) -> AsyncIterator[StreamEvent]:
    if speaker == "claude":
        return stream_claude(prompt, system=system, cfg=claude, cwd=cwd, web=web, images=images)
    if speaker == "gpt":
        return stream_codex(prompt, system=system, cfg=codex, cwd=cwd, web=web, images=images)
    raise ValueError(f"Unknown speaker: {speaker}")
