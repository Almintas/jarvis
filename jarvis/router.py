"""Žinomos komandos be AI: „paleisk Raid“ ir „uždaryk Raid“ atpažįstamos pagal žodžius ir vykdomos iškart.

Atpažįstama tik tiksli forma „<veiksmažodis> <programa>“ (pvz., „Jarvis, paleisk Raid“), o taip pat
dažnos trumpos komandos iš quick.py („pauzė“, „garsiau“, „paleisk YouTube ...“, „uždaryk terminalus“).
Visa kita („paleisk Raid ir ...“, klausimai) perduodama Claude.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

from .action_log import ActionLog
from .brain import Reply, run_tool
from .quick import QuickCommands
from .tools.base import Toolbox
from .tools.launch_app import AppLauncher, AppNotAllowed, LaunchFailed

LAUNCH_VERBS = {
    "paleisk", "paleiskite", "paleisti", "atidaryk", "atidarykite", "atidaryti",
    "ijunk", "ijunkite", "ijungti", "startuok", "launch", "open", "start",
    "faliesku", "faleisk", "paliesk",  # taip Whisper kartais užrašo „paleisk“
}
CLOSE_VERBS = {
    "uzdaryk", "uzdarykite", "uzdaryti", "isjunk", "isjunkite", "isjungti",
    "baik", "baikite", "stabdyk", "sustabdyk", "close", "quit", "exit", "kill",
    "isciunk", "isciung",  # taip Whisper kartais užrašo „išjunk“
}
# Whisper „įjunk“ dažnai užrašo kaip „išjunk“. Jei „išjunk X“, o X neveikia, vartotojas beveik visada
# norėjo jį įjungti, todėl paleidžiame (o „uždaryk X“ lieka tik uždarymu).
MISHEARD_ON_VERBS = {"isjunk", "isjunkite", "isjungti", "isciunk", "isciung"}
# Kiek panašus turi būti žodis, kad atpažintume ir kreivai užrašytą („uzdarik“, „kreid“)
FUZZY_CUTOFF = 0.75
FILLER = {"jarvis", "jarvi", "prasau", "pone", "man", "gal", "gali", "galetum", "galite", "please", "jau", "dabar", "greitai", "tuoj", "tuojau", "nu"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _closest(word: str, options) -> str | None:
    """Tikslus atitikmuo arba artimiausias (balso atpažinimas kartais iškraipo žodžius)."""
    if word in options:
        return word
    match = difflib.get_close_matches(word, list(options), n=1, cutoff=FUZZY_CUTOFF)
    return match[0] if match else None


class CommandRouter:
    def __init__(
        self,
        launcher: AppLauncher,
        log: ActionLog,
        toolbox: Toolbox | None = None,
        quick: QuickCommands | None = None,
    ):
        self.launcher = launcher
        self.log = log
        self.toolbox = toolbox
        self.quick = quick if toolbox is not None else None
        self.daily = None  # Daily (laikas, orai, priminimai, atmintis); nustato serveris
        self.home: list = []  # išmanieji namai (siurblys, televizorius); nustato serveris
        self.translator = None  # vertėjas („kaip angliškai ...“); nustato serveris
        self.automations = None  # automatizacijos („kai išeinu iš namų, įjunk siurblį“); nustato serveris
        self.early: list = []  # tikrinama prieš atmintį („išmok mano veidą“ – ne faktas įsiminti); nustato serveris
        self.personality = None  # Jarvio charakteris: kartais šmaikšti frazė prie atsakymo; nustato serveris
        self.clarifier = None  # „Kompiuteryje ar televizoriuje?“, kai neaišku, kur rodyti; nustato serveris
        self._last_verb = ""
        self.aliases: dict[str, str] = {}
        for app in launcher.apps.values():
            for alias in (app.app_id, *app.aliases):
                self.aliases[normalize(alias)] = app.app_id

    def match_action(self, text: str) -> tuple[str, str] | None:
        """Grąžina (įrankis, programos ID) arba None, jei tai ne žinoma komanda."""
        words = [w for w in normalize(text).split() if w not in FILLER]
        if len(words) < 2:
            return None
        verb = _closest(words[0], LAUNCH_VERBS | CLOSE_VERBS)
        if verb is None:
            return None
        tool = "launch_app" if verb in LAUNCH_VERBS else "close_app"
        self._last_verb = verb
        name = _closest(" ".join(words[1:]), self.aliases)
        app_id = self.aliases.get(name) if name else None
        if app_id is None or (tool == "close_app" and app_id not in self.launcher.closable):
            return None  # uždaryti negalima – tegul Claude mandagiai paaiškina
        return tool, app_id

    def match(self, text: str) -> str | None:
        """Programos ID, jei tai „paleisk <programa>“."""
        found = self.match_action(text)
        return found[1] if found and found[0] == "launch_app" else None

    def _clarified(self, text: str) -> tuple[str, tuple[str, dict]] | None:
        """Atsakymas į „Kompiuteryje ar televizoriuje?“: (pradinė komanda, ką vykdyti)."""
        answer = self.clarifier.answer(text) if self.clarifier is not None else None
        if answer is None:
            return None
        place, original, found = answer
        if place == "tv":
            for device in self.home:
                tv_found = device.match(f"{original} per televizorių")
                if tv_found:
                    return original, tv_found
            return None
        return original, found

    def handle_quick(self, text: str) -> Reply | None:
        if self.toolbox is not None:
            clarified = self._clarified(text)
            if clarified is not None:
                original, found = clarified
                return self._run_found(original, found)
        found = None
        for matcher in self.early if self.toolbox is not None else []:
            found = found or matcher.match(text)
        if found is None and self.daily and self.toolbox is not None:
            found = self.daily.match(text)
        for device in self.home if self.toolbox is not None else []:
            found = found or device.match(text)
        found = found or (self.quick.match(text) if self.quick else None)
        if found is None or found[0] not in self.toolbox.names:
            return None
        if self.clarifier is not None and self.clarifier.needs(text, found):
            entry = {"tool": "clarify", "ok": True, "via": "router", "options": ["pc", "tv"]}
            self.log.write("tool_call", request=text, **entry)
            return Reply(self.clarifier.ask(text, found), [entry])
        return self._run_found(text, found)

    def _run_found(self, text: str, found: tuple[str, dict]) -> Reply | None:
        if found[0] not in self.toolbox.names:
            return None
        name, args = found
        result, is_error, entry = run_tool(self.toolbox, name, args)
        if is_error and name == "power_control" and args.get("action") == "confirm":
            # „taip“ be laukiančio išjungimo – atsakymas į Claude klausimą, ne patvirtinimas
            return None
        entry["via"] = "router"
        self.log.write("tool_call", request=text, **entry)
        return Reply(f"Atsiprašau, {result}" if is_error else str(result), [entry])

    def handle_fallback(self, text: str) -> Reply | None:
        """„atidaryk Word“, „uždaryk Notepad“: bet kuri programa, kai niekas kitas komandos neatpažino."""
        for matcher in getattr(self.toolbox, "fallbacks", []):
            try:
                found = matcher.match(text)
            except Exception:  # atpažinimas niekada neturi sugadinti komandos – tegul sprendžia Claude
                found = None
            if found and found[0] in self.toolbox.names:
                name, args = found
                result, is_error, entry = run_tool(self.toolbox, name, args)
                if is_error:
                    return None  # tegul Claude paaiškina ar pabando kitaip
                entry["via"] = "router"
                self.log.write("tool_call", request=text, **entry)
                return Reply(str(result), [entry])
        return None

    def handle(self, text: str) -> Reply | None:
        if self.translator is not None:
            reply = self.translator.handle(text)
            if reply is not None:
                return reply
        if self.automations is not None:
            # Pirmiau už siurblį ir kt.: „kai išeinu iš namų, įjunk siurblį“ – taisyklė, o ne komanda dabar
            answer = self.automations.handle(text)
            if answer is not None:
                entry = {"tool": "automation", "ok": True, "via": "router"}
                self.log.write("tool_call", request=text, **entry)
                return Reply(answer, [entry])
        found = self.match_action(text)
        if found is None:
            reply = self.handle_quick(text)
            if reply is None and self.automations is not None:
                # „Taip“ į „Gal įjungti nakties režimą?“ (jei nelaukia kompiuterio išjungimo patvirtinimas)
                answer = self.automations.handle_answer(text)
                if answer is not None:
                    entry = {"tool": "automation_offer", "ok": True, "via": "router"}
                    self.log.write("tool_call", request=text, **entry)
                    return Reply(answer, [entry])
            if reply is None and self.toolbox is not None:
                reply = self.handle_fallback(text)
            return reply
        tool, app_id = found
        try:
            if tool == "launch_app":
                app = self.launcher.launch(app_id)
                reply = f"Paleidžiu {app.name}."
            else:
                app, was_running = self.launcher.close(app_id)
                reply = f"Uždariau {app.name}." if was_running else f"{app.name} ir taip neveikia."
                if not was_running and self._last_verb in MISHEARD_ON_VERBS:
                    tool = "launch_app"  # tikriausiai buvo „įjunk“
                    app = self.launcher.launch(app_id)
                    reply = f"Paleidžiu {app.name}."
        except (AppNotAllowed, LaunchFailed) as exc:
            entry = {"tool": tool, "app_id": app_id, "ok": False, "error": str(exc), "via": "router"}
            self.log.write("tool_call", request=text, **entry)
            return Reply(f"Atsiprašau, {exc}", [entry])
        entry = {"tool": tool, "app_id": app_id, "ok": True, "via": "router"}
        self.log.write("tool_call", request=text, **entry)
        if self.personality is not None and (tool == "launch_app" or was_running):
            reply = self.personality.spice(reply, "launch" if tool == "launch_app" else "close", app_id)
        return Reply(reply, [entry])
