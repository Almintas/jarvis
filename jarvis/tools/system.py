"""Kompiuterio valdymas: ekrano nuotrauka, užrakinimas, užmigdymas, išjungimas, perkrovimas ir pranešimai.

Saugikliai:
- Išjungimas ir perkrovimas niekada nevykdomi iš karto: pirmiausia Jarvis paklausia „Ar tikrai?“, o vartotojas
  turi patvirtinti („taip“) per CONFIRM_WINDOW_S sekundžių. Net ir tada kompiuteris išsijungia tik po
  SHUTDOWN_DELAY_S sekundžių, o „atšauk išjungimą“ viską sustabdo.
- Pranešimų išjungimas keičia tik šio vartotojo nustatymą ir grąžinamas atgal, kai baigiamas žaidimų režimas.
"""

from __future__ import annotations

import subprocess
import sys
import time
from typing import Callable

from .base import Tool, ToolError, tool
from .desktop import Desktop

CONFIRM_WINDOW_S = 30
SHUTDOWN_DELAY_S = 30

_POWER = {
    "shutdown": ("/s", "išjungti kompiuterį", "Kompiuteris išsijungs"),
    "restart": ("/r", "perkrauti kompiuterį", "Kompiuteris persikraus"),
}


def _run(argv: list[str]) -> None:
    kwargs: dict = {"capture_output": True, "timeout": 15}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    subprocess.run(argv, shell=False, check=False, **kwargs)


def _windows_only() -> None:
    if sys.platform != "win32":
        raise ToolError("Šis veiksmas veikia tik Windows kompiuteryje.")


def _default_power(action: str) -> None:
    """Tikri Windows veiksmai. action: shutdown, restart, cancel, lock, sleep."""
    _windows_only()
    if action in _POWER:
        _run(["shutdown", _POWER[action][0], "/t", str(SHUTDOWN_DELAY_S)])
    elif action == "cancel":
        _run(["shutdown", "/a"])
    elif action == "lock":
        import ctypes

        ctypes.WinDLL("user32").LockWorkStation()
    elif action == "sleep":
        import ctypes

        # (hibernate=False, force=False, disable_wake=False): tikras miegas, ne hibernacija
        ctypes.WinDLL("powrprof").SetSuspendState(False, False, False)
    else:
        raise ToolError(f"Nežinomas veiksmas: {action}")


_TOASTS_KEY = r"Software\Microsoft\Windows\CurrentVersion\PushNotifications"


def _default_set_notifications(enabled: bool) -> None:
    """Įjungia ar išjungia Windows iššokančius pranešimus (šiam vartotojui)."""
    _windows_only()
    import ctypes
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _TOASTS_KEY) as key:
        winreg.SetValueEx(key, "ToastEnabled", 0, winreg.REG_DWORD, 1 if enabled else 0)
    # Pranešame sistemai, kad nustatymai pasikeitė (HWND_BROADCAST, WM_SETTINGCHANGE)
    result = ctypes.c_size_t()
    ctypes.WinDLL("user32").SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Notifications", 0x0002, 1000, ctypes.byref(result))


class SystemControl:
    def __init__(
        self,
        desktop: Desktop,
        power: Callable[[str], None] = _default_power,
        set_notifications: Callable[[bool], None] = _default_set_notifications,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.desktop = desktop
        self._power = power
        self._set_notifications = set_notifications
        self._clock = clock
        self.pending: tuple[str, float] | None = None  # (veiksmas, kada paprašyta)

    # ---------- ekranas ----------

    def screenshot(self) -> str:
        # Win+PrintScreen: Windows pats išsaugo visą ekraną aplanke Paveikslėliai\Ekrano nuotraukos
        self.desktop.press("win", "printscreen")
        return "Ekrano nuotrauka išsaugota aplanke Paveikslėliai, Ekrano nuotraukos."

    # ---------- maitinimas ----------

    def power(self, action: str, confirmed: bool = False) -> str:
        if action == "lock":
            self._power("lock")
            return "Užrakinau."
        if action == "sleep":
            self._power("sleep")
            return "Užmigdau kompiuterį."
        if action == "cancel":
            self.pending = None
            self._power("cancel")
            return "Atšaukiau, kompiuteris neišsijungs."
        if action == "confirm":
            if self.pending is None or self._clock() - self.pending[1] > CONFIRM_WINDOW_S:
                self.pending = None
                raise ToolError("Nėra ko patvirtinti.")
            action, confirmed = self.pending[0], True
        if action not in _POWER:
            raise ToolError(f"Nežinomas veiksmas: {action}")
        _, what, result = _POWER[action]
        if not confirmed:
            self.pending = (action, self._clock())
            return f"Ar tikrai {what}? Pasakyk „taip“."
        self.pending = None
        self._power(action)
        return f"{result} po {SHUTDOWN_DELAY_S} sekundžių. Jei persigalvojai, sakyk „atšauk išjungimą“."

    # ---------- pranešimai ----------

    def notifications(self, enabled: bool) -> str:
        self._set_notifications(enabled)
        return "Pranešimai vėl įjungti." if enabled else "Pranešimus nutildžiau."

    # ---------- įrankiai Claude'ui ----------

    def tools(self) -> list[Tool]:
        return [
            tool(
                "screenshot",
                "Padaro viso ekrano nuotrauką ir išsaugo ją aplanke Paveikslėliai, Ekrano nuotraukos.",
                {},
                lambda _a: self.screenshot(),
            ),
            tool(
                "power_control",
                "Kompiuterio maitinimas. lock – užrakinti; sleep – užmigdyti; shutdown – išjungti; restart – perkrauti; "
                "cancel – atšaukti suplanuotą išjungimą ar perkrovimą; confirm – patvirtinti anksčiau paklaustą "
                "išjungimą ar perkrovimą. shutdown ir restart kviesk su confirmed=false: Jarvis pats paklaus "
                "„Ar tikrai?“. confirmed=true naudok TIK jei vartotojas tame pačiame prašyme aiškiai patvirtino.",
                {
                    "action": {"type": "string", "enum": ["lock", "sleep", "shutdown", "restart", "cancel", "confirm"]},
                    "confirmed": {"type": "boolean"},
                },
                lambda a: self.power(str(a.get("action", "")), bool(a.get("confirmed", False))),
            ),
            tool(
                "notifications",
                "Įjungia (enabled=true) arba nutildo (enabled=false) Windows iššokančius pranešimus.",
                {"enabled": {"type": "boolean"}},
                lambda a: self.notifications(bool(a.get("enabled", True))),
            ),
        ]
