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
    brain: str
    model: str
    host: str
    port: int
    apps_file: Path
    log_file: Path
    sites_file: Path = ROOT / "config" / "sites.json"
    # Atmintis ir priminimai (None – šalia žurnalo, patogu testams)
    data_dir: Path | None = None
    city: str = "Vilnius"
    morning_at: str = ""  # HH:MM – kasdien tuo metu pasakyti rytinę santrauką; tuščia – išjungta
    raid_file: Path = ROOT / "config" / "raid.json"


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

    brain = os.environ.get("JARVIS_BRAIN", "pro").strip().lower()
    if brain not in ("pro", "api"):
        raise ConfigError("JARVIS_BRAIN turi būti 'pro' (Claude planas) arba 'api' (API kreditai).")
    if brain == "api" and not os.environ.get("ANTHROPIC_API_KEY"):
        raise ConfigError("JARVIS_BRAIN=api, bet .env faile nėra ANTHROPIC_API_KEY.")

    return Settings(
        token=token,
        brain=brain,
        model=os.environ.get("JARVIS_MODEL", "claude-opus-5-5"),
        host=os.environ.get("JARVIS_HOST", "127.0.0.1"),
        port=int(os.environ.get("JARVIS_PORT", "8765")),
        apps_file=_path(os.environ.get("JARVIS_APPS_FILE", "config/apps.json")),
        log_file=_path(os.environ.get("JARVIS_LOG_FILE", "logs/actions.jsonl")),
        sites_file=_path(os.environ.get("JARVIS_SITES_FILE", "config/sites.json")),
        data_dir=_path(os.environ.get("JARVIS_DATA_DIR", "data")),
        city=os.environ.get("JARVIS_CITY", "Vilnius").strip() or "Vilnius",
        morning_at=os.environ.get("JARVIS_MORNING", "").strip(),
        raid_file=_path(os.environ.get("JARVIS_RAID_FILE", "config/raid.json")),
    )
