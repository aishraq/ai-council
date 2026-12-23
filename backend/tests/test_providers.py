import asyncio
import time

import pytest

from council.config import ProviderConfig
from council.exceptions import ProviderError
from council.providers import (
    Activity,
    Final,
    TextDelta,
    child_env,
    claude_command,
    clean_text,
    codex_command,
    codex_effective_model,
    codex_mcp_servers,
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
    # The read-only sandbox only blocks writes, so the shell and every other non-web tool is off too.
    disabled = {cmd[i + 1] for i, a in enumerate(cmd) if a == "--disable"}
    assert {"shell_tool", "unified_exec", "view_image", "apps", "plugins", "hooks", "computer_use"} <= disabled
    assert cmd.index("--disable") < cmd.index("--")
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


def test_codex_model_from_config_profile_and_overrides(isolated_codex_home):
    cfg_file = isolated_codex_home / "config.toml"

    assert codex_effective_model(ProviderConfig(command="codex")) is None

    cfg_file.write_text('model = "gpt-6-sol"\nmodel_reasoning_effort = "medium"\n')
    assert codex_effective_model(ProviderConfig(command="codex")) == "gpt-6-sol (medium)"

    # an active profile wins over the top-level defaults, field by field
    cfg_file.write_text(
        'model = "gpt-6-sol"\nmodel_reasoning_effort = "medium"\nprofile = "deep"\n'
        '[profiles.deep]\nmodel_reasoning_effort = "high"\n'
    )
    assert codex_effective_model(ProviderConfig(command="codex")) == "gpt-6-sol (high)"

    # our own settings win over the Codex config
    assert codex_effective_model(ProviderConfig(command="codex", model="gpt-6-luna")) == "gpt-6-luna (high)"
    assert codex_effective_model(ProviderConfig(command="codex", model="m", effort="low")) == "m (low)"


def test_codex_model_ignores_a_broken_config(isolated_codex_home):
    (isolated_codex_home / "config.toml").write_text("model = [unclosed")
    assert codex_effective_model(ProviderConfig(command="codex", model="gpt-x")) == "gpt-x"


def test_stream_codex_reports_the_effective_model(tmp_path, isolated_codex_home):
    (isolated_codex_home / "config.toml").write_text('model = "gpt-6-sol"\n')
    events = asyncio.run(collect(stream_codex(
        "hi", system="sys", cfg=ProviderConfig(command=FAKE_CODEX), cwd=str(tmp_path))))
    assert events[-1].meta["model"] == "gpt-6-sol"


def test_web_flags_add_only_web_tools():
    cmd = claude_command(ProviderConfig(command="claude"), "sys", web=True)
    assert cmd[cmd.index("--tools") + 1] == "WebSearch,WebFetch"
    assert cmd[cmd.index("--allowedTools") + 1] == "WebSearch WebFetch"
    assert not any(t in " ".join(cmd) for t in ("Bash", "Read", "Edit", "Write"))
    assert "--allowedTools" not in claude_command(ProviderConfig(command="claude"), "sys", web=False)

    codex = codex_command(ProviderConfig(command="codex"), "/tmp/s", web=True)
    assert codex[:3] == ["codex", "--search", "exec"]
    assert "--search" not in codex_command(ProviderConfig(command="codex"), "/tmp/s", web=False)
    assert codex[codex.index("--sandbox") + 1] == "read-only"


def test_stream_claude_reports_web_activity_and_drops_narration(tmp_path):
    events = asyncio.run(collect(stream_claude(
        "SEARCH please", system="sys", cfg=ProviderConfig(command=FAKE_CLAUDE), cwd=str(tmp_path), web=True)))
    assert [(e.kind, e.detail) for e in events if isinstance(e, Activity)] == [
        ("search", "fake query"), ("fetch", "https://example.com/a")]
    assert events[-1].text == "Found it [source](https://example.com/a)."


def test_stream_codex_reports_web_activity_and_skips_commentary(tmp_path):
    events = asyncio.run(collect(stream_codex(
        "SEARCH please", system="sys", cfg=ProviderConfig(command=FAKE_CODEX), cwd=str(tmp_path), web=True)))
    assert [(e.kind, e.detail) for e in events if isinstance(e, Activity)] == [("search", "fake gpt query")]
    assert events[-1].text == "GPT found it."


def test_every_codex_mcp_server_is_switched_off_by_name(monkeypatch):
    # `-c mcp_servers={}` doesn't remove servers from the user's config, so each is named.
    cfg = ProviderConfig(command=str(FAKE_CODEX))
    names = asyncio.run(codex_mcp_servers(cfg, "/tmp"))
    assert names == ["node_repl", "computer-use"]
    cmd = codex_command(cfg, "/tmp/s", mcp_servers=names)
    assert "mcp_servers.node_repl.enabled=false" in cmd and "mcp_servers.computer-use.enabled=false" in cmd
    assert "--no-subagents" in cmd


@pytest.mark.parametrize("env", [
    {"FAKE_CODEX_MCP_FAIL": "1"},
    {"FAKE_CODEX_MCP": "not json"},
    {"FAKE_CODEX_MCP": '[{"name": "odd.name"}]'},
])
def test_codex_refuses_to_run_when_its_mcp_servers_cant_be_switched_off(monkeypatch, env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    async def go():
        async for _ in stream_codex("hi", system="s", cfg=ProviderConfig(command=str(FAKE_CODEX)), cwd="/tmp"):
            pass

    with pytest.raises(ProviderError, match="Refusing to run"):
        asyncio.run(go())
