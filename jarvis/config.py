"""Nustatymai skaitomi iš .env failo (raktai niekada nerašomi kode)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
MIN_TOKEN_LENGTH = 24


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    token: str
    model: str
    host: str
    port: int
    apps_file: Path
    log_file: Path


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else ROOT / p


def load_settings(env_file: Path | None = None) -> Settings:
    load_dotenv(env_file or ROOT / ".env")

    token = os.environ.get("JARVIS_TOKEN", "").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        raise ConfigError(
            f"JARVIS_TOKEN .env faile nenustatytas arba per trumpas (bent {MIN_TOKEN_LENGTH} simboliai). "
            'Sugeneruokite: python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )

    return Settings(
        token=token,
        model=os.environ.get("JARVIS_MODEL", "claude-opus-5-5"),
        host=os.environ.get("JARVIS_HOST", "127.0.0.1"),
        port=int(os.environ.get("JARVIS_PORT", "8765")),
        apps_file=_path(os.environ.get("JARVIS_APPS_FILE", "config/apps.json")),
        log_file=_path(os.environ.get("JARVIS_LOG_FILE", "logs/actions.jsonl")),
    )
