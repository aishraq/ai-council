from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]


CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ai_council"
CONFIG_PATH = CONFIG_DIR / "config.toml"

# backend/src/council/config.py -> repo root is three levels above the package
REPO_ROOT = Path(__file__).resolve().parents[3]


@dataclass
class ProviderConfig:
    command: str
    # None means "let the CLI use its own configured default"
    model: str | None = None
    effort: str | None = None


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: REPO_ROOT / "data")
    # The built frontend; served at / when it exists (`npm run build` in frontend/).
    static_dir: Path = field(default_factory=lambda: REPO_ROOT / "frontend" / "dist")
    host: str = "127.0.0.1"
    port: int = 8787
    # Host names the server answers to. Anything else is refused, which blocks DNS-rebinding
    # attacks (a website pointing its own domain at 127.0.0.1 to read or drive the app).
    allowed_hosts: frozenset = frozenset({"127.0.0.1", "localhost", "::1"})
    claude: ProviderConfig = field(default_factory=lambda: ProviderConfig(command="claude", model="opus"))
    codex: ProviderConfig = field(default_factory=lambda: ProviderConfig(command="codex"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "council.sqlite3"

    @property
    def attachments_dir(self) -> Path:
        return self.data_dir / "attachments"


def _apply_provider(target: ProviderConfig, raw: object) -> None:
    if not isinstance(raw, dict):
        return
    if isinstance(raw.get("command"), str):
        target.command = raw["command"]
    if isinstance(raw.get("model"), str):
        target.model = raw["model"] or None
    if isinstance(raw.get("effort"), str):
        target.effort = raw["effort"] or None


def load_settings(path: Optional[Path] = None) -> Settings:
    """Defaults, overridden by ~/.config/ai_council/config.toml (or $AI_COUNCIL_CONFIG) if it exists."""
    path = path or Path(os.environ.get("AI_COUNCIL_CONFIG", CONFIG_PATH))
    settings = Settings()
    if tomllib is None or not path.exists():
        return settings

    with path.open("rb") as f:
        data = tomllib.load(f)

    server = data.get("server", {})
    if isinstance(server.get("data_dir"), str):
        settings.data_dir = Path(server["data_dir"]).expanduser()
    if isinstance(server.get("port"), int):
        settings.port = server["port"]

    providers = data.get("providers", {})
    _apply_provider(settings.claude, providers.get("claude"))
    _apply_provider(settings.codex, providers.get("codex"))
    return settings
