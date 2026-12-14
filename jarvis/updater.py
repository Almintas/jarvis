"""Savaiminis Jarvio atnaujinimas laptope (kaip telefono programėlė).

Ką daro `Updater.update()`:
1. `git fetch` ir palygina vietinę šaką su `origin/main`.
2. Atnaujina tik saugiai: esame `main` šakoje, nėra vietinių pakeitimų sekamuose failuose ir vietinė versija
   yra naujosios protėvis (fast-forward). Kitaip nieko neliečia ir pasako kodėl.
3. `git merge --ff-only`, o jei pasikeitė `requirements*.txt` – `pip install -r ...`.
4. Paleidžia testus (`python -m pytest`). Jei nepavyksta – grąžina ankstesnę versiją (`git reset --hard <sena>`)
   ir tos versijos daugiau nebebando (`data/update_state.json`, laukas `bad`).

Perkrovimą ir patikrinimą, ar naujas serveris atsako, daro prižiūrėtojas (`python -m jarvis.run`).
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .config import ROOT

log = logging.getLogger("jarvis.update")

STATE_FILE = "update_state.json"
REQUEST_FILE = "update_request"
# Failai, kurių pasikeitimas reiškia, kad ir prižiūrėtojas turi persikrauti pats
SELF_FILES = ("jarvis/run.py", "jarvis/updater.py", "jarvis/config.py", "jarvis.bat")

Runner = Callable[[list[str], float], "tuple[int, str]"]


def run_cmd(cmd: list[str], timeout: float = 300, cwd: Path = ROOT) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return 127, f"Nerasta programa: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, f"Per ilgai užtruko ({int(timeout)} s): {' '.join(cmd[:3])}"
    return p.returncode, (p.stdout + p.stderr).strip()


@dataclass
class Pending:
    old: str
    new: str
    commits: int
    files: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)

    @property
    def requirements_changed(self) -> bool:
        return any(f.startswith("requirements") and f.endswith(".txt") for f in self.files)

    @property
    def self_changed(self) -> bool:
        return any(f in SELF_FILES for f in self.files)


@dataclass
class Result:
    ok: bool
    text: str
    pending: Pending | None = None


class Updater:
    def __init__(self, data_dir: Path, root: Path = ROOT, branch: str = "main", remote: str = "origin",
                 python: str = sys.executable, voice: bool = True, run_tests: bool = True,
                 runner: Runner | None = None, clock: Callable[[], float] = time.time):
        self.data_dir = Path(data_dir)
        self.root = root
        self.branch = branch
        self.remote = remote
        self.python = python
        self.voice = voice
        self.run_tests = run_tests
        self.run = runner or (lambda cmd, timeout=300: run_cmd(cmd, timeout, root))
        self.clock = clock

    # ---- būsena (data/update_state.json) ----
    @property
    def state_path(self) -> Path:
        return self.data_dir / STATE_FILE

    def state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save_state(self, **changes) -> dict:
        state = {**self.state(), **changes}
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError as exc:
            log.warning("Nepavyko įrašyti %s: %s", self.state_path, exc)
        return state

    def _git(self, *args: str, timeout: float = 120) -> tuple[int, str]:
        return self.run(["git", *args], timeout)

    def head(self) -> str:
        code, out = self._git("rev-parse", "HEAD")
        return out.strip() if code == 0 else ""

    # ---- tikrinimas ----
    def check(self) -> Pending | str:
        """Pending, jei yra ką atnaujinti; kitaip tekstas, kodėl ne (arba „naujausia“)."""
        code, branch = self._git("rev-parse", "--abbrev-ref", "HEAD")
        if code != 0:
            return f"Jarvio aplankas nėra git saugykla ({branch[:120]})."
        if branch.strip() != self.branch:
            return f"Esate šakoje „{branch.strip()}“, atnaujinu tik „{self.branch}“."
        code, out = self._git("fetch", "--quiet", self.remote, self.branch, timeout=180)
        if code != 0:
            return f"Nepavyko pasiekti GitHub: {out[:200]}"
        old = self.head()
        code, new = self._git("rev-parse", f"{self.remote}/{self.branch}")
        new = new.strip()
        if code != 0 or not old or not new:
            return "Nepavyko nustatyti versijų."
        if old == new:
            return "naujausia"
        if new == self.state().get("bad"):
            return f"Nauja versija {new[:7]} jau buvo bandyta ir neveikė, laukiu kitos."
        code, _ = self._git("merge-base", "--is-ancestor", old, new)
        if code != 0:
            return "Laptope yra savų commit'ų, kurių nėra GitHub, todėl automatiškai neatnaujinu."
        code, dirty = self._git("status", "--porcelain", "--untracked-files=no")
        if code != 0 or dirty.strip():
            return "Laptope pakeisti Jarvio failai (git status), todėl automatiškai neatnaujinu."
        _, files = self._git("diff", "--name-only", old, new)
        _, subjects = self._git("log", "--format=%s", f"{old}..{new}")
        subjects_list = [s for s in subjects.splitlines() if s.strip()]
        return Pending(old, new, len(subjects_list), [f.strip() for f in files.splitlines() if f.strip()],
                       subjects_list)

    # ---- pritaikymas ----
    def apply(self, p: Pending) -> Result:
        code, out = self._git("merge", "--ff-only", p.new)
        if code != 0:
            return Result(False, f"Nepavyko pritaikyti atnaujinimo: {out[:200]}", p)
        if p.requirements_changed:
            code, out = self.pip_install()
            if code != 0:
                return self.rollback(p, f"Nepavyko įdiegti paketų: {_tail(out)}")
        if self.run_tests:
            code, out = self.tests()
            if code not in (0, 5):  # 5 – testų nerasta
                return self.rollback(p, f"Nauja versija nepraėjo testų: {_tail(out)}")
        self.save_state(updated_at=self.clock(), version=p.new, previous=p.old)
        return Result(True, describe(p), p)

    def pip_install(self) -> tuple[int, str]:
        req = "requirements-voice.txt" if self.voice and (self.root / "requirements-voice.txt").exists() \
            else "requirements.txt"
        return self.run([self.python, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", req], 1200)

    def tests(self) -> tuple[int, str]:
        code, _ = self.run([self.python, "-c", "import pytest"], 60)
        if code != 0:
            log.info("pytest neįdiegtas (pip install -r requirements-dev.txt), testai praleidžiami")
            return 0, ""
        return self.run([self.python, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"], 900)

    def rollback(self, p: Pending, reason: str) -> Result:
        """Grąžina ankstesnę versiją ir pažymi naująją kaip blogą (nebebandoma, kol neatsiras dar naujesnė)."""
        log.warning("Atšaukiu atnaujinimą %s: %s", p.new[:7], reason)
        self._git("reset", "--hard", p.old)
        if p.requirements_changed:
            self.pip_install()
        self.save_state(bad=p.new, failed_at=self.clock(), error=reason[:500])
        return Result(False, reason + " Grąžinau ankstesnę versiją.", p)

    def update(self) -> Result | None:
        """Patikrina ir pritaiko. None – nėra ką atnaujinti; Result(ok=False) su priežastimi – nepavyko."""
        found = self.check()
        if isinstance(found, str):
            if found == "naujausia":
                return None
            return Result(False, found)
        return self.apply(found)

    # ---- versijos aprašymas ----
    def version(self) -> str:
        code, out = self._git("log", "-1", "--format=%h|%cd|%s", "--date=format:%Y-%m-%d %H:%M")
        if code != 0 or out.count("|") < 2:
            return "Versijos nustatyti nepavyko."
        sha, when, subject = out.strip().split("|", 2)
        return f"Jarvio versija {sha} iš {when}: {subject}."


def describe(p: Pending) -> str:
    from .lt import plural

    n = max(p.commits, 1)
    word = plural(n, "naujas pakeitimas", "nauji pakeitimai", "naujų pakeitimų")
    return f"Atsinaujinau: {n} {word}."


def _tail(out: str, n: int = 300) -> str:
    out = out.strip()
    return out[-n:] if out else "be paaiškinimo"


class UpdateCommands:
    """Balsu: „Jarvis, atsinaujink“, „ar yra Jarvio atnaujinimų“, „kokia tavo versija“.

    Serveris pats nieko neatnaujina: jis padeda prašymo žymę (data/update_request), o prižiūrėtojas
    (`python -m jarvis.run`) ją pamato per kelias sekundes ir praneša rezultatą."""

    def __init__(self, updater: Updater, pid_alive: Callable[[int], bool] | None = None):
        self.updater = updater
        self.pid_alive = pid_alive or _pid_alive

    def supervised(self) -> bool:
        pid = int(self.updater.state().get("supervisor_pid") or 0)
        return pid > 0 and self.pid_alive(pid)

    def request(self) -> str:
        if not self.supervised():
            return ("Pats atsinaujinti galiu tik paleistas per jarvis.bat. Dabar atnaujinkite ranka: "
                    "git pull ir perkraukite serverį.")
        try:
            self.updater.data_dir.mkdir(parents=True, exist_ok=True)
            (self.updater.data_dir / REQUEST_FILE).write_text(str(self.updater.clock()), encoding="utf-8")
        except OSError as exc:
            return f"Nepavyko paprašyti atnaujinimo: {exc}"
        return "Tikrinu, ar yra nauja versija. Jei rasiu, atsinaujinsiu, kai baigsime kalbėti."

    def status(self) -> str:
        text = self.updater.version()
        state = self.updater.state()
        if state.get("updated_at"):
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(state["updated_at"])))
            text += f" Paskutinį kartą atsinaujinau {when}."
        if not self.supervised():
            text += " Savaiminis atnaujinimas veikia tik paleidus per jarvis.bat."
        return text

    def tool(self):
        from .tools.base import tool

        def run(args: dict) -> str:
            return self.request() if args.get("action") == "update" else self.status()

        return tool(
            "jarvis_update",
            "Paties Jarvio (šios programos) versija ir atnaujinimas iš GitHub: action=update – patikrinti ir "
            "atsinaujinti dabar, status – kokia versija ir kada atsinaujino. Ne Windows atnaujinimai.",
            {"action": {"type": "string", "enum": ["update", "status"]}},
            run,
        )

    def match(self, text: str) -> tuple[str, dict] | None:
        from .lt import plain

        words = [plain(w) for w in text.split()]
        words = [w for w in words if w and w not in ("prasau", "gal", "gali", "galetum", "dabar")]
        if not words or len(words) > 7:
            return None
        if words[0] in ("jarvis", "jarvi") and len(words) > 1:
            words = words[1:]
        about_me = any(w.startswith("jarv") for w in words) or any(w in ("save", "tavo", "tu", "savo") for w in words)
        if words[0] in ("atsinaujink", "atsinaujinkite", "atsinaujinti") or (
                words[0] in ("atnaujink", "atnaujinti") and about_me):
            return "jarvis_update", {"action": "update"}
        if any(w.startswith("versij") for w in words) and about_me:
            return "jarvis_update", {"action": "status"}
        if any(w.startswith(("atnaujinim", "atsinaujin")) for w in words) and any(w.startswith("jarv") for w in words):
            return "jarvis_update", {"action": "update"}
        return None


def _pid_alive(pid: int) -> bool:
    try:
        import psutil

        return psutil.pid_exists(pid)
    except Exception:
        return False
