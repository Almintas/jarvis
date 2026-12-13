"""Žinomos komandos be AI: „paleisk Raid“ ir „uždaryk Raid“ atpažįstamos pagal žodžius ir vykdomos iškart.

Atpažįstama tik tiksli forma „<veiksmažodis> <programa>“ (pvz., „Jarvis, paleisk Raid“).
Visa kita („paleisk Raid ir ...“, klausimai) perduodama Claude.
"""

from __future__ import annotations

import re
import unicodedata

from .action_log import ActionLog
from .brain import Reply
from .tools.launch_app import AppLauncher, AppNotAllowed, LaunchFailed

LAUNCH_VERBS = {
    "paleisk", "paleiskite", "paleisti", "atidaryk", "atidarykite", "atidaryti",
    "ijunk", "ijunkite", "ijungti", "startuok", "launch", "open", "start",
}
CLOSE_VERBS = {
    "uzdaryk", "uzdarykite", "uzdaryti", "isjunk", "isjunkite", "isjungti",
    "baik", "baikite", "stabdyk", "sustabdyk", "close", "quit", "exit", "kill",
}
FILLER = {"jarvis", "jarvi", "prasau", "pone", "man", "gal", "gali", "galetum", "galite", "please"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


class CommandRouter:
    def __init__(self, launcher: AppLauncher, log: ActionLog):
        self.launcher = launcher
        self.log = log
        self.aliases: dict[str, str] = {}
        for app in launcher.apps.values():
            for alias in (app.app_id, *app.aliases):
                self.aliases[normalize(alias)] = app.app_id

    def match_action(self, text: str) -> tuple[str, str] | None:
        """Grąžina (įrankis, programos ID) arba None, jei tai ne žinoma komanda."""
        words = [w for w in normalize(text).split() if w not in FILLER]
        if len(words) < 2:
            return None
        if words[0] in LAUNCH_VERBS:
            tool = "launch_app"
        elif words[0] in CLOSE_VERBS:
            tool = "close_app"
        else:
            return None
        app_id = self.aliases.get(" ".join(words[1:]))
        if app_id is None or (tool == "close_app" and app_id not in self.launcher.closable):
            return None  # uždaryti negalima – tegul Claude mandagiai paaiškina
        return tool, app_id

    def match(self, text: str) -> str | None:
        """Programos ID, jei tai „paleisk <programa>“."""
        found = self.match_action(text)
        return found[1] if found and found[0] == "launch_app" else None

    def handle(self, text: str) -> Reply | None:
        found = self.match_action(text)
        if found is None:
            return None
        tool, app_id = found
        try:
            if tool == "launch_app":
                app = self.launcher.launch(app_id)
                reply = f"Paleidžiu {app.name}, pone."
            else:
                app, was_running = self.launcher.close(app_id)
                reply = f"Uždariau {app.name}, pone." if was_running else f"{app.name} ir taip neveikia, pone."
        except (AppNotAllowed, LaunchFailed) as exc:
            entry = {"tool": tool, "app_id": app_id, "ok": False, "error": str(exc), "via": "router"}
            self.log.write("tool_call", request=text, **entry)
            return Reply(f"Atsiprašau, pone, {exc}", [entry])
        entry = {"tool": tool, "app_id": app_id, "ok": True, "via": "router"}
        self.log.write("tool_call", request=text, **entry)
        return Reply(reply, [entry])
