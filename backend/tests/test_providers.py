import asyncio
import time

import pytest

from council.config import ProviderConfig
from council.exceptions import ProviderError
from council.providers import (
    Final,
    TextDelta,
    child_env,
    claude_command,
    clean_text,
    codex_command,
    stream_claude,
    stream_codex,
)

from .conftest import FAKE_CLAUDE, FAKE_CODEX


async def collect(stream):
    return [event async for event in stream]


def test_child_env_strips_api_keys_and_nested_session_vars():
    env = child_env({
        "PATH": "/usr/bin",
        "HOME": "/Users/x",
        "ANTHROPIC_API_KEY": "secret",
        "OPENAI_API_KEY": "secret",
        "CLAUDECODE": "1",
        "CLAUDE_CODE_SESSION_ID": "abc",
    })
    assert env == {"PATH": "/usr/bin", "HOME": "/Users/x"}


def test_clean_text_keeps_whitespace_but_drops_control_codes():
    assert clean_text("\x1b[31mred\x1b[0m  \n") == "red  \n"


def test_claude_command_is_read_only():
    cmd = claude_command(ProviderConfig(command="claude", model="opus"), "sys")
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--setting-sources") + 1] == ""
    assert "--no-session-persistence" in cmd
    assert "--dangerously-skip-permissions" not in cmd


def test_codex_command_is_read_only():
    cmd = codex_command(ProviderConfig(command="codex"), "/tmp/sandbox")
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert "--ephemeral" in cmd
    assert "mcp_servers={}" in cmd
    assert cmd[cmd.index("-C") + 1] == "/tmp/sandbox"
    assert cmd[-1] == "-"


def test_stream_claude_yields_deltas_then_final(tmp_path):
    events = asyncio.run(collect(stream_claude(
        "hi", system="sys", cfg=ProviderConfig(command=FAKE_CLAUDE), cwd=str(tmp_path))))
    deltas = [e.text for e in events if isinstance(e, TextDelta)]
    assert deltas == ["Hello ", "from ", "fake ", "Claude."]
    assert isinstance(events[-1], Final)
    assert events[-1].text == "Hello from fake Claude."
    assert events[-1].meta["model"] == "claude-fake-1"


def test_stream_claude_reports_result_error(tmp_path):
    with pytest.raises(ProviderError, match="fake claude failure"):
        asyncio.run(collect(stream_claude(
            "FAIL", system="sys", cfg=ProviderConfig(command=FAKE_CLAUDE), cwd=str(tmp_path))))


def test_stream_claude_reports_crash_with_stderr(tmp_path):
    with pytest.raises(ProviderError, match="fake claude crashed"):
        asyncio.run(collect(stream_claude(
            "CRASH", system="sys", cfg=ProviderConfig(command=FAKE_CLAUDE), cwd=str(tmp_path))))


def test_missing_command_is_a_provider_error(tmp_path):
    with pytest.raises(ProviderError, match="Command not found"):
        asyncio.run(collect(stream_claude(
            "hi", system="sys", cfg=ProviderConfig(command="/nonexistent/claude"), cwd=str(tmp_path))))


def test_stream_codex_ignores_warning_items(tmp_path):
    events = asyncio.run(collect(stream_codex(
        "hi", system="sys", cfg=ProviderConfig(command=FAKE_CODEX), cwd=str(tmp_path))))
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Hello from fake GPT."]
    assert events[-1].text == "Hello from fake GPT."


def test_stream_codex_extracts_nested_error_message(tmp_path):
    with pytest.raises(ProviderError, match="model not supported"):
        asyncio.run(collect(stream_codex(
            "FAIL", system="sys", cfg=ProviderConfig(command=FAKE_CODEX), cwd=str(tmp_path))))


def test_cancelling_a_stream_terminates_the_process_quickly(tmp_path):
    async def run():
        got = []

        async def consume():
            async for event in stream_codex("SLOW", system="sys", cfg=ProviderConfig(command=FAKE_CODEX),
                                            cwd=str(tmp_path)):
                got.append(event)

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.5)
        started = time.perf_counter()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return time.perf_counter() - started

    assert asyncio.run(run()) < 3
