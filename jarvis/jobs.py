"""Ilgi darbai kompiuteryje: Jarvis praneša (balsu ir į telefoną), kai jie baigiasi.

- Balsu: „pranešk, kai baigsis siuntimas“ (Chrome, Edge, Firefox atsisiuntimai), „pranešk, kai užsidarys Blender“,
  „pranešk, kai baigsis Steam“ (kai procesas išsijungs).
- Iš skripto: `python -m jarvis.done <komanda>` paleidžia komandą ir praneša, kai ji baigiasi (su trukme ir
  ar pavyko), o bet kuri programa gali kviesti `POST /notify {"text": "..."}` su tuo pačiu slaptažodžiu.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .lt import duration_label, plain, tokens
from .tools.base import Tool, ToolError, tool

log = logging.getLogger("jarvis")

PARTIAL = (".crdownload", ".part", ".partial", ".download", ".opdownload", ".tmp")
NOTIFY_VERBS = {"pranesk", "praneskite", "pasakyk", "informuok", "signalizuok", "duok"}
WHEN_WORDS = {"kai", "kada", "kaip", "jei", "jeigu"}
DOWNLOAD_WORDS = ("siunt", "atsisiunt", "parsisiunt", "download", "parsisiunc", "atsisiunc")
MAX_JOBS = 10
MAX_HOURS = 12


@dataclass
class Job:
    kind: str  # "process" arba "downloads"
    target: str  # proceso pavadinimas arba aplankas
    label: str
    started: float
    seen: bool = False  # ar jau matėme veikiantį (procesą ar nebaigtą failą)
    files: set[str] = field(default_factory=set)


def _process_names() -> set[str]:
    import psutil

    names = set()
    for p in psutil.process_iter(["name"]):
        name = (p.info.get("name") or "").lower()
        if name:
            names.add(name)
    return names


class JobWatcher:
    def __init__(self, announcer, downloads: Path | None = None, launcher=None,
                 processes: Callable[[], set[str]] | None = None, clock: Callable[[], float] = time.monotonic):
        self.announcer = announcer
        self.downloads = downloads or Path.home() / "Downloads"
        self.launcher = launcher  # programų sąrašas: „Raid“ -> Raid.exe
        self.processes = processes or _process_names
        self.clock = clock
        self.jobs: list[Job] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- ką stebėti ----
    def _partial_files(self) -> set[str]:
        try:
            return {e.name for e in os.scandir(self.downloads) if e.is_file() and e.name.lower().endswith(PARTIAL)}
        except OSError:
            return set()

    def _resolve_process(self, name: str) -> tuple[list[str], str]:
        """„Raid“ -> ([raid.exe, ...], „Raid: Shadow Legends“); kitaip ieško tarp veikiančių procesų."""
        want = plain(name)
        if self.launcher is not None:
            for app in self.launcher.apps.values():
                aliases = {plain(a) for a in (app.app_id, *app.aliases)}
                if want in aliases or plain(app.name) == want and getattr(app, "processes", None):
                    return [p.lower() for p in app.processes], app.name
        running = self.processes()
        stem = want if len(want) <= 4 else want[: max(4, len(want) - 2)]  # „Blenderis“ -> blender
        hits = sorted(n for n in running if stem and stem in plain(n.rsplit(".", 1)[0]))
        if not hits:
            raise ToolError(f"Nematau veikiančios programos „{name}“.")
        return hits, name

    def watch(self, what: str, name: str = "") -> str:
        with self._lock:
            if len(self.jobs) >= MAX_JOBS:
                raise ToolError("Jau stebiu per daug darbų.")
        if what == "downloads":
            files = self._partial_files()
            if not files:
                return "Šiuo metu niekas nesisiunčia."
            job = Job("downloads", str(self.downloads), "Siuntimas", self.clock(), True, files)
            reply = f"Gerai, pranešiu, kai baigsis siuntimas ({len(files)} fail{'as' if len(files) == 1 else 'ai'})."
        elif what == "process":
            if not name.strip():
                raise ToolError("Nepasakei, kurios programos laukti.")
            names, label = self._resolve_process(name)
            running = self.processes()
            if not any(n in running for n in names):
                return f"{label} ir taip neveikia."
            job = Job("process", "|".join(names), label, self.clock(), True)
            reply = f"Gerai, pranešiu, kai {label} baigs darbą."
        else:
            raise ToolError("what turi būti downloads arba process.")
        with self._lock:
            self.jobs.append(job)
        return reply

    def describe(self) -> str:
        with self._lock:
            if not self.jobs:
                return "Nieko nestebiu."
            return "Laukiu: " + ", ".join(j.label for j in self.jobs) + "."

    def cancel(self) -> str:
        with self._lock:
            n, self.jobs = len(self.jobs), []
        return "Nebestebiu." if n else "Nieko ir nestebėjau."

    # ---- fone ----
    def tick(self) -> None:
        with self._lock:
            jobs = list(self.jobs)
        if not jobs:
            return
        running = self.processes() if any(j.kind == "process" for j in jobs) else set()
        partial = self._partial_files() if any(j.kind == "downloads" for j in jobs) else set()
        done: list[tuple[Job, str]] = []
        for j in jobs:
            took = duration_label(self.clock() - j.started)
            if self.clock() - j.started > MAX_HOURS * 3600:
                done.append((j, ""))
            elif j.kind == "process" and not any(n in running for n in j.target.split("|")):
                done.append((j, f"{j.label} baigė darbą (užtruko {took})."))
            elif j.kind == "downloads" and not partial:
                finished = sorted(f.rsplit(".", 1)[0] for f in j.files)
                what = f": {finished[0]}" if len(finished) == 1 else ""
                done.append((j, f"Siuntimas baigtas{what} (užtruko {took})."))
            elif j.kind == "downloads":
                j.files |= partial
        if not done:
            return
        with self._lock:
            self.jobs = [j for j in self.jobs if all(j is not d for d, _ in done)]
        for _, text in done:
            if text:
                self.announcer.add(text, kind="job")

    def start(self, interval: float = 5.0) -> None:
        if self._thread is not None:
            return

        def run() -> None:
            while not self._stop.wait(interval):
                try:
                    self.tick()
                except Exception:
                    log.exception("Darbų stebėjimo klaida")

        self._thread = threading.Thread(target=run, name="jarvis-jobs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ---- įrankiai ir greitos komandos ----
    def tools(self) -> list[Tool]:
        return [
            tool("notify_when_done",
                 "Praneša vartotojui (balsu ir į telefoną), kai baigsis ilgas darbas kompiuteryje: what = downloads "
                 "(naršyklės atsisiuntimai) arba process (kai programa name išsijungs, pvz. Blender, Steam).",
                 {"what": {"type": "string", "enum": ["downloads", "process"]}, "name": {"type": "string"}},
                 lambda a: self.watch(str(a.get("what", "")), str(a.get("name", "")))),
            tool("watched_jobs", "Kokius darbus Jarvis dabar stebi; cancel=true – nebestebėti.",
                 {"cancel": {"type": "boolean"}},
                 lambda a: self.cancel() if a.get("cancel") else self.describe()),
        ]

    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        toks = [t for t in tokens(text) if t[1] not in ("jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "man")]
        words = [p for _, p in toks]
        if len(words) < 3 or words[0] not in NOTIFY_VERBS:
            return None
        at = next((i for i, w in enumerate(words[:3]) if w in WHEN_WORDS), None)
        if at is None:
            return None
        rest = toks[at + 1:]
        rest_words = [p for _, p in rest]
        if any(w.startswith(DOWNLOAD_WORDS) for w in rest_words):
            return "notify_when_done", {"what": "downloads", "name": ""}
        verbs = ("baig", "uzsidar", "issijung", "pasibaig", "sustos", "nustos", "atsilaisvins", "uzbaig")
        if not any(w.startswith(verbs) for w in rest_words):
            return None
        name = [o for o, p in rest if not p.startswith(verbs) and p not in ("programa", "darbas", "procesas", "darba",
                                                                            "veikti", "dirbti", "savo", "jo", "jos")]
        if not name:
            return None
        return "notify_when_done", {"what": "process", "name": " ".join(name)}
