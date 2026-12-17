"""„Jarvis, atšauk“: paskutinio veiksmo atšaukimas.

Po kiekvieno sėkmingo įrankio iškvietimo įsimenama, kaip jį atšaukti:
- programos ar svetainės atidarymas -> naujai atsiradę tos programos langai uždaromi gražiai (kaip X);
- programos ar lango uždarymas -> programa atidaroma vėl;
- garsiau / tyliau, nutildymas, pauzė / tęsimas, pranešimai, žaidimų režimas, Discord mikrofonas -> priešingai;
- Chrome kortelės: nauja -> uždaroma, uždaryta -> atkuriama;
- lango sumažinimas / išdidinimas / perkėlimas -> grąžinama, kaip buvo;
- tekstas, įrašytas su computer -> Ctrl+Z tame pačiame lange;
- kompiuterio išjungimas ar perkrovimas -> atšaukiamas.
Atšaukimų istorija – 10 paskutinių veiksmų per 15 minučių; „atšauk“ kelis kartus iš eilės eina vis toliau atgal.
Neatšaukiami veiksmai (failų ištrynimas į Šiukšlinę, žinutės) – Jarvis taip ir pasako.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from .base import Tool, ToolError, tool
from .windows import TERMINAL_WINDOWS, normalize

MAX_ENTRIES = 10
MAX_AGE_S = 15 * 60
PHRASES = {
    "atsauk", "atsauk tai", "atsauk paskutini veiksma", "atsauk veiksma", "atsauk ka padarei", "atsaukti",
    "grazink kaip buvo", "grazink atgal kaip buvo", "anuliuok", "undo", "atsauk paskutini", "atsauk paskutine komanda",
}
# Įrankiai, kurių neatšaukiame ir apie kuriuos nieko neįsimename (tik skaito arba patys yra atšaukimas)
READ_ONLY = {"list_windows", "list_programs", "look_at_screen", "undo_last", "confirm_action", "screenshot"}
# Paprasti priešingi veiksmai: (įrankis, veiksmas) -> funkcija, grąžinanti priešingus argumentus
SIMPLE: dict[tuple[str, Any], Callable[[dict], tuple[str, dict]]] = {
    ("media_control", "volume_up"): lambda a: ("media_control", {"action": "volume_down", "amount": a.get("amount", 0)}),
    ("media_control", "volume_down"): lambda a: ("media_control", {"action": "volume_up", "amount": a.get("amount", 0)}),
    ("media_control", "mute"): lambda a: ("media_control", {"action": "mute", "amount": 0}),
    ("media_control", "pause"): lambda a: ("media_control", {"action": "play", "amount": 0}),
    ("media_control", "play"): lambda a: ("media_control", {"action": "pause", "amount": 0}),
    ("media_control", "play_pause"): lambda a: ("media_control", {"action": "play_pause", "amount": 0}),
    ("chrome_control", "new_tab"): lambda a: ("chrome_control", {"action": "close_tab", "tab_number": 0}),
    ("chrome_control", "close_tab"): lambda a: ("chrome_control", {"action": "reopen_tab", "tab_number": 0}),
    ("chrome_control", "reopen_tab"): lambda a: ("chrome_control", {"action": "close_tab", "tab_number": 0}),
    ("chrome_control", "back"): lambda a: ("chrome_control", {"action": "forward", "tab_number": 0}),
    ("chrome_control", "forward"): lambda a: ("chrome_control", {"action": "back", "tab_number": 0}),
    ("chrome_control", "fullscreen"): lambda a: ("chrome_control", {"action": "fullscreen", "tab_number": 0}),
    ("notifications", True): lambda a: ("notifications", {"enabled": False}),
    ("notifications", False): lambda a: ("notifications", {"enabled": True}),
    ("game_mode", "start"): lambda a: ("game_mode", {"action": "stop"}),
    ("game_mode", "stop"): lambda a: ("game_mode", {"action": "start"}),
    ("discord_control", "mute"): lambda a: ("discord_control", {"action": "mute"}),
    ("discord_control", "deafen"): lambda a: ("discord_control", {"action": "deafen"}),
    ("window_control", "show_desktop"): lambda a: ("window_control", {"action": "show_desktop", "window": ""}),
    ("close_app", None): lambda a: ("launch_app", {"app_id": a.get("app_id", "")}),
    ("close_program", None): lambda a: ("open_program", {"name": a.get("name", "")}),
    # Home Assistant: įjungta šviesa -> išjungiama, nuleistos žaliuzės -> pakeliamos
    ("home_assistant", "on"): lambda a: ("home_assistant", {**a, "action": "off"}),
    ("home_assistant", "off"): lambda a: ("home_assistant", {**a, "action": "on"}),
    ("home_assistant", "close"): lambda a: ("home_assistant", {**a, "action": "open"}),
    ("home_assistant", "lock"): lambda a: ("home_assistant", {**a, "action": "unlock", "confirmed": False}),
    ("power_control", "shutdown"): lambda a: ("power_control", {"action": "cancel", "confirmed": False}),
    ("power_control", "restart"): lambda a: ("power_control", {"action": "cancel", "confirmed": False}),
    ("power_control", "confirm"): lambda a: ("power_control", {"action": "cancel", "confirmed": False}),
}
# Atidaro naują langą ar kortelę naršyklėje
OPENS_BROWSER = {"open_website", "youtube_play", "web_search"}
WHAT = {
    "launch_app": "programos paleidimą", "open_program": "programos atidarymą", "close_app": "programos uždarymą",
    "close_program": "programos uždarymą", "media_control": "garso ar muzikos veiksmą",
    "chrome_control": "naršyklės veiksmą", "notifications": "pranešimų nustatymą", "game_mode": "žaidimų režimą",
    "discord_control": "Discord veiksmą", "window_control": "lango veiksmą", "power_control": "išjungimą",
    "computer": "įrašytą tekstą",
}


@dataclass
class Entry:
    what: str
    run: Callable[[], str]
    at: float


class UndoLog:
    def __init__(self, toolbox=None, windows=None, programs=None, clock: Callable[[], float] = time.monotonic):
        self.toolbox = toolbox
        self.windows = windows  # WindowManager: langų sąrašas prieš ir po programos atidarymo
        self.programs = programs  # ProgramControl: programos proceso pavadinimas
        self._clock = clock
        self.entries: list[Entry] = []
        self.last_skipped = ""  # paskutinis veiksmas, kurio atšaukti negalima
        self._undoing = False

    # ---------- įsiminimas ----------

    def push(self, what: str, run: Callable[[], str]) -> None:
        self.entries.append(Entry(what, run, self._clock()))
        del self.entries[:-MAX_ENTRIES]
        self.last_skipped = ""

    def before(self, name: str, args: dict) -> Any:
        """Būsena prieš veiksmą (atidarytų langų sąrašas, lango padėtis)."""
        if self.windows is None:
            return None
        desktop = self.windows.desktop
        try:
            if name in ("launch_app", "open_program") or name in OPENS_BROWSER:
                return {w.hwnd for w in desktop.windows()}
            if name == "window_control" and args.get("action") in ("minimize", "maximize"):
                found = self.windows.find(str(args.get("window", "")))
                if found:
                    return found[0].hwnd, desktop.is_maximized(found[0].hwnd)
            if name == "computer" and args.get("action") == "type":
                win = desktop.foreground()
                return win.hwnd if win else None
        except Exception:  # įsiminimas niekada neturi sugadinti paties veiksmo
            return None
        return None

    def after(self, name: str, args: dict, state: Any) -> None:
        if self._undoing:
            return  # pats atšaukimas (pvz. „tyliau“ vietoj „garsiau“) neįsimenamas, kitaip „atšauk“ jį grąžintų
        if name == "close_program" and args.get("force"):
            return  # priverstinis uždarymas dar laukia „taip“, o atkurti prarastų duomenų vis tiek negalima
        if name in READ_ONLY or name == "window_layout":  # window_layout įsimena pats (tiksli padėtis)
            return
        key = args.get("action", args.get("enabled")) if name not in ("close_app", "close_program") else None
        inverse = SIMPLE.get((name, key))
        if inverse is not None:
            tool_name, inverse_args = inverse(args)
            self.push(WHAT.get(name, "veiksmą"), lambda: self._run(tool_name, inverse_args))
            return
        if name in ("launch_app", "open_program") or name in OPENS_BROWSER:
            if isinstance(state, set):
                self.push(WHAT.get(name, "atidarymą"), lambda: self._close_new(name, args, state))
            return
        if name == "window_control" and isinstance(state, tuple):
            hwnd, maximized = state
            self.push(WHAT[name], lambda: self._restore(hwnd, maximized))
            return
        if name == "computer" and args.get("action") == "type" and state:
            self.push(WHAT[name], lambda: self._ctrl_z(state))
            return
        if name == "computer":
            return  # pelės paspaudimų atšaukti negalima, bet ir ankstesnių veiksmų neužgožiame
        self.last_skipped = name

    # ---------- atšaukimas ----------

    def _run(self, name: str, args: dict) -> str:
        return str(self.toolbox.run(name, args))

    def _close_new(self, name: str, args: dict, before: set[int]) -> str:
        desktop = self.windows.desktop
        exes: set[str] = set()
        if name == "launch_app" and self.toolbox is not None:
            app = self.toolbox.launcher.apps.get(args.get("app_id", ""))
            exes = {p.lower() for p in app.processes} if app else set()
        elif name == "open_program" and self.programs is not None:
            from .programs import PROCESS_NAMES

            q = self.programs._query(str(args.get("name", "")))
            found = self.programs.find(str(args.get("name", "")), refresh=False)
            exe = PROCESS_NAMES.get(q) or (PROCESS_NAMES.get(normalize(found[0].name)) if found else None)
            exes = {exe} if exe else set()
        elif name in OPENS_BROWSER:
            exes = {"chrome.exe", "msedge.exe", "firefox.exe"}
        new = [w for w in desktop.windows() if w.hwnd not in before]
        protected = self.windows._protected_windows(new) if new else set()
        targets = [w for w in new if w.hwnd not in protected and w.process.lower() not in TERMINAL_WINDOWS
                   and (not exes or w.process.lower() in exes)]
        if not targets and name in OPENS_BROWSER:
            # Svetainė atsidarė naujoje esamo lango kortelėje: ją ir uždarome
            return self._run("chrome_control", {"action": "close_tab", "tab_number": 0})
        if not targets and name == "launch_app" and exes:
            app, _ = self.toolbox.launcher.close(args.get("app_id", ""))
            return f"Uždariau {app.name}."
        if not targets:
            raise ToolError("Naujo lango, kurį uždaryti, neberandu – gal jau uždarytas.")
        for w in targets[:5]:
            desktop.close(w.hwnd)
        return "Uždariau, ką ką tik atidariau."

    def _restore(self, hwnd: int, maximized: bool) -> str:
        desktop = self.windows.desktop
        if maximized:
            desktop.maximize(hwnd)
        else:
            desktop.restore(hwnd)
        return "Grąžinau langą, kaip buvo."

    def _ctrl_z(self, hwnd: int) -> str:
        desktop = self.windows.desktop
        win = desktop.foreground()
        if win is None or win.hwnd != hwnd:
            if not desktop.focus(hwnd):
                raise ToolError("Lango, kuriame rašiau, neberandu.")
        desktop.press("ctrl", "z")
        return "Atšaukiau įrašytą tekstą."

    def undo(self) -> str:
        now = self._clock()
        self.entries = [e for e in self.entries if now - e.at <= MAX_AGE_S]
        if not self.entries:
            if self.last_skipped:
                raise ToolError("Paskutinio veiksmo atšaukti negaliu.")
            raise ToolError("Nėra ką atšaukti.")
        entry = self.entries.pop()
        self._undoing = True
        try:
            done = entry.run()
        finally:
            self._undoing = False
        return f"Atšaukiau {entry.what}. {done}".strip()

    # ---------- greita komanda ir įrankis ----------

    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        from ..quick import FILLER

        phrase = " ".join(w for w in normalize(text).split() if w not in FILLER)
        return ("undo_last", {}) if phrase in PHRASES else None

    def tool(self) -> Tool:
        return tool(
            "undo_last",
            "Atšaukia paskutinį Jarvio veiksmą („atšauk“, „grąžink kaip buvo“): uždaro ką tik atidarytą programą ar "
            "svetainę, vėl atidaro uždarytą programą, grąžina garsą, langų padėtį, Chrome kortelę, atšaukia "
            "įrašytą tekstą (Ctrl+Z) ar kompiuterio išjungimą. Kviečiant dar kartą – vis ankstesnis veiksmas.",
            {},
            lambda _a: self.undo(),
        )
