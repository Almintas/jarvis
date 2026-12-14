"""Žaidimų režimas: viena komanda paruošia kompiuterį žaidimui.

„Žaidimų režimas“: uždaro config/game_mode.json nurodytas programas ir tuščius terminalus, nutildo Windows
pranešimus ir paleidžia žaidimą (numatytai Raid). „Baik žaidimų režimą“ vėl įjungia pranešimus.

Uždaromos TIK programos iš leidžiamų programų sąrašo (config/apps.json), o terminalai – tik tie, kuriuose
niekas nevykdoma (kaip „uždaryk terminalus“). Jei vienas žingsnis nepavyksta, kiti vis tiek atliekami.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .base import Tool, ToolError, tool
from .launch_app import AppLauncher
from .system import SystemControl
from .windows import WindowManager


@dataclass(frozen=True)
class GameModeConfig:
    launch: tuple[str, ...] = ("raid",)
    close_apps: tuple[str, ...] = ()
    close_idle_terminals: bool = True
    silence_notifications: bool = True


def load_game_mode(path: Path | None, launcher: AppLauncher) -> GameModeConfig:
    if path is None or not path.exists():
        return GameModeConfig(launch=tuple(a for a in ("raid",) if a in launcher.apps))
    data = json.loads(path.read_text(encoding="utf-8"))
    launch = tuple(data.get("launch") or ())
    close_apps = tuple(data.get("close_apps") or ())
    for app_id in launch:
        if app_id not in launcher.apps:
            raise ValueError(f"Žaidimų režimas: programos '{app_id}' nėra apps.json sąraše.")
    for app_id in close_apps:
        if app_id not in launcher.closable:
            raise ValueError(f"Žaidimų režimas: programos '{app_id}' uždaryti negalima (apps.json be 'processes').")
    return GameModeConfig(
        launch=launch,
        close_apps=tuple(a for a in close_apps if a not in launch),
        close_idle_terminals=bool(data.get("close_idle_terminals", True)),
        silence_notifications=bool(data.get("silence_notifications", True)),
    )


class GameMode:
    def __init__(self, launcher: AppLauncher, windows: WindowManager, system: SystemControl, config: GameModeConfig):
        self.launcher = launcher
        self.windows = windows
        self.system = system
        self.config = config
        self.active = False

    def start(self) -> str:
        done, failed = [], []
        closed = []
        for app_id in self.config.close_apps:
            try:
                app, was_running = self.launcher.close(app_id)
                if was_running:
                    closed.append(app.name)
            except ToolError:
                failed.append(f"uždaryti {self.launcher.apps[app_id].name}")
        if self.config.close_idle_terminals:
            try:
                terminals, _ = self.windows.terminals()
                idle = [t for t in terminals if not t.busy]
                if idle:
                    self.windows.close_terminals(include_busy=False)
                    closed.append("tuščius terminalus")
            except (ToolError, OSError):
                failed.append("uždaryti terminalų")
        if closed:
            done.append("uždariau " + ", ".join(closed))
        if self.config.silence_notifications:
            try:
                self.system.notifications(False)
                done.append("nutildžiau pranešimus")
            except (ToolError, OSError):
                failed.append("nutildyti pranešimų")
        launched = []
        for app_id in self.config.launch:
            try:
                launched.append(self.launcher.launch(app_id).name)
            except ToolError:
                failed.append(f"paleisti {self.launcher.apps[app_id].name}")
        if launched:
            done.append("paleidžiu " + ", ".join(launched))
        self.active = True
        text = "Žaidimų režimas įjungtas"
        text += (": " + ", ".join(done) + ".") if done else "."
        if failed:
            text += " Nepavyko " + ", ".join(failed) + "."
        return text

    def stop(self) -> str:
        self.active = False
        if self.config.silence_notifications:
            self.system.notifications(True)
            return "Žaidimų režimas baigtas, pranešimai vėl įjungti."
        return "Žaidimų režimas baigtas."

    def tool(self) -> Tool:
        launch = ", ".join(self.launcher.apps[a].name for a in self.config.launch) or "nieko"
        return tool(
            "game_mode",
            f"Žaidimų režimas. start – uždaro nereikalingas programas ir tuščius terminalus, nutildo pranešimus "
            f"ir paleidžia žaidimą ({launch}); stop – baigia režimą ir vėl įjungia pranešimus (žaidimo neuždaro).",
            {"action": {"type": "string", "enum": ["start", "stop"]}},
            lambda a: self._run(str(a.get("action", ""))),
        )

    def _run(self, action: str) -> str:
        if action == "start":
            return self.start()
        if action == "stop":
            return self.stop()
        raise ToolError(f"Nežinomas veiksmas: {action}")
