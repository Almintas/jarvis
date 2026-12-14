"""Spotify ir Discord valdymas.

Spotify: paleidimas ir uždarymas – per launch_app/close_app (config/apps.json); muzikos pauzė, kita daina ir
garsas – per media_control (medijos klavišai veikia ir Spotify). Čia – paieška Spotify programoje.

Discord: mikrofono ir garso išjungimas Discord numatytaisiais klavišais (Ctrl+Shift+M ir Ctrl+Shift+D).
Jie veikia tik kai Discord langas aktyvus, todėl Jarvis trumpam perjungia į Discord ir grįžta atgal.
"""

from __future__ import annotations

from typing import Callable
from urllib.parse import quote

from .base import Tool, ToolError, tool
from .desktop import Desktop
from .launch_app import _default_open_uri

DISCORD_KEYS = {
    "mute": (("ctrl", "shift", "m"), "Discord mikrofoną perjungiau."),
    "deafen": (("ctrl", "shift", "d"), "Discord garsą perjungiau."),
}


class SpotifyControl:
    def __init__(self, open_uri: Callable[[str], None] = _default_open_uri):
        self._open_uri = open_uri

    def search(self, query: str) -> str:
        query = " ".join(query.split())
        if not query:
            raise ToolError("Ką ieškoti Spotify?")
        try:
            self._open_uri("spotify:search:" + quote(query))
        except OSError as exc:
            raise ToolError("Nepavyko atidaryti Spotify. Ar jis įdiegtas?") from exc
        return f"Spotify ieškau „{query}“."

    def tool(self) -> Tool:
        return tool(
            "spotify_search",
            "Atidaro Spotify programą su paieška (daina, atlikėjas, albumas ar grojaraštis). Pauzei, kitai dainai "
            "ir garsui naudok media_control, o Spotify paleisti ar uždaryti – launch_app / close_app.",
            {"query": {"type": "string", "description": "Ko ieškoti, pvz. „Imagine Dragons“."}},
            lambda a: self.search(str(a.get("query", ""))),
        )


class DiscordControl:
    def __init__(self, desktop: Desktop):
        self.desktop = desktop

    def act(self, action: str) -> str:
        if action not in DISCORD_KEYS:
            raise ToolError(f"Nežinomas Discord veiksmas: {action}")
        discord = [w for w in self.desktop.windows() if w.process.lower() == "discord.exe"]
        if not discord:
            raise ToolError("Discord neatidarytas.")
        previous = self.desktop.foreground()
        if not self.desktop.focus(discord[0].hwnd):
            raise ToolError("Nepavyko perjungti į Discord.")
        keys, reply = DISCORD_KEYS[action]
        self.desktop.press(*keys)
        if previous and previous.hwnd != discord[0].hwnd:
            self.desktop.focus(previous.hwnd)  # grąžiname, pvz., į žaidimą
        return reply

    def tool(self) -> Tool:
        return tool(
            "discord_control",
            "Discord: mute – įjungti ar išjungti mikrofoną; deafen – įjungti ar išjungti viską, ką girdi. "
            "Abu veikia kaip jungiklis (paspaudus dar kartą – atgal). Discord paleisti ar uždaryti – "
            "launch_app / close_app, o perjungti į jo langą – window_control.",
            {"action": {"type": "string", "enum": sorted(DISCORD_KEYS)}},
            lambda a: self.act(str(a.get("action", ""))),
        )
