"""The health check, run against the fake CLIs, including fakes that changed under us."""

import asyncio
import io
import json

import pytest

from council.check import read_checked_versions, run_check
from council.config import ProviderConfig
from council.exceptions import ProviderError
from council.providers import stream_claude, stream_codex

from .conftest import FAKE_CLAUDE, FAKE_CODEX


def run(settings):
    out = io.StringIO()
    code = asyncio.run(run_check(settings, out=out))
    return code, out.getvalue()


@pytest.fixture
def codex_config(isolated_codex_home):
    (isolated_codex_home / "config.toml").write_text('model = "gpt-fake"\n')


def test_check_passes_and_records_versions(settings, codex_config):
    code, out = run(settings)
    assert code == 0, out
    assert "✗" not in out and "All checks passed" in out
    recorded = read_checked_versions(settings)
    assert recorded["claude"] == "1.0.0 (Claude Code)" and recorded["codex"] == "codex-cli 9.9.9"
    assert not (settings.data_dir / "diagnostics").exists()


def test_format_change_fails_with_saved_raw_output(settings, codex_config, monkeypatch):
    monkeypatch.setenv("FAKE_FORMAT_CHANGE", "1")
    code, out = run(settings)
    assert code == 1
    assert "✗ reply" in out and "/council-doctor" in out
    assert read_checked_versions(settings) is None  # a failing check never clears the notice

    [folder] = (settings.data_dir / "diagnostics").iterdir()
    summary = json.loads((folder / "summary.json").read_text())
    assert summary["versions"]["codex"] == "codex-cli 9.9.9"
    log = (folder / "codex-reply.log").read_text()
    assert "output format may have changed" in log
    assert '"assistant_text"' in log  # the raw event the parser didn't recognise is the evidence


def test_lockdown_and_billing_problems_fail(settings, codex_config, monkeypatch):
    monkeypatch.setenv("FAKE_TOOLS", "Bash,Read")
    monkeypatch.setenv("FAKE_AUTH", "ANTHROPIC_API_KEY")
    monkeypatch.setenv("FAKE_CODEX_LOGIN", "Logged in using an API key")
    code, out = run(settings)
    assert code == 1
    assert "✗ subscription: Auth source is 'ANTHROPIC_API_KEY'" in out
    assert "✗ no tools when web is off" in out
    assert "✗ only web tools when web is on" in out
    assert out.count("✗ subscription") == 2


def test_missing_model_name_only_warns(settings, monkeypatch):
    code, out = run(settings)
    assert code == 0
    assert "! model name" in out


# the in-app safeguard: an unreadable reply is an error, not an empty bubble


@pytest.mark.parametrize("stream,command", [(stream_claude, FAKE_CLAUDE), (stream_codex, FAKE_CODEX)])
def test_unreadable_output_is_an_error(tmp_path, monkeypatch, stream, command):
    monkeypatch.setenv("FAKE_FORMAT_CHANGE", "1")

    async def collect():
        return [e async for e in stream("hi", system="s", cfg=ProviderConfig(command=command), cwd=str(tmp_path))]

    with pytest.raises(ProviderError, match="output format may have changed"):
        asyncio.run(collect())


def test_health_reports_changed_versions(client, settings):
    versions = client.get("/api/health").json()["versions"]
    assert versions["installed"] == {"claude": "1.0.0 (Claude Code)", "codex": "codex-cli 9.9.9"}
    assert versions["changed"] == ["claude", "codex"]  # never checked

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "cli-versions.json").write_text(
        json.dumps({"claude": "1.0.0 (Claude Code)", "codex": "codex-cli 9.8.0"}))
    assert client.get("/api/health").json()["versions"]["changed"] == ["codex"]
