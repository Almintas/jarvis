"""Bet kurios įdiegtos programos atidarymas ir uždarymas: „atidaryk Word“, „paleisk skaičiuotuvą“,
„uždaryk Notepad“.

Programų sąrašas sudaromas iš to paties, ką vartotojas mato Start meniu: Start meniu ir darbalaukio nuorodų
(.lnk, .url) bei Microsoft Store programų (Get-StartApps). Claude perduoda tik pavadinimą – jokių kelių ar
komandų; paleidžiama tik rasta nuoroda, lygiai kaip spustelėjus ją Start meniu. Išdiegimo nuorodos praleidžiamos.

Uždarymas: gražiai (kaip paspaudus X – programa pati paklaus dėl neišsaugotų duomenų). Priverstinis uždarymas
(prarandami neišsaugoti duomenys) – tik vartotojui patvirtinus „taip“. Jarvio, terminalų ir sistemos procesų
neliečiame.
"""

from __future__ import annotations

import difflib
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .base import Tool, ToolError, tool
from .confirm import Confirmations
from .windows import TERMINAL_WINDOWS, WindowManager, normalize

SKIP_WORDS = ("uninstall", "isdiegti", "pasalinti", "readme", "read me", "license", "licencija", "help",
              "documentation", "website", "release notes", "manual", "web site", "support")
# Lietuviški pavadinimai -> kaip programa vadinasi Start meniu (angliška Windows)
LT_NAMES = {
    "skaiciuotuvas": "calculator", "skaiciuotuva": "calculator", "skaiciuokle": "calculator",
    "uzrasine": "notepad", "uzrasu knygele": "notepad", "notepada": "notepad", "bloknota": "notepad",
    "nustatymai": "settings", "nustatymus": "settings", "nustatymu": "settings",
    "failu narsykle": "file explorer", "failu narsykle explorer": "file explorer", "explorer": "file explorer",
    "failus": "file explorer", "aplankus": "file explorer",
    "uzduociu tvarkykle": "task manager", "uzduociu tvarkykle task manager": "task manager",
    "valdymo skydas": "control panel", "valdymo skyda": "control panel",
    "kamera": "camera", "kamera programa": "camera", "kalendorius": "calendar", "kalendoriu": "calendar",
    "pastas": "outlook", "pasta": "outlook", "nuotraukos": "photos", "nuotraukas": "photos",
    "laikrodis": "clock", "laikrodi": "clock", "zemelapiai": "maps", "zemelapius": "maps",
    "piesimo programa": "paint", "paintas": "paint", "painta": "paint", "zirkles": "snipping tool",
    "ekrano karpymo irankis": "snipping tool", "vordas": "word", "vorda": "word", "ekselis": "excel",
    "eksceli": "excel", "excelis": "excel", "excel": "excel", "powerpointas": "powerpoint",
    "edzas": "microsoft edge", "edge": "microsoft edge", "parduotuve": "microsoft store",
    "vs code": "visual studio code", "vs kodas": "visual studio code", "vskodas": "visual studio code",
    "steamas": "steam", "steama": "steam", "discorda": "discord", "spotifaju": "spotify",
}
# Kaip programa vadinasi procese (uždarymui pagal pavadinimą)
PROCESS_NAMES = {
    "word": "winword.exe", "excel": "excel.exe", "powerpoint": "powerpnt.exe", "outlook": "outlook.exe",
    "notepad": "notepad.exe", "calculator": "calculatorapp.exe", "paint": "mspaint.exe",
    "microsoft edge": "msedge.exe", "edge": "msedge.exe", "chrome": "chrome.exe", "google chrome": "chrome.exe",
    "firefox": "firefox.exe", "spotify": "spotify.exe", "discord": "discord.exe", "steam": "steam.exe",
    "settings": "systemsettings.exe", "task manager": "taskmgr.exe", "photos": "photos.exe",
    "vlc": "vlc.exe", "teams": "ms-teams.exe", "zoom": "zoom.exe", "telegram": "telegram.exe",
    "whatsapp": "whatsapp.exe", "obs": "obs64.exe", "vs code": "code.exe", "visual studio code": "code.exe",
    "snipping tool": "snippingtool.exe", "file explorer": "explorer.exe",
}
# Šių procesų niekada neužbaigiame priverstinai (sistema subyrėtų arba tai Jarvis)
NEVER_KILL = {"explorer.exe", "dwm.exe", "csrss.exe", "winlogon.exe", "lsass.exe", "services.exe", "svchost.exe",
              "smss.exe", "wininit.exe", "system", "registry", "fontdrvhost.exe", "sihost.exe", "ctfmon.exe",
              "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "textinputhost.exe",
              "python.exe", "pythonw.exe", "py.exe", "msmpeng.exe", "securityhealthservice.exe",
              "applicationframehost.exe"}  # Microsoft Store programų rėmas – bendras visoms tokioms programoms
