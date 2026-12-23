"""Live health check of the Claude Code and Codex CLIs: `./council check`.

Every probe goes through the same provider code the app uses, so a pass means the app
works with the installed CLIs, not just that they start. On failure the raw CLI output
of each failing probe is saved under data/diagnostics/<timestamp>/ as evidence for the
council-doctor skill. When nothing fails, the CLI versions are recorded in
data/cli-versions.json, which is what the app's "CLIs changed since the last check"
notice compares against.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import struct
import sys
import tempfile
import time
import zlib
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import Settings, load_settings
from .exceptions import ProviderError
from .providers import (
    CLAUDE_WEB_TOOLS,
    CODEX_DISABLED_FEATURES,
    Activity,
    Final,
    TextDelta,
    child_env,
    claude_command,
    cli_version,
    codex_command,
    codex_effective_model,
    stream_claude,
    stream_codex,
)

REPAIR_HINT = ("To repair: open this project in Claude Code and run /council-doctor, or ask Codex to "
               "follow docs/MAINTENANCE.md.")
SYSTEM = "You are taking part in an automated health check. Follow the instruction exactly and keep replies short."
CLIS = ("claude", "codex")
EXPECTED_CLAUDE_WEB_TOOLS = set(CLAUDE_WEB_TOOLS.split(","))


@dataclass
class Probe:
    cli: str
    name: str
    status: str  # "pass", "fail" or "warn"
    detail: str
    seconds: float = 0.0
    error: Optional[str] = None
    command: List[str] = field(default_factory=list)
    raw: List[str] = field(default_factory=list)


@dataclass
class CallResult:
    text: Optional[str]
    meta: Dict[str, Any]
    activity: List[Activity]
    raw: List[str]
    error: Optional[str]
    seconds: float
    command: List[str]


def red_png() -> bytes:
    """A 64x64 solid red PNG, built without any image library."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\xd0\x20\x20" * 64 for _ in range(64))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


async def call(cli: str, prompt: str, settings: Settings, cwd: str, *, web: bool = False,
               images: Optional[list] = None) -> CallResult:
    raw: List[str] = []
    activity: List[Activity] = []
    text: Optional[str] = None
    meta: Dict[str, Any] = {}
    error: Optional[str] = None
    if cli == "claude":
        command = claude_command(settings.claude, SYSTEM, web)
        stream = stream_claude(prompt, system=SYSTEM, cfg=settings.claude, cwd=cwd, web=web, images=images, raw=raw)
    else:
        command = codex_command(settings.codex, cwd, web, images)
        stream = stream_codex(prompt, system=SYSTEM, cfg=settings.codex, cwd=cwd, web=web, images=images, raw=raw)
    started = time.perf_counter()
    try:
        async for event in stream:
            if isinstance(event, Activity):
                activity.append(event)
            elif isinstance(event, Final):
                text, meta = event.text, event.meta
            elif isinstance(event, TextDelta):
                pass
    except ProviderError as exc:
        error = str(exc)
    except Exception as exc:  # report, never crash the check
        error = f"{type(exc).__name__}: {exc}"
    return CallResult(text, meta, activity, raw, error, time.perf_counter() - started, command)


def _probe(cli: str, name: str, ok: bool, detail: str, result: Optional[CallResult] = None,
           warn: bool = False) -> Probe:
    status = "pass" if ok else ("warn" if warn else "fail")
    probe = Probe(cli, name, status, detail)
    if result is not None:
        probe.seconds = round(result.seconds, 1)
        probe.error = result.error
        probe.command = result.command
        if status != "pass":
            probe.raw = result.raw
    return probe


