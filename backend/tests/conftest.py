from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from council.config import ProviderConfig, Settings
from council.server import create_app

FAKES = Path(__file__).parent / "fakes"
FAKE_CLAUDE = str(FAKES / "fake_claude.py")
FAKE_CODEX = str(FAKES / "fake_codex.py")


@pytest.fixture(autouse=True)
def isolated_codex_home(tmp_path, monkeypatch):
    """Keep tests from reading the real ~/.codex/config.toml."""
    home = tmp_path / "codex-home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    return home


@pytest.fixture
def settings(tmp_path):
    return Settings(
        data_dir=tmp_path / "data",
        static_dir=tmp_path / "dist",
        allowed_hosts=frozenset({"127.0.0.1", "localhost", "::1", "testserver"}),
        claude=ProviderConfig(command=FAKE_CLAUDE, model="sonnet"),
        codex=ProviderConfig(command=FAKE_CODEX),
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c