MATCH_CUTOFF = 0.72
QUICK_CUTOFF = 0.88  # be AI („atidaryk X“) – tik kai tikrai aišku
REFRESH_S = 120.0


@dataclass(frozen=True)
class Program:
    name: str
    target: str  # .lnk/.url kelias arba Microsoft Store programos AppID
    store: bool = False


def _start_dirs() -> list[tuple[Path, bool]]:
    """(aplankas, ar ieškoti poaplankiuose). Darbalaukyje – tik viršutinės nuorodos: ten būna didelių projektų."""
    env = os.environ
    dirs = [
        (Path(env.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs", True),
        (Path(env.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs", True),
        (Path(env.get("PUBLIC", r"C:\Users\Public")) / "Desktop", False),
        (Path.home() / "Desktop", False),
        (Path.home() / "OneDrive" / "Desktop", False),
    ]
    return [(d, deep) for d, deep in dirs if str(d) and d.is_dir()]


def _scan_shortcuts(dirs: list[tuple[Path, bool]]) -> list[Program]:
    found = []
    for root, deep in dirs:
        for path in root.rglob("*") if deep else root.glob("*"):
            if path.suffix.lower() in (".lnk", ".url", ".appref-ms") and path.is_file():
                found.append(Program(path.stem, str(path)))
    return found


def _store_apps() -> list[Program]:
    """Microsoft Store ir sistemos programos (Skaičiuotuvas, Nustatymai, Nuotraukos ...)."""
    if sys.platform != "win32":
        return []
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             # Be UTF-8 PowerShell rašo konsolės koduote: „Skaičiuotuvas“ virsta „Skai?iuotuvas“
             "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
             "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
            encoding="utf-8", errors="replace",
        ).stdout
        data = json.loads(out or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    if isinstance(data, dict):
        data = [data]
    return [Program(str(d.get("Name") or ""), str(d.get("AppID") or ""), store=True)
            for d in data if d.get("Name") and d.get("AppID")]


def _default_programs() -> list[Program]:
    return _scan_shortcuts(_start_dirs()) + _store_apps()


def _default_start(program: Program) -> None:
    if program.store:
        # Taip pat, kaip Start meniu: per „shell:AppsFolder“ (be komandinės eilutės)
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{program.target}"], shell=False)
    else:
        os.startfile(program.target)  # type: ignore[attr-defined]


def _default_kill(pid: int) -> None:
    import psutil

    psutil.Process(pid).kill()


def _score(query: str, name: str) -> float:
    if query == name:
        return 1.0
    q_words, n_words = query.split(), name.split()
    if q_words and all(w in n_words for w in q_words):
        # „word“ -> „word“ (ne „wordpad“); trumpesnis pavadinimas geresnis
        return 0.95 - 0.01 * (len(n_words) - len(q_words))
    if n_words and all(w in q_words for w in n_words) and len(name) >= 4:
        return 0.9
    return difflib.SequenceMatcher(None, query, name).ratio()


def _label(window) -> str:
    """Kaip pavadinti programą atsakyme: Microsoft Store programos (Skaičiuotuvas) – pagal lango pavadinimą."""
    if window.process.lower() == "applicationframehost.exe":
        return window.title
    return window.process.removesuffix(".exe").removesuffix(".EXE")


class ProgramControl:
    def __init__(
        self,
        windows: WindowManager,
        confirmations: Confirmations,
        programs: Callable[[], list[Program]] | None = None,
        start: Callable[[Program], None] | None = None,
        kill: Callable[[int], None] = _default_kill,
        clock: Callable[[], float] = time.monotonic,
        launcher=None,
    ):
        self.windows = windows
        self.confirmations = confirmations
        # Numatytosios funkcijos ieškomos kvietimo metu (testuose jas lengva pakeisti)
        self._programs = programs or (lambda: _default_programs())
        self._start = start or (lambda p: _default_start(p))
        self._kill = kill
        self._clock = clock
        self.launcher = launcher  # leidžiamų programų sąrašas (apps.json): jose nurodyti paleidimo būdai pirmesni
        self._cache: list[Program] | None = None
        self._loaded_at = 0.0

    # ---------- programų sąrašas ----------

    def programs(self, refresh: bool = False) -> list[Program]:
        if self._cache is None or (refresh and self._clock() - self._loaded_at > REFRESH_S):
            items = [p for p in self._programs() if not any(w in normalize(p.name) for w in SKIP_WORDS)]
            seen, unique = set(), []
            for p in items:
                key = normalize(p.name)
                if key and key not in seen:
                    seen.add(key)
                    unique.append(p)
            self._cache, self._loaded_at = unique, self._clock()
        return self._cache

    @staticmethod
    def _query(name: str) -> str:
        q = normalize(name)
        return LT_NAMES.get(q, q)

    def find(self, name: str, cutoff: float = MATCH_CUTOFF, refresh: bool = True) -> tuple[Program, float] | None:
        q = self._query(name)
        if len(q) < 2:
            return None
        for again in (False, True) if refresh else (False,):  # neradus – dar kartą perskaitome (gal ką tik įdiegta)
            best = max(((p, _score(q, normalize(p.name))) for p in self.programs(again)),
                       key=lambda t: t[1], default=None)
            if best and best[1] >= cutoff:
                return best
        return None

    def _allowlisted(self, name: str) -> str | None:
        if self.launcher is None:
            return None
        q = normalize(name)
        for app in self.launcher.apps.values():
            if q in {normalize(a) for a in (app.app_id, app.name, *app.aliases)}:
                return app.app_id
        return None

    # ---------- atidarymas ----------

    def open(self, name: str) -> str:
        app_id = self._allowlisted(name)
        if app_id:
            return f"{self.launcher.launch(app_id).name} paleistas."
        found = self.find(name)
        if found is None:
            close = self.suggest(name)
            hint = f" Gal turėjai omenyje: {', '.join(close)}?" if close else ""
            raise ToolError(f"Programos „{name}“ kompiuteryje neradau.{hint}")
        program = found[0]
        try:
            self._start(program)
        except OSError as exc:
            raise ToolError(f"Nepavyko atidaryti {program.name}: {exc}") from exc
        return f"Atidarau {program.name}."

    def suggest(self, name: str, n: int = 3) -> list[str]:
        names = {normalize(p.name): p.name for p in self.programs()}
        return [names[k] for k in difflib.get_close_matches(self._query(name), list(names), n=n, cutoff=0.5)]

    def list_programs(self, query: str = "") -> str:
        names = sorted({p.name for p in self.programs(refresh=True)}, key=str.lower)
        if query:
            q = self._query(query)
            names = [n for n in names if q in normalize(n)] or self.suggest(query, 10)
        if not names:
            return "Tokių programų neradau."
        shown = names[:60]
        more = f" ir dar {len(names) - len(shown)}" if len(names) > len(shown) else ""
        return "Įdiegtos programos: " + "; ".join(shown) + more + "."

    # ---------- uždarymas ----------

    def _targets(self, name: str, by_title: bool = True):
        """Atitinkantys langai (be Jarvio ir terminalų)."""
        q = self._query(name)
        exe = PROCESS_NAMES.get(q)
        found = self.find(name, cutoff=0.85, refresh=False) if exe is None else None
        if found:
            exe = PROCESS_NAMES.get(normalize(found[0].name))
        wins = self.windows.desktop.windows()
        compact = q.replace(" ", "")

        def matches(w) -> bool:
            proc = w.process.lower()
            if exe and proc == exe:
                return True
            if proc.removesuffix(".exe").replace(" ", "") == compact:
                return True
            return by_title and len(q) >= 3 and q in normalize(w.title)

        hits = [w for w in wins if matches(w)]
        if exe == "explorer.exe":  # tik failų naršyklės langai, ne darbalaukis ar užduočių juosta
            hits = [w for w in hits if w.title and w.title != "Program Manager"]
        protected = self.windows._protected_windows(hits) if hits else set()
        hits = [w for w in hits if w.hwnd not in protected and w.process.lower() not in TERMINAL_WINDOWS]
        return hits

    def close(self, name: str, force: bool = False) -> str:
        hits = self._targets(name)
        if not hits:
            raise ToolError(f"Atidaryto lango „{name}“ neradau. Terminalams naudok close_terminals.")
        if force:
            pids = sorted({w.pid for w in hits if w.process.lower() not in NEVER_KILL})
            if not pids:
                # Microsoft Store programų (Skaičiuotuvas) langas priklauso bendram rėmui ApplicationFrameHost:
                # tikras procesas randamas pagal pavadinimą (calculatorapp.exe)
                exe = PROCESS_NAMES.get(self._query(name))
                if exe and exe not in NEVER_KILL:
                    pids = sorted(p.pid for p in self.windows._procs() if p.name.lower() == exe and p.mine)
            if not pids:
                raise ToolError("Šios programos priverstinai neuždarau – tai sistemos dalis.")
            label = _label(hits[0])

            def kill() -> str:
                for pid in pids:
                    try:
                        self._kill(pid)
                    except Exception:  # jau užsidarė
                        pass
                return f"Priverstinai uždariau {label}."

            return self.confirmations.ask(
                f"priverstinai uždaryti {label}? Neišsaugoti duomenys bus prarasti", kill)
        if len(hits) > 8:
            raise ToolError(f"Atitinka {len(hits)} langai, patikslinkite, kurį uždaryti.")
        for w in hits:
            self.windows.desktop.close(w.hwnd)
        what = _label(hits[0])
        return (f"Uždarau {what}." if len(hits) == 1 else f"Uždarau {len(hits)} langus ({what}).") + (
            " Jei programa klausia dėl neišsaugotų duomenų – atsakyk jai.")

    # ---------- greitos komandos be AI ----------

    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        """„atidaryk Word“ / „uždaryk Notepad“, kai programa aiškiai atpažįstama (tikrinama paskutinė)."""
        from ..router import CLOSE_VERBS, FILLER, LAUNCH_VERBS

        words = [w for w in normalize(text).split() if w not in FILLER]
        if len(words) < 2 or len(words) > 5:
            return None
        verb, rest = words[0], " ".join(words[1:])
        if verb in LAUNCH_VERBS:
            if self.find(rest, cutoff=QUICK_CUTOFF, refresh=False):
                return "open_program", {"name": rest}
        elif verb in CLOSE_VERBS:
            if self._targets(rest, by_title=False):
                return "close_program", {"name": rest, "force": False}
        return None

    # ---------- įrankiai Claude'ui ----------

    def tools(self) -> list[Tool]:
        return [
            tool(
                "open_program",
                "Atidaro BET KURIĄ kompiuteryje įdiegtą programą pagal pavadinimą (kaip Start meniu): Word, Excel, "
                "Notepad, skaičiuotuvas, Paint, nustatymai, failų naršyklė, Steam, VS Code, OBS ir t. t. "
                "Rašyk programos pavadinimą (galima lietuviškai). Neradus – grąžinami panašūs pavadinimai.",
                {"name": {"type": "string"}},
                lambda a: self.open(str(a.get("name", ""))),
            ),
            tool(
                "list_programs",
                "Įdiegtų programų sąrašas (Start meniu). query – pavadinimo dalis filtruoti, tuščia – visos.",
                {"query": {"type": "string"}},
                lambda a: self.list_programs(str(a.get("query", ""))),
            ),
            tool(
                "close_program",
                "Uždaro bet kurią atidarytą programą pagal pavadinimą ar lango pavadinimo dalį. force=false – gražiai, "
                "kaip paspaudus X (programa pati paklaus dėl neišsaugotų duomenų). force=true – priverstinai, kai "
                "programa užstrigo ar neužsidaro: Jarvis pats paklaus vartotojo „Ar tikrai?“. Jarvio ir terminalų "
                "neuždaro (terminalams – close_terminals).",
                {"name": {"type": "string"}, "force": {"type": "boolean"}},
                lambda a: self.close(str(a.get("name", "")), bool(a.get("force", False))),
            ),
        ]
