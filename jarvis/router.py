"""Žinomos komandos be AI: „paleisk Raid“ atpažįstama pagal žodžius ir vykdoma iškart.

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

    def match(self, text: str) -> str | None:
        words = [w for w in normalize(text).split() if w not in FILLER]
        if len(words) < 2 or words[0] not in LAUNCH_VERBS:
            return None
        return self.aliases.get(" ".join(words[1:]))

    def handle(self, text: str) -> Reply | None:
        app_id = self.match(text)
        if app_id is None:
            return None
        try:
            app = self.launcher.launch(app_id)
        except (AppNotAllowed, LaunchFailed) as exc:
            entry = {"tool": "launch_app", "app_id": app_id, "ok": False, "error": str(exc), "via": "router"}
            self.log.write("tool_call", request=text, **entry)
            return Reply(f"Atsiprašau, pone, {exc}", [entry])
        entry = {"tool": "launch_app", "app_id": app_id, "ok": True, "via": "router"}
        self.log.write("tool_call", request=text, **entry)
        return Reply(f"Paleidžiu {app.name}, pone.", [entry])
