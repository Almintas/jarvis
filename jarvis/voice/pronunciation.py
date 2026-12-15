"""Tarimo žodynas: žodžiai, kuriuos lietuviškas balsas taria keistai, prieš įgarsinimą pakeičiami
užrašu, kurį jis taria teisingai (pvz. „Raid“ -> „Reid“). Galioja tik lietuviškam balsui.

Savus pakeitimus įrašykite į data/tarimas.json, pvz. {"Raid": "Reid", "Siurbikas": "Siurbìkas"}.
Jie papildo (arba pakeičia) numatytuosius; failas perskaitomas iš naujo, kai pasikeičia.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from ..config import ROOT

log = logging.getLogger("jarvis.voice")

FILE = "tarimas.json"

# Angliški pavadinimai, kuriuos lietuviškas balsas skaito raidėmis. Pakeitimas veikia ir su galūnėmis
# („YouTube'e“ -> „Jutūb'e“), nes keičiamas tik pats žodis.
DEFAULTS: dict[str, str] = {
    "Raid": "Reid",
    "YouTube": "Jutūb",
    "Spotify": "Spotifai",
    "Netflix": "Netfliks",
    "Chrome": "Kroum",
    "Google": "Gūgl",
    "Windows": "Vindous",
    "Discord": "Diskord",
    "Steam": "Stym",
    "WhatsApp": "Vatsap",
    "iPhone": "Aifon",
    "WiFi": "vaifai",
    "Wi-Fi": "vaifai",
    "OK": "okei",
}


def _file() -> Path:
    data = Path(os.environ.get("JARVIS_DATA_DIR", "data").strip() or "data")
    return (data if data.is_absolute() else ROOT / data) / FILE


class Pronunciation:
    def __init__(self, path: Path | None = None, defaults: dict[str, str] | None = None):
        self.path = path
        self.defaults = DEFAULTS if defaults is None else defaults
        self._mtime: float | None = None
        self._pattern: re.Pattern | None = None
        self._map: dict[str, str] = {}
        self._build({})

    def _build(self, user: dict[str, str]) -> None:
        merged = {**self.defaults, **user}
        self._map = {k.lower(): v for k, v in merged.items() if k.strip()}
        words = sorted(self._map, key=len, reverse=True)  # ilgesni pirmi („Wi-Fi“ prieš „Wi“)
        self._pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(w) for w in words) + r")(?!\w)",
                                   re.IGNORECASE) if words else None

    def _reload(self) -> None:
        if self.path is None:
            return
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = None
        if mtime == self._mtime:
            return
        self._mtime = mtime
        user: dict[str, str] = {}
        if mtime is not None:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                user = {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
            except (OSError, ValueError) as exc:
                log.warning("Nepavyko perskaityti tarimo žodyno %s: %s", self.path, exc)
        self._build(user)

    def apply(self, text: str) -> str:
        self._reload()
        if self._pattern is None:
            return text
        return self._pattern.sub(lambda m: self._map[m.group(1).lower()], text)


_default: Pronunciation | None = None


def respell(text: str) -> str:
    """Pritaiko tarimo žodyną (numatytasis + data/tarimas.json)."""
    global _default
    if _default is None:
        _default = Pronunciation(_file())
    return _default.apply(text)
