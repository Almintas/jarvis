"""Langų ir terminalų valdymas.

Saugikliai:
- Jarvio paties procesai (serveris, balsas) ir visi jų tėviniai procesai bei langai su „Jarvis“ pavadinime
  niekada neuždaromi ir nesumažinami.
- Langai uždaromi gražiai (WM_CLOSE, kaip paspaudus X), todėl programa pati paklaus dėl neišsaugotų duomenų.
- Terminalai: uždaromi tik tie, kurie nieko nevykdo. Terminalai, kuriuose kažkas veikia (pvz. serveris),
  uždaromi tik vartotojui aiškiai patvirtinus (include_busy=true).
- Programavimo aplinkų (VS Code, Cursor, JetBrains) ir Claude programos terminalai neliečiami.
"""

from __future__ import annotations

import os
import sys
import unicodedata
import re
from dataclasses import dataclass
from typing import Callable

from .base import Tool, ToolError, tool
from .desktop import Desktop, Window

SHELLS = {"cmd.exe", "powershell.exe", "pwsh.exe", "wsl.exe", "bash.exe", "nu.exe"}
CONSOLE_HOSTS = {"conhost.exe", "openconsole.exe"}
TERMINAL_APPS = {"windowsterminal.exe", "openconsole.exe"}
# Windows Terminal lange gali būti kelios kortelės, tarp jų ir Jarvio (lango pavadinimas rodo tik aktyvią),
# todėl terminalų langai uždaromi tik per close_terminals, kuris tikrina kiekvieną kortelę atskirai
TERMINAL_WINDOWS = SHELLS | CONSOLE_HOSTS | {"windowsterminal.exe"}
# Terminalai šiose programose priklauso joms – jų neliečiame
APP_OWNERS = {
    "code.exe", "cursor.exe", "windsurf.exe", "claude.exe", "idea64.exe", "webstorm64.exe", "pycharm64.exe",
    "rider64.exe", "clion64.exe", "devenv.exe", "studio64.exe", "android studio.exe",
}
MAX_CLOSE_WINDOWS = 5
_RUNS_ONE_COMMAND = re.compile(r"(^|\s)/c(\s|$)", re.I)


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    name: str
    cmdline: str = ""
    mine: bool = True  # ar procesas priklauso šiam vartotojui (sistemos ir kitų vartotojų procesų neliečiame)


# Tik šių procesų komandinė eilutė ir savininkas reikalingi; skaityti juos visiems procesams Windows lėta
_DETAILED = SHELLS | {"python.exe", "pythonw.exe", "py.exe"}


def _default_procs() -> list[Proc]:
    import psutil

    try:
        me = psutil.Process().username()
    except psutil.Error:
        me = None
    # Visų procesų tėvai vienu kartu: Windows p.ppid() kiekvienam procesui skenuoja visą sąrašą (~35 ms × 400)
    try:
        ppids = psutil._ppid_map()
    except Exception:
        ppids = {}
    result = []
    for p in psutil.process_iter(["pid", "name"]):
        info = p.info
        name = info.get("name") or ""
        cmd, mine = "", True
        if name.lower() in _DETAILED:
            try:
                cmd = " ".join(p.cmdline())
                mine = me is not None and p.username() == me
            except psutil.Error:
                cmd, mine = "", False
        ppid = ppids.get(info["pid"])
        if ppid is None:
            try:
                ppid = p.ppid()
            except psutil.Error:
                ppid = 0
        result.append(Proc(info["pid"], ppid or 0, name, cmd, mine))
    return result


def _terminate_exit_0(pid: int) -> None:
    """Baigia procesą su išėjimo kodu 0, kad Windows Terminal uždarytų ir kortelę."""
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
        if handle:
            try:
                kernel32.TerminateProcess(handle, 0)
            finally:
                kernel32.CloseHandle(handle)
            return
    import psutil

    psutil.Process(pid).kill()


def _default_kill_tree(pid: int) -> None:
    import psutil

    try:
        shell = psutil.Process(pid)
        children = shell.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    for child in children:
        try:
            child.kill()
        except psutil.Error:
            pass
    try:
        _terminate_exit_0(pid)
    except psutil.Error:
        pass


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def is_jarvis_title(title: str) -> bool:
    """Jarvio langai: HUD („Jarvis“) ir terminalai „JARVIS serveris - neuzdaryti“."""
    t = normalize(title)
    return t.startswith("jarvis") or "neuzdaryti" in t


