"""Muzika, vaizdo įrašai ir garsas per Windows medijos klavišus.

Medijos klavišai veikia visur: YouTube Chrome naršyklėje, Spotify ir kt., net jei langas nesufokusuotas.
Garsas keičiamas Windows garsumo klavišais (vienas paspaudimas = 2 %).
"""

from __future__ import annotations

import asyncio
import sys
from typing import Callable

from .base import Tool, ToolError, tool
from .desktop import Desktop

VOLUME_STEP = 2  # procentai vienam paspaudimui

ACTIONS = {
    "play_pause": ("media_play_pause", "Gerai."),
    "next": ("media_next", "Kitas."),
    "previous": ("media_prev", "Ankstesnis."),
    "stop": ("media_stop", "Sustabdžiau."),
    "mute": ("volume_mute", "Gerai."),
}


PLAYING = 4  # GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING


def _windows_sessions(action: str) -> bool:
    """Tiksli pauzė ar tęsimas per Windows medijos sesijas (SMTC): YouTube Chrome'e, Spotify ir kt.
    Grąžina False, jei to padaryti nepavyko (ne Windows, nėra winrt paketo, nėra sesijų) – tada spaudžiamas klavišas."""
    if sys.platform != "win32":
        return False
    try:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )
    except ImportError:
        return False

    async def run() -> bool:
        manager = await Manager.request_async()
        if action == "pause":
            playing = [s for s in manager.get_sessions() if s.get_playback_info().playback_status == PLAYING]
            for session in playing:
                await session.try_pause_async()
            return True  # nieko negroja – irgi gerai: pauzė neturi nieko paleisti
        session = manager.get_current_session()
        if session is None:
            return False
        await session.try_play_async()
        return True

    try:
        return asyncio.run(run())
    except Exception:  # noqa: BLE001 – bet kokia WinRT klaida: grįžtame prie klavišo
        return False


class MediaControl:
    def __init__(self, desktop: Desktop, sessions: Callable[[str], bool] = _windows_sessions):
        self.desktop = desktop
        self.sessions = sessions

    def act(self, action: str, amount: int = 0) -> str:
        if action in ("pause", "play"):
            # „sustabdyk“ tik sustabdo (niekada nepaleidžia iš naujo), „tęsk“ tik tęsia
            if not self.sessions(action):
                self.desktop.press("media_stop" if action == "pause" else "media_play_pause")
            return "Sustabdžiau." if action == "pause" else "Tęsiu."
        if action in ACTIONS:
            key, reply = ACTIONS[action]
            self.desktop.press(key)
            return reply
        if action in ("volume_up", "volume_down"):
            percent = amount if 0 < amount <= 100 else 10
            for _ in range(max(1, round(percent / VOLUME_STEP))):
                self.desktop.press(action)
            return "Garsiau." if action == "volume_up" else "Tyliau."
        if action == "set_volume":
            if not 0 <= amount <= 100:
                raise ToolError("Garsumas turi būti nuo 0 iki 100.")
            for _ in range(100 // VOLUME_STEP):  # pirmiausia iki nulio, tada iki norimo lygio
                self.desktop.press("volume_down")
            for _ in range(round(amount / VOLUME_STEP)):
                self.desktop.press("volume_up")
            return f"Garsas {amount} procentų."
        raise ToolError(f"Nežinomas veiksmas: {action}")

    def tool(self) -> Tool:
        return tool(
            "media_control",
            "Valdo muziką ir vaizdo įrašus (YouTube, Spotify ir kt.) bei kompiuterio garsą. "
            "pause – sustabdyti (pauzė); play – tęsti; play_pause – perjungti; next / previous – kita ar ankstesnė daina ar video; stop; "
            "volume_up / volume_down – garsiau ar tyliau per amount procentų (0 = 10 %); "
            "set_volume – nustatyti garsą lygiai amount procentų; mute – nutildyti ar įjungti garsą.",
            {
                "action": {
                    "type": "string",
                    "enum": ["pause", "play", "play_pause", "next", "previous", "stop", "volume_up", "volume_down", "set_volume", "mute"],
                },
                "amount": {"type": "integer", "description": "Procentai garsui (0–100). Kitiems veiksmams 0."},
            },
            lambda a: self.act(str(a.get("action", "")), int(a.get("amount") or 0)),
        )
