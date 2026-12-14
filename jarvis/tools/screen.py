"""Ekrano supratimas: „kas parašyta ekrane?“, „padėk su šia klaida“, „ką matai?“.

Įrankis look_at_screen padaro pagrindinio ekrano vaizdą ir parodo jį Claude (kaip paveikslėlį įrankio
rezultate), o Claude atsako balsu. Vaizdas niekur neišsaugomas: jis tik nusiunčiamas Claude per tą patį
ryšį kaip ir visas pokalbis (Claude Pro planas arba API). Ekranas fotografuojamas TIK paprašius.
"""

from __future__ import annotations

import io
import sys
from typing import Callable

from .base import Tool, ToolError, ToolText, tool

# Ilgiausia vaizdo kraštinė pikseliais: pakanka tekstui perskaityti, o vaizdas lieka mažas (greitai siunčiamas)
MAX_SIDE = 1600
JPEG_QUALITY = 85


def _default_grab():
    """Pagrindinio ekrano vaizdas (Pillow Image). Veikia tik Windows (ir macOS)."""
    if sys.platform not in ("win32", "darwin"):
        raise ToolError("Ekrano matymas veikia tik Windows kompiuteryje.")
    try:
        from PIL import ImageGrab
    except ImportError as exc:
        raise ToolError("Trūksta Pillow paketo: pip install -r requirements.txt") from exc
    try:
        return ImageGrab.grab()
    except OSError as exc:
        raise ToolError(f"Nepavyko nufotografuoti ekrano: {exc}") from exc


def to_jpeg(image, max_side: int = MAX_SIDE, quality: int = JPEG_QUALITY) -> bytes:
    """Sumažina vaizdą iki max_side ir paverčia JPEG baitais."""
    image = image.convert("RGB")
    scale = max_side / max(image.size)
    if scale < 1:
        from PIL import Image

        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


class ScreenReader:
    def __init__(self, grab: Callable[[], object] = _default_grab):
        self._grab = grab

    def look(self) -> ToolText:
        image = self._grab()
        width, height = image.size
        return ToolText(
            f"Ekrano vaizdas ({width}x{height}) pridėtas. Atsakyk į vartotojo klausimą pagal jį.",
            image=to_jpeg(image),
        )

    def tool(self) -> Tool:
        return tool(
            "look_at_screen",
            "Nufotografuoja vartotojo kompiuterio ekraną ir parodo vaizdą tau. Naudok, kai vartotojas klausia apie "
            "tai, kas ekrane: „kas parašyta ekrane“, „padėk su šia klaida“, „ką matai“, „išversk, kas ekrane“, "
            "„kas čia per žaidimo langas“. Vaizdas niekur neišsaugomas.",
            {},
            lambda _a: self.look(),
        )
