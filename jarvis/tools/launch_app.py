"""Įrankiai launch_app ir close_app: paleidžia ir uždaro TIK programas iš leidžiamų programų sąrašo
(config/apps.json).

Claude niekada neperduoda kelio, komandos ar proceso pavadinimo: jis tik pasirenka programos ID iš sąrašo,
o tikra komanda ir uždaromi procesai imami iš konfigūracijos failo.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .base import ToolError


@dataclass(frozen=True)
class App:
    app_id: str
    name: str
    description: str
    command: tuple[str, ...] = ()
    uri: str | None = None
    aliases: tuple[str, ...] = ()
    processes: tuple[str, ...] = ()  # procesai, kuriuos close_app uždaro (pvz. Raid.exe)
    force_close: bool = False  # uždaryti iškart priverstinai, be gražaus prašymo


class AppNotAllowed(ToolError):
    pass


class LaunchFailed(ToolError):
    pass


class CloseFailed(LaunchFailed):
    pass


# Tik paprastas .exe pavadinimas: jokių kelių, kabučių ar komandų
_PROCESS_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ .\-]*\.exe$")


def load_allowlist(path: Path) -> dict[str, App]:
    data = json.loads(path.read_text(encoding="utf-8"))
    apps: dict[str, App] = {}
    for app_id, entry in data.get("apps", {}).items():
        command = tuple(entry.get("command") or ())
        uri = entry.get("uri")
        if bool(command) == bool(uri):
            raise ValueError(f"Programa '{app_id}': nurodykite arba 'command', arba 'uri' (ne abu).")
        if uri and ":" not in uri:
            raise ValueError(f"Programa '{app_id}': netinkamas 'uri'.")
        processes = tuple(entry.get("processes") or ())
        for name in processes:
            if not _PROCESS_NAME.match(name):
                raise ValueError(f"Programa '{app_id}': netinkamas proceso pavadinimas '{name}' (pvz. Raid.exe).")
        apps[app_id] = App(
            app_id=app_id,
            name=entry.get("name", app_id),
            description=entry.get("description", ""),
            command=command,
            uri=uri,
            aliases=tuple(entry.get("aliases") or ()),
            processes=processes,
            force_close=bool(entry.get("force_close", False)),
        )
    return apps


_WIN_VAR = re.compile(r"%([A-Za-z_][A-Za-z0-9_]*)%")


def expand_env(value: str) -> str:
    """Išplečia %VAR% (Windows stiliumi) ir $VAR aplinkos kintamuosius."""
    value = _WIN_VAR.sub(lambda m: os.environ.get(m.group(1), m.group(0)), value)
    return os.path.expandvars(value)


def _default_open_uri(uri: str) -> None:
    if sys.platform == "win32":
        os.startfile(uri)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", uri])
    else:
        subprocess.Popen(["xdg-open", uri])


def _default_spawn(argv: list[str]) -> None:
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    # shell=False: argumentai perduodami tiesiogiai, be komandinės eilutės interpretavimo
    subprocess.Popen(argv, shell=False, **kwargs)


def _run_quiet(argv: list[str]) -> subprocess.CompletedProcess:
    kwargs: dict = {"capture_output": True, "text": True, "timeout": 15}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(argv, shell=False, **kwargs)


GRACEFUL_WAIT_S = 1.5


def _kill(name: str, force: bool) -> bool:
    """Grąžina True, jei procesas rastas (taskkill grąžina 128, kai tokio proceso nėra)."""
    if sys.platform == "win32":
        argv = ["taskkill", "/IM", name, "/T"] + (["/F"] if force else [])
        return _run_quiet(argv).returncode != 128
    argv = ["pkill"] + (["-9"] if force else []) + ["-xi", name]
    return _run_quiet(argv).returncode == 0


def _default_close(names: list[str], force: bool = False) -> bool:
    """Uždaro procesus pagal pavadinimą. Grąžina True, jei bent vienas veikė.

    force=False: pirmiausia gražiai (kaip paspaudus X), po 1,5 s – priverstinai tiems, kurie dar veikia.
    force=True: iškart priverstinai (žaidimai, pvz. Raid, į gražų prašymą neatsako)."""
    if force:
        return any([_kill(n, force=True) for n in names])
    found = [n for n in names if _kill(n, force=False)]
    if not found:
        return False
    time.sleep(GRACEFUL_WAIT_S)
    for name in found:
        _kill(name, force=True)  # jei jau užsidarė – tiesiog „nerasta“
    return True


class AppLauncher:
    def __init__(
        self,
        apps: dict[str, App],
        spawn: Callable[[list[str]], None] = _default_spawn,
        open_uri: Callable[[str], None] = _default_open_uri,
        close: Callable[..., bool] = _default_close,
    ):
        self.apps = apps
        self._spawn = spawn
        self._open_uri = open_uri
        self._close = close

    @property
    def closable(self) -> dict[str, App]:
        return {k: a for k, a in self.apps.items() if a.processes}

    def close_tool_definition(self) -> dict | None:
        apps = self.closable
        if not apps:
            return None
        listing = "\n".join(f"- {a.app_id}: {a.name}" for a in apps.values())
        return {
            "name": "close_app",
            "description": (
                "Uždaro veikiančią programą ar žaidimą vartotojo kompiuteryje. "
                "Galima uždaryti TIK šias programas:\n" + listing + "\n"
                "Naudok, kai vartotojas prašo uždaryti, išjungti ar baigti vieną iš šių programų. "
                "Kitų programų uždaryti negali – tada įrankio nekviesk ir taip ir pasakyk."
            ),
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": {
                    "app_id": {
                        "type": "string",
                        "enum": sorted(apps),
                        "description": "Programos ID iš sąrašo.",
                    }
                },
                "required": ["app_id"],
                "additionalProperties": False,
            },
        }

    def tool_definitions(self) -> list[dict]:
        tools = [self.tool_definition()]
        close = self.close_tool_definition()
        if close:
            tools.append(close)
        return tools

    def close(self, app_id: str) -> tuple[App, bool]:
        """Grąžina (programa, ar ji veikė)."""
        app = self.closable.get(app_id)
        if app is None:
            raise AppNotAllowed(f"Programos '{app_id}' uždaryti neleidžiama.")
        try:
            was_running = self._close(list(app.processes), force=app.force_close)
        except (OSError, subprocess.SubprocessError) as exc:
            raise CloseFailed(f"Nepavyko uždaryti {app.name}: {exc}") from exc
        return app, was_running

    def run(self, tool: str, app_id: str) -> str:
        """Vykdo launch_app arba close_app ir grąžina trumpą rezultatą Claude'ui."""
        if tool == "launch_app":
            return f"{self.launch(app_id).name} paleistas."
        if tool == "close_app":
            app, was_running = self.close(app_id)
            if was_running:
                return f"{app.name} uždarytas."
            return (f"{app.name} ir taip neveikė. Balso atpažinimas „įjunk“ dažnai užrašo kaip „išjunk“: "
                    "jei vartotojas sakė „išjunk“ ar sako, kad neveikia, greičiausiai nori paleisti – kviesk launch_app.")
        raise AppNotAllowed(f"Nežinomas įrankis: {tool}")

    def tool_definition(self) -> dict:
        listing = "\n".join(f"- {a.app_id}: {a.name}. {a.description}".rstrip() for a in self.apps.values())
        return {
            "name": "launch_app",
            "description": (
                "Paleidžia programą ar žaidimą vartotojo Windows kompiuteryje. "
                "Galima paleisti TIK programas iš šio sąrašo:\n" + listing + "\n"
                "Naudok, kai vartotojas prašo paleisti, atidaryti ar įjungti vieną iš šių programų. "
                "Jei prašoma programos, kurios sąraše nėra, įrankio nekviesk ir pasakyk, kad jos paleisti negali."
            ),
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": {
                    "app_id": {
                        "type": "string",
                        "enum": sorted(self.apps),
                        "description": "Programos ID iš leidžiamų programų sąrašo.",
                    }
                },
                "required": ["app_id"],
                "additionalProperties": False,
            },
        }

    def launch(self, app_id: str) -> App:
        app = self.apps.get(app_id)
        if app is None:
            raise AppNotAllowed(f"Programos '{app_id}' nėra leidžiamų programų sąraše.")
        try:
            if app.uri:
                self._open_uri(app.uri)
            else:
                argv = [expand_env(part) for part in app.command]
                self._spawn(argv)
        except (OSError, ValueError) as exc:
            raise LaunchFailed(f"Nepavyko paleisti {app.name}: {exc}") from exc
        return app
