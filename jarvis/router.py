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
SOUND_VERBS = {"grok", "pagrok", "leisk", "uzleisk", "pagarsink", "patildyk", "patylink", "pritildyk", "nutildyk",
               "nustatyk", "padaryk", "pakeisk", "pristabdyk", "tesk"}
# Whisper „įjunk“ dažnai užrašo kaip „išjunk“. Jei „išjunk X“, o X neveikia, vartotojas beveik visada
# norėjo jį įjungti, todėl paleidžiame (o „uždaryk X“ lieka tik uždarymu).
MISHEARD_ON_VERBS = {"isjunk", "isjunkite", "isjungti", "isciunk", "isciung"}
# Kiek panašus turi būti žodis, kad atpažintume ir kreivai užrašytą („uzdarik“, „kreid“)
FUZZY_CUTOFF = 0.75
# Tiek panašus pavadinimas dar nevykdomas, bet Jarvis paklausia „Ar norėjai paleisti ...?“
NEAR_CUTOFF = 0.55
AMBIGUOUS_GAP = 0.1  # jei dvi skirtingos programos tiek panašios – klausiame, kurios
FILLER = {"jarvis", "jarvi", "prasau", "pone", "man", "gal", "gali", "galetum", "galite", "please", "jau", "dabar", "greitai", "tuoj", "tuojau", "nu"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def drop_misheard_name(text: str) -> str:
    """„Žalgiris paleisk muziką“ -> „paleisk muziką“: „Jarvis“ kartais išgirstamas kaip „Žalgiris“ (logai).
    Tik kai po vardo iškart eina komandos veiksmažodis; „Žalgiris žais su kuo?“ nekeičiama."""
    head, _, rest = text.strip().partition(" ")
    words = normalize(rest).split()
    if normalize(head) == "zalgiris" and words and words[0] in LAUNCH_VERBS | CLOSE_VERBS | SOUND_VERBS:
        return rest.strip()
    return text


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
        self.offers = None  # kas laukia „taip“ / „ne“ (Automations; ir debesyje, kur taisyklių nėra); nustato serveris
        self.early: list = []  # tikrinama prieš atmintį („išmok mano veidą“ – ne faktas įsiminti); nustato serveris
        self.personality = None  # Jarvio charakteris: kartais šmaikšti frazė prie atsakymo; nustato serveris
        self.clarifier = None  # pasitikslinimai („Kompiuteryje ar televizoriuje?“, „Ar norėjai ...?“); nustato serveris
        self.learned = None  # išmoktos frazės (learned.py), taip pat ir iš vakaro peržiūros; nustato serveris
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
        name = " ".join(words[1:])
        app_id = self.aliases.get(name) or self._unambiguous(name)
        if app_id is None or (tool == "close_app" and app_id not in self.launcher.closable):
            return None  # uždaryti negalima – tegul Claude mandagiai paaiškina
        return tool, app_id

    def _unambiguous(self, name: str) -> str | None:
        """Kreivai išgirstas pavadinimas -> programa, bet tik jei ji viena tikėtina. Jei panašios dvi skirtingos
        („raideri“: Raid ar Rider?), grąžina None – tada near_miss paklausia, kurios norėta."""
        scored = []
        for alias in difflib.get_close_matches(name, list(self.aliases), n=6, cutoff=FUZZY_CUTOFF):
            scored.append((difflib.SequenceMatcher(None, name, alias).ratio(), self.aliases[alias]))
        if not scored:
            return None
        scored.sort(reverse=True)
        best, app_id = scored[0]
        if any(other != app_id and best - score < AMBIGUOUS_GAP for score, other in scored[1:]):
            return None
        return app_id

    def match(self, text: str) -> str | None:
        """Programos ID, jei tai „paleisk <programa>“."""
        found = self.match_action(text)
        return found[1] if found and found[0] == "launch_app" else None

    def _clarified(self, text: str) -> Reply | None:
        """Atsakymas į Jarvio klausimą („Kompiuteryje ar televizoriuje?“, „Ar norėjai paleisti Raid?“)."""
        answer = self.clarifier.answer(text) if self.clarifier is not None else None
        if answer is None:
            return None
        found = answer.found
        if answer.kind == "place":
            self.clarifier.used(answer.place or "")
        if answer.kind == "place" and answer.place == "tv":
            found = self._on_tv(answer.original)
            if not found:
                return None
        if found is None:  # „ne“
            entry = {"tool": "clarify", "ok": True, "via": "router", "answer": "no"}
            self.log.write("tool_call", request=text, **entry)
            from .clarify import NOT_NOW

            return Reply(NOT_NOW, [entry])
        return self._run_found(answer.original, found)

    def _on_tv(self, text: str) -> tuple[str, dict] | None:
        """Ta pati komanda, bet televizoriuje („paleisk Believer“ -> lg_tv youtube „Believer“)."""
        for device in self.home:
            found = device.match(f"{text} per televizorių")
            if found:
                return found
        return None

    def _ask(self, text: str, question: str, kind: str) -> Reply:
        entry = {"tool": "clarify", "ok": True, "via": "router", "kind": kind}
        self.log.write("tool_call", request=text, **entry)
        return Reply(question, [entry])

    def _match_found(self, text: str) -> tuple[str, dict] | None:
        found = None
        for matcher in self.early if self.toolbox is not None else []:
            found = found or matcher.match(text)
        if found is None and self.daily and self.toolbox is not None:
            found = self.daily.match(text)
        for device in self.home if self.toolbox is not None else []:
            found = found or device.match(text)
        return found or (self.quick.match(text) if self.quick else None)

    def recognize(self, text: str) -> tuple[str, dict] | None:
        """Ką Jarvis darytų su fraze be Claude – nieko nevykdant (vakaro peržiūros regresijos patikrai)."""
        found = self.match_action(text)
        if found is not None:
            return found[0], {"app_id": found[1]}
        found = self.learned.peek(text) if self.learned is not None else None
        for device in self.home:
            found = found or device.match(text)
        return found or (self.quick.match(text) if self.quick else None)

    def handle_quick(self, text: str) -> Reply | None:
        if self.toolbox is not None:
            reply = self._clarified(text)
            if reply is not None:
                return reply
        found = self._match_found(text)
        if found is None and self.toolbox is not None and self.clarifier is not None and self.learned is not None:
            # Frazė anksčiau nepavyko, o pakartojus kitais žodžiais pavyko – paklausiame, ar to ir norima
            suggestion = self.learned.suggest(text)
            if suggestion is not None:
                key, said, sfound = suggestion
                question = self.clarifier.confirm(text, sfound, f"Ar turėjai omeny „{said.strip(' .?!')}“?",
                                                  lambda yes, key=key: self.learned.answered(key, yes))
                return self._ask(text, question, "learned")
        if found is None or found[0] not in self.toolbox.names:
            return None
        if self._volume_of_what(text, found):
            return None  # ką tik žiūrėtas televizorius, o „garsas 30“ be vietos – iš pokalbio supras Claude
        if self.clarifier is not None and self.clarifier.needs(text, found):
            # Televizorius ką tik naudotas („įjunk televizorių“, YouTube jame) – rodome jame, neklausdami
            on_tv = self._on_tv(text) if self.clarifier.tv_recent() else None
            if on_tv is not None:
                return self._run_found(text, on_tv)
            entry = {"tool": "clarify", "ok": True, "via": "router", "options": ["pc", "tv"]}
            self.log.write("tool_call", request=text, **entry)
            return Reply(self.clarifier.ask(text, found), [entry])
        return self._run_found(text, found)

    def _volume_of_what(self, text: str, found: tuple[str, dict]) -> bool:
        from .clarify import place_of

        return (found[0] == "media_control" and found[1].get("action") == "set_volume"
                and self.clarifier is not None and self.clarifier.tv_recent() and place_of(text) is None)

    def near_miss(self, text: str) -> Reply | None:
        """„Paleisk Raidas Šedou“: veiksmažodis aiškus, o programa – tik panaši. Užuot leidę Claude spėti,
        paklausiame „Ar norėjai paleisti Raid?“ (arba „Raid ar Rider?“, jei panašios kelios)."""
        if self.clarifier is None or self.toolbox is None:
            return None
        words = [w for w in normalize(text).split() if w not in FILLER]
        if not 2 <= len(words) <= 4:
            return None
        verb = _closest(words[0], LAUNCH_VERBS | CLOSE_VERBS)
        if verb is None:
            return None
        tool = "launch_app" if verb in LAUNCH_VERBS else "close_app"
        name = " ".join(words[1:])
        ids: list[str] = []
        for alias in difflib.get_close_matches(name, list(self.aliases), n=4, cutoff=NEAR_CUTOFF):
            app_id = self.aliases[alias]
            if app_id not in ids and (tool == "launch_app" or app_id in self.launcher.closable):
                ids.append(app_id)
        if not ids or tool not in self.toolbox.names:
            return None
        apps = [self.launcher.apps[i] for i in ids[:3] if i in self.launcher.apps]
        if not apps:
            return None
        if len(apps) == 1:
            doing = "paleisti" if tool == "launch_app" else "uždaryti"
            question = self.clarifier.confirm(text, (tool, {"app_id": apps[0].app_id}),
                                              f"Ar norėjai {doing} {apps[0].name}?")
        else:
            question = self.clarifier.choose(text, {a.name: (tool, {"app_id": a.app_id}) for a in apps})
        return self._ask(text, question, "near_miss")

    def _run_found(self, text: str, found: tuple[str, dict]) -> Reply | None:
        if found[0] not in self.toolbox.names:
            return None
        name, args = found
        result, is_error, entry = run_tool(self.toolbox, name, args)
        if name == "lg_tv" and not is_error and self.clarifier is not None and args.get("action") != "off":
            self.clarifier.used("tv")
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
            offers = self.offers or self.automations
            if reply is None and offers is not None:
                # „Taip“ į „Gal įjungti nakties režimą?“ (jei nelaukia kompiuterio išjungimo patvirtinimas)
                answer = offers.handle_answer(text)
                if answer is not None:
                    entry = {"tool": "automation_offer", "ok": True, "via": "router"}
                    self.log.write("tool_call", request=text, **entry)
                    return Reply(answer, [entry])
            if reply is None and self.toolbox is not None:
                reply = self.handle_fallback(text)
            if reply is None:
                reply = self.near_miss(text)
            return reply
        tool, app_id = found
        undo = getattr(self.toolbox, "undo", None)
        undo_state = undo.before("launch_app", {"app_id": app_id}) if undo is not None else None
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
        if undo is not None and (tool == "launch_app" or was_running):
            undo.after(tool, {"app_id": app_id}, undo_state)  # „Jarvis, atšauk“
        if self.personality is not None and (tool == "launch_app" or was_running):
            reply = self.personality.spice(reply, "launch" if tool == "launch_app" else "close", app_id)
        return Reply(reply, [entry])