class ProcessTree:
    def __init__(self, procs: list[Proc]):
        self.procs = procs
        self.by_pid = {p.pid: p for p in procs}
        self.children: dict[int, list[Proc]] = {}
        for p in procs:
            if p.ppid != p.pid:
                self.children.setdefault(p.ppid, []).append(p)

    def ancestors(self, pid: int) -> list[Proc]:
        out, seen = [], {pid}
        p = self.by_pid.get(pid)
        while p and p.ppid in self.by_pid and p.ppid not in seen:
            seen.add(p.ppid)
            p = self.by_pid[p.ppid]
            out.append(p)
        return out

    def descendants(self, pid: int) -> list[Proc]:
        out, stack, seen = [], [pid], {pid}
        while stack:
            for c in self.children.get(stack.pop(), []):
                if c.pid not in seen:
                    seen.add(c.pid)
                    out.append(c)
                    stack.append(c.pid)
        return out

    def jarvis_protected(self, self_pid: int) -> set[int]:
        """Jarvio procesai ir visi jų tėviniai (terminalas, kuriame jis veikia, ir t. t.)."""
        roots = {self_pid} | {p.pid for p in self.procs if "jarvis" in p.cmdline.lower()}
        protected = set()
        for pid in roots:
            if pid in self.by_pid or pid == self_pid:
                protected.add(pid)
                protected.update(a.pid for a in self.ancestors(pid))
        # Jarvio konsolės langas (conhost) priklauso jo terminalui
        protected.update(p.pid for p in self.procs if p.name.lower() in CONSOLE_HOSTS and p.ppid in protected)
        return protected


@dataclass(frozen=True)
class Terminal:
    pid: int
    name: str
    busy: list[str]  # kas jame veikia (procesų pavadinimai)


