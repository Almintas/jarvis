"""Pranešimai į telefoną.

Pagrindinis kelias – pati Jarvis programėlė: ji kas kelias sekundes klausia `GET /announcements` (per Tailscale,
bet kur pasaulyje) ir kiekvieną įrašą parodo kaip Android pranešimą. Nieko papildomo įdiegti nereikia.

Atsarginis kelias – nemokamas ntfy.sh: jei `.env` nurodytas JARVIS_NTFY_TOPIC, tie patys pranešimai dar
siunčiami ir į ntfy temą. Juos gauna ntfy programėlė telefone, net jei Jarvis programėlė išjungta.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

import httpx

log = logging.getLogger("jarvis")

# Pranešimo antraštė telefone pagal rūšį
TITLES = {
    "reminder": "Priminimas",
    "calendar": "Kalendorius",
    "mail": "Naujas laiškas",
    "important_mail": "Svarbus laiškas",
    "suggestion": "Jarvis siūlo",
    "vacuum": "Siurblys",
    "tv": "Televizorius",
    "job": "Darbas baigtas",
    "morning": "Rytinė santrauka",
    "pc_health": "Kompiuteris",
    "security": "Apsauga",
    "find_phone": "Telefono paieška",
    "update": "Jarvio atnaujinimas",
    "doorbell": "Durų skambutis",
}
TAGS = {"reminder": "alarm_clock", "calendar": "calendar", "mail": "email", "important_mail": "email",
        "suggestion": "bulb", "vacuum": "broom", "tv": "tv",
        "job": "white_check_mark", "morning": "sunrise", "pc_health": "computer", "security": "rotating_light", "find_phone": "mag",
        "update": "arrows_counterclockwise", "doorbell": "bell"}
HIGH = {"security", "reminder", "pc_health", "find_phone", "doorbell", "important_mail"}


class Ntfy:
    """Siunčia Announcer pranešimus į ntfy.sh temą (nemokamai, be paskyros)."""

    def __init__(self, topic: str, server: str = "https://ntfy.sh", kinds: set[str] | None = None,
                 post: Callable[..., object] | None = None, background: bool = True):
        self.topic = topic.strip().strip("/")
        self.server = (server or "https://ntfy.sh").rstrip("/")
        self.kinds = kinds
        self.post = post or httpx.post
        self.background = background

    @property
    def configured(self) -> bool:
        return bool(self.topic)

    def __call__(self, item: dict) -> None:
        if not self.configured:
            return
        kind = str(item.get("kind", ""))
        if self.kinds is not None and kind not in self.kinds:
            return
        if item.get("only") and item["only"] != "phone":
            return  # tik kompiuteriui skirtas pranešimas (pasisveikinimas)
        if self.background:
            threading.Thread(target=self.send, args=(item,), name="jarvis-ntfy", daemon=True).start()
        else:
            self.send(item)

    def send(self, item: dict) -> None:
        kind = str(item.get("kind", ""))
        headers = {
            # HTTP antraštės tik ASCII; ntfy supranta RFC 2047 koduotę lietuviškoms raidėms
            "Title": _rfc2047(f"Jarvis: {TITLES.get(kind, 'Pranešimas')}"),
            "Tags": TAGS.get(kind, "robot"),
            "Priority": "high" if kind in HIGH else "default",
        }
        try:
            self.post(f"{self.server}/{self.topic}", content=str(item.get("text", "")).encode(), headers=headers,
                      timeout=10)
        except Exception as exc:  # be interneto: programėlė vis tiek gaus per /announcements
            log.warning("ntfy nepasiekiamas: %s", exc)


def _rfc2047(text: str) -> str:
    try:
        text.encode("ascii")
        return text
    except UnicodeEncodeError:
        import base64

        return "=?UTF-8?B?" + base64.b64encode(text.encode()).decode() + "?="


def parse_kinds(value: str) -> set[str] | None:
    kinds = {k.strip().lower() for k in value.replace(";", ",").split(",") if k.strip()}
    return kinds or None
