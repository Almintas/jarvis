"""Įrankis launch_app: paleidžia TIK programas iš leidžiamų programų sąrašo (config/apps.json).

Claude niekada neperduoda kelio ar komandos: jis tik pasirenka programos ID iš sąrašo,
o tikra komanda imama iš konfigūracijos failo.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class App:
    app_id: str
    name: str
    description: str
    command: tuple[str, ...] = ()
    uri: str | None = None
    aliases: tuple[str, ...] = ()


class AppNotAllowed(Exception):
    pass


class LaunchFailed(Exception):
    pass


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
        apps[app_id] = App(
            app_id=app_id,
            name=entry.get("name", app_id),
            description=entry.get("description", ""),
            command=command,
            uri=uri,
            aliases=tuple(entry.get("aliases") or ()),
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


class AppLauncher:
    def __init__(
        self,
        apps: dict[str, App],
        spawn: Callable[[list[str]], None] = _default_spawn,
        open_uri: Callable[[str], None] = _default_open_uri,
    ):
        self.apps = apps
        self._spawn = spawn
        self._open_uri = open_uri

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