class WindowManager:
    def __init__(
        self,
        desktop: Desktop,
        procs: Callable[[], list[Proc]] = _default_procs,
        kill_tree: Callable[[int], None] = _default_kill_tree,
        self_pid: int | None = None,
    ):
        self.desktop = desktop
        self._procs = procs
        self._kill_tree = kill_tree
        self.self_pid = self_pid if self_pid is not None else os.getpid()

    # ---------- terminalai ----------

    def terminals(self) -> tuple[list[Terminal], int]:
        """(uždaryti tinkami terminalai, kiek Jarvio terminalų praleista)."""
        tree = ProcessTree(self._procs())
        protected = tree.jarvis_protected(self.self_pid)
        found, skipped_jarvis = [], 0
        for p in tree.procs:
            if p.name.lower() not in SHELLS or not p.mine:
                continue
            parent = tree.by_pid.get(p.ppid)
            pname = parent.name.lower() if parent else ""
            kids = tree.children.get(p.pid, [])
            own_console = any(c.name.lower() in CONSOLE_HOSTS for c in kids)
            # Tikras terminalas: Windows Terminal kortelė, langas iš Explorer arba naujas langas iš kito terminalo.
            # Procesai be gyvo tėvo (pvz. paslėpti AMD paleidėjai) ir „cmd /c programa“ – ne terminalai.
            top_level = (
                pname in TERMINAL_APPS
                or pname == "explorer.exe"
                or (own_console and pname in SHELLS)
            ) and not _RUNS_ONE_COMMAND.search(p.cmdline)
            if not top_level or any(a.name.lower() in APP_OWNERS for a in tree.ancestors(p.pid)):
                continue
            if p.pid in protected:
                skipped_jarvis += 1
                continue
            busy = sorted({d.name for d in tree.descendants(p.pid) if d.name.lower() not in CONSOLE_HOSTS})
            found.append(Terminal(p.pid, p.name, busy))
        return found, skipped_jarvis

    def close_terminals(self, include_busy: bool = False) -> str:
        terminals, _ = self.terminals()
        idle = [t for t in terminals if not t.busy]
        busy = [t for t in terminals if t.busy]
        targets = idle + (busy if include_busy else [])
        for t in targets:
            self._kill_tree(t.pid)
        parts = []
        if targets:
            parts.append(f"Uždariau {_count(len(targets))}.")
        else:
            parts.append("Nereikalingų terminalų neradau.")
        if busy and not include_busy:
            running = ", ".join(sorted({n for t in busy for n in t.busy}))
            parts.append(
                f"Dar {_count(len(busy), 'veikiantis', 'veikiantys', 'veikiančių')} (juose veikia {running}) palikau. "
                "Jei juos irgi uždaryti, paprašyk dar kartą su patvirtinimu."
            )
        return " ".join(parts)

    # ---------- langai ----------

    def _protected_windows(self, windows: list[Window]) -> set[int]:
        protected_pids = ProcessTree(self._procs()).jarvis_protected(self.self_pid)
        return {
            w.hwnd for w in windows
            if is_jarvis_title(w.title) or (w.pid in protected_pids and w.process.lower() != "explorer.exe")
        }

    def list_windows(self) -> str:
        windows = self.desktop.windows()
        if not windows:
            return "Atidarytų langų nėra."
        protected = self._protected_windows(windows)
        lines = [
            f"- {w.process}: {w.title}" + (" (Jarvis, neliesti)" if w.hwnd in protected else "")
            + (" (sumažintas)" if w.minimized else "")
            for w in windows
        ]
        return "Atidaryti langai (viršutinis pirmas):\n" + "\n".join(lines)

    def find(self, query: str) -> list[Window]:
        q = normalize(query)
        if len(q) < 2:
            raise ToolError("Nurodykite lango pavadinimą ar programą.")
        windows = self.desktop.windows()
        exe = q.replace(" ", "")
        return [
            w for w in windows
            if q in normalize(w.title) or exe == normalize(w.process).replace(" exe", "").replace(" ", "")
        ]

    def control(self, action: str, query: str) -> str:
        if action == "show_desktop":
            self.desktop.press("win", "d")
            return "Gerai."
        if action not in ("focus", "close", "minimize", "maximize"):
            raise ToolError(f"Nežinomas lango veiksmas: {action}")
        matches = self.find(query)
        if not matches:
            raise ToolError(f"Lango „{query}“ neradau.")
        protected = self._protected_windows(matches)
        if action == "focus":
            target = matches[0]
            if not self.desktop.focus(target.hwnd):
                raise ToolError("Nepavyko perjungti lango.")
            return "Gerai."
        allowed = [w for w in matches if w.hwnd not in protected]
        if not allowed:
            raise ToolError("Tai Jarvio langas, jo neliečiu.")
        if action == "close":
            terminals = [w for w in allowed if w.process.lower() in TERMINAL_WINDOWS]
            allowed = [w for w in allowed if w not in terminals]
            if terminals and not allowed:
                raise ToolError("Terminalų langus uždarau tik per close_terminals.")
        if action == "close":
            if len(allowed) > MAX_CLOSE_WINDOWS:
                raise ToolError(f"Atitinka {len(allowed)} langai, patikslinkite, kurį uždaryti.")
            for w in allowed:
                self.desktop.close(w.hwnd)
            return "Uždariau." if len(allowed) == 1 else f"Uždariau {len(allowed)} langus."
        method = self.desktop.minimize if action == "minimize" else self.desktop.maximize
        method(allowed[0].hwnd)
        return "Gerai."

    # ---------- įrankiai Claude'ui ----------

    def tools(self) -> list[Tool]:
        return [
            tool(
                "list_windows",
                "Grąžina atidarytų langų sąrašą (programa ir pavadinimas). Naudok prieš window_control, "
                "jei nežinai tikslaus lango pavadinimo.",
                {},
                lambda _a: self.list_windows(),
            ),
            tool(
                "window_control",
                "Valdo programų langus: focus (perjungti į langą), close (uždaryti gražiai, kaip paspaudus X – "
                "programa pati paklaus dėl neišsaugotų duomenų), minimize, maximize, show_desktop (sumažinti viską). "
                "window – lango pavadinimo dalis arba programa (pvz. „notepad“, „Discord“, „Raid“). "
                "Jarvio langų uždaryti negalima. Terminalams naudok close_terminals.",
                {
                    "action": {"type": "string", "enum": ["focus", "close", "minimize", "maximize", "show_desktop"]},
                    "window": {"type": "string", "description": "Lango pavadinimo dalis arba programa. show_desktop – tuščia."},
                },
                lambda a: self.control(str(a.get("action", "")), str(a.get("window", ""))),
            ),
            tool(
                "close_terminals",
                "Uždaro nereikalingus terminalų langus ir korteles (cmd, PowerShell, Windows Terminal). "
                "Jarvio terminalai niekada neuždaromi. include_busy=false: uždaro tik tuščius terminalus, kuriuose "
                "niekas nevykdoma, ir pasako, kiek veikiančių paliko. include_busy=true naudok TIK kai vartotojas "
                "aiškiai patvirtino, kad uždaryti ir tuos, kuriuose kažkas veikia.",
                {"include_busy": {"type": "boolean"}},
                lambda a: self.close_terminals(bool(a.get("include_busy", False))),
            ),
        ]


def _count(n: int, one: str = "terminalą", few: str = "terminalus", many: str = "terminalų") -> str:
    """Lietuviškas daugiskaitos derinimas: 1 terminalą, 3 terminalus, 10 terminalų."""
    if n % 10 == 1 and n % 100 != 11:
        word = one
    elif 2 <= n % 10 <= 9 and not 12 <= n % 100 <= 19:
        word = few
    else:
        word = many
    return f"{n} {word}"
