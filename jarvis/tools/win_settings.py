"""Windows nustatymai balsu: „atidaryk Bluetooth nustatymus“, „ryškumas 50“, „įjunk tamsią temą“.

Puslapiai atidaromi per ms-settings: adresus (tik iš sąrašo). Ryškumas keičiamas per WMI (veikia nešiojamojo
kompiuterio ekrane), tema – per registrą (HKCU, tik šiam vartotojui). Kitiems nustatymams Claude atidaro
reikiamą puslapį ir paspaudžia jungiklį su įrankiu `computer`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Callable

from .base import Tool, ToolError, tool

PAGES = {
    "main": "ms-settings:", "display": "ms-settings:display", "sound": "ms-settings:sound",
    "bluetooth": "ms-settings:bluetooth", "wifi": "ms-settings:network-wifi", "network": "ms-settings:network",
    "vpn": "ms-settings:network-vpn", "airplane": "ms-settings:network-airplanemode",
    "battery": "ms-settings:batterysaver", "power": "ms-settings:powersleep",
    "notifications": "ms-settings:notifications", "focus": "ms-settings:quiethours",
    "apps": "ms-settings:appsfeatures", "default_apps": "ms-settings:defaultapps", "startup": "ms-settings:startupapps",
    "storage": "ms-settings:storagesense", "update": "ms-settings:windowsupdate",
    "personalization": "ms-settings:personalization", "background": "ms-settings:personalization-background",
    "colors": "ms-settings:colors", "lockscreen": "ms-settings:lockscreen", "taskbar": "ms-settings:taskbar",
    "night_light": "ms-settings:nightlight", "mouse": "ms-settings:mousetouchpad", "touchpad": "ms-settings:devices-touchpad",
    "keyboard": "ms-settings:keyboard", "language": "ms-settings:regionlanguage", "time": "ms-settings:dateandtime",
    "privacy": "ms-settings:privacy", "camera_privacy": "ms-settings:privacy-webcam",
    "microphone_privacy": "ms-settings:privacy-microphone", "security": "windowsdefender:",
    "printers": "ms-settings:printers", "accounts": "ms-settings:yourinfo", "about": "ms-settings:about",
    "gaming": "ms-settings:gaming-gamebar", "multitasking": "ms-settings:multitasking",
}
_THEME_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def _open_default(uri: str) -> None:
    if sys.platform != "win32":
        raise ToolError("Nustatymai veikia tik Windows kompiuteryje.")
    os.startfile(uri)  # type: ignore[attr-defined]


def _powershell(script: str) -> str:
    if sys.platform != "win32":
        raise ToolError("Veikia tik Windows kompiuteryje.")
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                          text=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    if done.returncode != 0:
        raise ToolError("Nepavyko: " + (done.stderr.strip().splitlines() or ["nežinoma klaida"])[-1][:200])
    return done.stdout.strip()


def _set_brightness_default(level: int) -> None:
    # level – visada sveikas skaičius 0–100 (patikrinta prieš kviečiant), todėl į komandą nieko svetimo nepatenka
    _powershell("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | "
                f"Select-Object -First 1 | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1; "
                f"Brightness={int(level)}}}) | Out-Null")


def _get_brightness_default() -> int:
    out = _powershell("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop | "
                      "Select-Object -First 1).CurrentBrightness")
    try:
        return int(out)
    except ValueError:
        raise ToolError("Nepavyko nuskaityti ryškumo.") from None


def _set_dark_default(dark: bool) -> None:
    if sys.platform != "win32":
        raise ToolError("Veikia tik Windows kompiuteryje.")
    import ctypes
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _THEME_KEY) as key:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 0 if dark else 1)
    result = ctypes.c_size_t()
    ctypes.WinDLL("user32").SendMessageTimeoutW(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 0x0002, 1000,
                                                ctypes.byref(result))


class WindowsSettings:
    def __init__(
        self,
        open_uri: Callable[[str], None] = _open_default,
        set_brightness: Callable[[int], None] = _set_brightness_default,
        get_brightness: Callable[[], int] = _get_brightness_default,
        set_dark: Callable[[bool], None] = _set_dark_default,
    ):
        self._open = open_uri
        self._set_brightness = set_brightness
        self._get_brightness = get_brightness
        self._set_dark = set_dark

    def run(self, action: str, page: str = "", amount: int = 0) -> str:
        if action == "open":
            uri = PAGES.get(page or "main")
            if uri is None:
                raise ToolError(f"Nežinomas nustatymų puslapis: {page}")
            self._open(uri)
            return "Atidariau nustatymus."
        if action in ("brightness_set", "brightness_up", "brightness_down"):
            if action == "brightness_set":
                level = amount
            else:
                step = amount or 10
                level = self._get_brightness() + (step if action == "brightness_up" else -step)
            level = max(0, min(100, int(level)))
            try:
                self._set_brightness(level)
            except ToolError:
                raise ToolError("Ryškumo pakeisti nepavyko – gal tai išorinis monitorius (jo ryškumą keisk "
                                "monitoriaus mygtukais).") from None
            return f"Ryškumas {level} procentų."
        if action in ("dark_mode", "light_mode"):
            self._set_dark(action == "dark_mode")
            return "Įjungiau tamsią temą." if action == "dark_mode" else "Įjungiau šviesią temą."
        raise ToolError(f"Nežinomas veiksmas: {action}")

    def tool(self) -> Tool:
        return tool(
            "windows_settings",
            "Windows nustatymai. open – atidaryti nustatymų puslapį (page); brightness_set (amount 0–100), "
            "brightness_up ir brightness_down (amount – kiek procentų, 0 = 10) – ekrano ryškumas; dark_mode ir "
            "light_mode – tamsi ar šviesi tema. Kitiems jungikliams (Bluetooth, Wi‑Fi, naktinė šviesa ir pan.) "
            "atidaryk puslapį ir paspausk jungiklį įrankiu computer. Nenaudojami laukai – tušti arba 0.",
            {
                "action": {"type": "string", "enum": ["open", "brightness_set", "brightness_up", "brightness_down",
                                                      "dark_mode", "light_mode"]},
                "page": {"type": "string", "enum": ["", *PAGES]},
                "amount": {"type": "integer"},
            },
            lambda a: self.run(str(a.get("action", "")), str(a.get("page", "")), int(a.get("amount", 0) or 0)),
        )
