"""Configuration loading. Secrets are read only from the environment."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass
class Settings:
    raw: dict[str, Any]
    root: Path

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def tz(self) -> str:
        return self.raw.get("timezone", "Asia/Amman")

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def run_dir(self) -> Path:
        return self.root / ".run"

    @property
    def repo_url(self) -> str | None:
        repo = os.environ.get("GITHUB_REPOSITORY") or os.environ.get("CDI_REPOSITORY")
        return f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}" if repo else None

    @staticmethod
    def secret_values() -> list[str]:
        names = ("SMTP_PASSWORD", "SMTP_USERNAME", "ANTHROPIC_API_KEY", "GITHUB_TOKEN", "SMTP_HOST", "EMAIL_TO", "EMAIL_FROM")
        return [v for v in (os.environ.get(n, "") for n in names) if len(v) >= 6]


def load_settings(root: Path | None = None) -> Settings:
    root = root or ROOT
    _load_dotenv(root / ".env")
    raw = yaml.safe_load((root / "config" / "settings.yaml").read_text(encoding="utf-8")) or {}
    return Settings(raw=raw, root=root)
