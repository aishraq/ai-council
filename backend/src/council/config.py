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
class ResearchConfig:
    """Deep research settings. The depth thresholds are starting values, to be tuned from live runs."""

    # Reasoning effort for research calls (passed as each CLI's own effort setting).
    effort: str | None = "high"
    # A sub-question's findings count as deep enough once all three are met, summed over its passes.
    min_searches: int = 5
    min_pages: int = 4
    min_sites: int = 3
    # Times a shallow sub-question is sent back before its findings are accepted as they are.
    max_pushes: int = 2
    # Seconds before a research call counts as failed.
    call_timeout: float = 900
    # Research calls running at once for each model.
    max_parallel_per_model: int = 2
    # Prompt budget in characters, about a quarter of that in tokens; GPT's window is the binding limit.
    budget_chars: int = 600_000
    transcript_chars: int = 100_000
    findings_chars: int = 12_000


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
    research: ResearchConfig = field(default_factory=ResearchConfig)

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

    research = data.get("research", {})
    if isinstance(research, dict):
        for name, current in vars(settings.research).items():
            value = research.get(name)
            if name == "effort" and isinstance(value, str):
                settings.research.effort = value or None
            elif isinstance(value, (int, float)) and not isinstance(value, bool) and name != "effort":
                setattr(settings.research, name, type(current)(value))
    return settings