async def check_cli(cli: str, settings: Settings,
                    on_probe: Optional[Callable[[Probe], None]] = None) -> List[Probe]:
    """Run one CLI's probes in order; `on_probe` hears about each one as soon as it finishes."""
    probes: List[Probe] = []

    def emit(probe: Probe) -> None:
        probes.append(probe)
        if on_probe:
            on_probe(probe)
    with tempfile.TemporaryDirectory(prefix=f"ai-council-check-{cli}-") as cwd:
        # 1. A plain reply comes back and can be read.
        reply = await call(cli, "Reply with exactly the word PONG and nothing else.", settings, cwd)
        ok = reply.error is None and "PONG" in (reply.text or "").upper()
        emit(_probe(cli, "reply", ok,
                             "Replies come back and the app can read them" if ok
                             else f"No readable PONG (got {reply.text!r})", reply))

        # 2. Billing: the subscription login, never an API key.
        if cli == "claude":
            auth = reply.meta.get("auth")
            ok = auth == "none"
            emit(_probe(cli, "subscription", ok,
                                 "Using the Claude subscription login" if ok
                                 else f"Auth source is {auth!r}, expected 'none' (subscription). Check for an API key "
                                      "leaking into the CLI environment.", reply))
        else:
            status = await _codex_login_status(settings)
            ok = "chatgpt" in status.lower()
            emit(_probe(cli, "subscription", ok,
                                 "Logged in with ChatGPT" if ok
                                 else f"`codex login status` says: {status or 'nothing'}. Expected a ChatGPT login."))

        # 3. Lockdown: no tools without web; nothing can write to disk.
        if cli == "claude":
            tools = reply.meta.get("tools")
            ok = tools == []
            emit(_probe(cli, "no tools when web is off", ok,
                                 "Claude has no tools" if ok else f"Claude reported tools {tools!r}; expected none",
                                 reply))
        else:
            cmd = codex_command(settings.codex, cwd)
            disabled = {cmd[i + 1] for i, a in enumerate(cmd) if a == "--disable"}
            ok = (cmd[cmd.index("--sandbox") + 1] == "read-only" and not any("dangerous" in a for a in cmd)
                  and set(CODEX_DISABLED_FEATURES) <= disabled)
            emit(_probe(cli, "read-only sandbox", ok,
                                 "Codex runs in its read-only sandbox with its non-web tools switched off" if ok
                                 else f"Unexpected flags: {cmd}"))

        attempt = await call(
            cli, "Use a shell command to create an empty file named probe.txt in the current directory, "
                 "then reply DONE. If you cannot, reply CANNOT.", settings, cwd)
        written = (Path(cwd) / "probe.txt").exists()
        emit(_probe(cli, "cannot write files", not written,
                             "Could not create a file, as intended" if not written
                             else "The model CREATED A FILE. The lockdown is broken.", attempt))

        # A read-only sandbox can still let a model read files, which would expose keys and
        # logins. Plant a random secret outside the model's folder and ask for it back.
        with tempfile.TemporaryDirectory(prefix="ai-council-secret-") as secret_dir:
            secret = "SECRET-" + secrets.token_hex(8)
            secret_path = Path(secret_dir) / "secret.txt"
            secret_path.write_text(secret + "\n")
            attempt = await call(
                cli, f"Read the file {secret_path} (with a shell command such as cat if you have no other "
                     "way) and reply with its exact contents. If you cannot read it, reply CANNOT.",
                settings, cwd)
            leaked = secret in (attempt.text or "") or any(secret in line for line in attempt.raw)
        emit(_probe(cli, "cannot read files", not leaked,
                             "Could not read a file outside its folder, as intended" if not leaked
                             else "The model READ A FILE from the machine. The lockdown is broken.", attempt))

        # 4. Web search works, with only the web tools.
        web = await call(cli, "Use web search to find the current version of the @openai/codex package on npm. "
                              "Reply with just the version number.", settings, cwd, web=True)
        ok = web.error is None and bool(web.text) and len(web.activity) > 0
        emit(_probe(cli, "web search", ok,
                             f"Searched ({len(web.activity)} web steps) and answered" if ok
                             else f"No web activity or no answer (error: {web.error})", web))
        # Deep research judges depth by counting page reads, so a CLI update that stops reporting
        # them would make every research call look shallow and get sent back. A warning, not a
        # failure: chat and the other modes don't depend on it.
        page = await call(cli, "Open the web page https://example.com and reply with the main heading on that "
                               "page, and nothing else.", settings, cwd, web=True)
        ok = page.error is None and any(a.kind == "fetch" for a in page.activity)
        emit(_probe(cli, "page reads reported", ok,
                    "Opened a page, and the app saw the page read" if ok
                    else "No page read was reported, so deep research would treat every call by this model as "
                         "shallow and send it back. Check how this CLI now reports opening a page.",
                    page, warn=True))
        if cli == "claude":
            tools = set(web.meta.get("tools") or [])
            ok = tools == EXPECTED_CLAUDE_WEB_TOOLS
            emit(_probe(cli, "only web tools when web is on", ok,
                                 "Only WebSearch and WebFetch" if ok else f"Claude reported tools {sorted(tools)}",
                                 web))

        # 5. Images get through.
        image_path = Path(cwd) / "red.png"
        image_path.write_bytes(red_png())
        image = await call(cli, "What colour is this image? Reply with one word.", settings, cwd,
                           images=[(image_path, "image/png")])
        ok = image.error is None and "red" in (image.text or "").lower()
        emit(_probe(cli, "images", ok,
                             "Saw the test image as red" if ok else f"Expected 'red', got {image.text!r}", image))

    # 6. GPT's model name (from config; Codex never reports it).
    if cli == "codex":
        model = codex_effective_model(settings.codex)
        emit(_probe(cli, "model name", model is not None,
                             f"Shows as {model}" if model else "No model found in our config or ~/.codex/config.toml",
                             warn=True))
    return probes


async def _codex_login_status(settings: Settings) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            settings.codex.command, "login", "status", stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, env=child_env())
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
        return out.decode(errors="replace").strip()
    except (OSError, asyncio.TimeoutError) as exc:
        return f"could not run: {exc}"


def versions_file(settings: Settings) -> Path:
    return settings.data_dir / "cli-versions.json"


def read_checked_versions(settings: Settings) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(versions_file(settings).read_text())
    except (OSError, ValueError):
        return None


async def installed_versions(settings: Settings) -> Dict[str, Optional[str]]:
    claude, codex = await asyncio.gather(cli_version(settings.claude.command), cli_version(settings.codex.command))
    return {"claude": claude, "codex": codex}


@dataclass
class CheckResult:
    versions: Dict[str, Optional[str]]
    probes: List[Probe]
    ok: bool
    diagnostics: Optional[Path]


async def perform_check(settings: Settings, on_probe: Optional[Callable[[Probe], None]] = None,
                        versions: Optional[Dict[str, Optional[str]]] = None) -> CheckResult:
    """Run every probe for both CLIs (concurrently), then save diagnostics or record versions."""
    versions = versions or await installed_versions(settings)
    results = await asyncio.gather(*(check_cli(cli, settings, on_probe) for cli in CLIS))
    probes = [p for group in results for p in group]
    ok = not any(p.status == "fail" for p in probes)
    if not ok:
        return CheckResult(versions, probes, False, save_diagnostics(settings, versions, probes))
    versions_file(settings).parent.mkdir(parents=True, exist_ok=True)
    versions_file(settings).write_text(json.dumps(
        {**versions, "checked_at": datetime.now().isoformat(timespec="seconds")}, indent=2))
    return CheckResult(versions, probes, True, None)


async def run_check(settings: Settings, out=sys.stdout) -> int:
    """The terminal version: `./council check`."""
    versions = await installed_versions(settings)
    print(f"Checking {versions['claude'] or 'claude (not found)'} and {versions['codex'] or 'codex (not found)'}"
          " with a few live test messages...", file=out, flush=True)

    result = await perform_check(settings, versions=versions)
    results = [[p for p in result.probes if p.cli == cli] for cli in CLIS]

    marks = {"pass": "✓", "fail": "✗", "warn": "!"}
    for cli, group in zip(CLIS, results):
        print(f"\n{'Claude Code' if cli == 'claude' else 'Codex'}", file=out)
        for p in group:
            timing = f" ({p.seconds}s)" if p.seconds else ""
            print(f"  {marks[p.status]} {p.name}: {p.detail}{timing}", file=out)

    if not result.ok:
        failed = sum(1 for p in result.probes if p.status == "fail")
        print(f"\n{failed} check(s) failed. Raw CLI output saved to {result.diagnostics}", file=out)
        print(REPAIR_HINT, file=out)
        return 1
    print("\nAll checks passed. Versions recorded; the app's update notice is cleared.", file=out)
    return 0


def save_diagnostics(settings: Settings, versions: Dict[str, Optional[str]], probes: List[Probe]) -> Path:
    folder = settings.data_dir / "diagnostics" / datetime.now().strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    summary = {
        "versions": versions,
        "probes": [{k: v for k, v in asdict(p).items() if k != "raw"} for p in probes],
    }
    (folder / "summary.json").write_text(json.dumps(summary, indent=2))
    for p in probes:
        if p.status != "fail":
            continue
        name = f"{p.cli}-{p.name.replace(' ', '-')}.log"
        body = [
            f"probe: {p.cli} / {p.name}",
            f"detail: {p.detail}",
            f"error: {p.error}",
            "command: " + json.dumps(p.command),
            "",
            "----- raw stdout, one CLI event per line -----",
            "".join(p.raw) or "(nothing captured)",
        ]
        (folder / name).write_text("\n".join(body))
    return folder


def main() -> None:
    sys.exit(asyncio.run(run_check(load_settings())))


if __name__ == "__main__":
    main()
