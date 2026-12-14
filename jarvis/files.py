"""Failų paieška balsu: „rask failą ataskaita“, „kur yra mano CV“, „atidaryk failą sutartis“,
„rask pdf apie draudimą“, „rask nuotrauką iš Palangos“.

Ieškoma tik vartotojo aplankuose (Darbalaukis, Dokumentai, Atsisiuntimai, Paveikslėliai, Muzika, Vaizdo įrašai,
OneDrive) arba JARVIS_FILE_DIRS nurodytuose. Paieška vyksta kompiuteryje, niekur nesiunčiama.
Rastas failas parodomas Windows Explorer lange; atidaromi tik dokumentai, paveikslėliai, muzika ir vaizdo įrašai,
programos (.exe, .bat ir pan.) niekada nepaleidžiamos.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

from .lt import MONTHS_GEN, clock, plain, tokens
from .tools.base import Tool, ToolError, tool

SKIP_DIRS = {"node_modules", ".git", "__pycache__", "appdata", "$recycle.bin", "venv", ".venv", "site-packages",
             ".cache", ".gradle", ".idea", "build", "dist", "target", "windows", "program files"}
SAFE_OPEN = {".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".xls", ".xlsx", ".ods", ".csv", ".ppt",
             ".pptx", ".odp", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".mp3", ".wav", ".flac",
             ".m4a", ".ogg", ".mp4", ".mkv", ".avi", ".mov", ".webm", ".epub", ".zip"}
KIND_EXT = {
    "pdf": {".pdf"},
    "word": {".doc", ".docx", ".odt", ".rtf"},
    "excel": {".xls", ".xlsx", ".ods", ".csv"},
    "skaiciuokl": {".xls", ".xlsx", ".ods", ".csv"},
    "lentel": {".xls", ".xlsx", ".ods", ".csv"},
    "prezentacij": {".ppt", ".pptx", ".odp"},
    "skaidr": {".ppt", ".pptx", ".odp"},
    "nuotrauk": {".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif", ".bmp"},
    "paveiksl": {".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif", ".bmp"},
    "foto": {".jpg", ".jpeg", ".png", ".heic", ".webp"},
    "dain": {".mp3", ".wav", ".flac", ".m4a", ".ogg"},
    "muzik": {".mp3", ".wav", ".flac", ".m4a", ".ogg"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "vaizdo": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "film": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "archyv": {".zip", ".rar", ".7z"},
    "dokument": {".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".xls", ".xlsx", ".ppt", ".pptx"},
}
FOLDER_WORDS = ("aplank", "kataloga", "katalogo", "folderi", "folderio")
FILE_WORDS = ("fail", "dokument", "pdf", "nuotrauk", "aplank", "prezentacij", "skaiciuokl", "lentel")
FIND_VERBS = {"rask", "surask", "ieskok", "paieskok", "kur", "parodyk", "atidaryk", "atverk", "rasti", "surasti"}
OPEN_VERBS = {"atidaryk", "atverk", "paleisk", "ijunk"}
STOP = {"rask", "surask", "ieskok", "paieskok", "kur", "yra", "parodyk", "atidaryk", "atverk", "mano", "man", "fails",
        "faila", "failas", "failo", "failus", "failu", "failai", "aplanka", "aplankas", "aplanko", "kompiuteryje",
        "kompiuterio", "apie", "su", "is", "i", "ir", "pavadinimu", "vadinasi", "kuris", "kuri", "kad", "tas", "ta",
        "rasti", "surasti", "gali", "gal", "prasau", "jarvis", "jarvi", "padek", "nu", "tai", "padejau", "issaugojau",
        "dingo", "ten", "toki", "tokia", "toks", "dokumenta", "dokumentas", "dokumento", "nuotrauka", "nuotrauku",
        "nuotrauka", "paveiksleli", "pdf", "word", "excel", "paleisk", "ijunk", "pateikti", "katalogo", "kataloga"}
MAX_RESULTS = 3
SEARCH_SECONDS = 6.0
MAX_ENTRIES = 300_000


@dataclass
class Found:
    path: Path
    mtime: float
    is_dir: bool
    score: float


def default_roots(dirs: Iterable[str] = ()) -> list[Path]:
    """JARVIS_FILE_DIRS aplankai arba įprasti vartotojo aplankai."""
    dirs = [d for d in dirs if d.strip()]
    if dirs:
        return [Path(os.path.expandvars(d.strip())).expanduser() for d in dirs]
    home = Path.home()
    names = ["Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "OneDrive"]
    return [home / n for n in names if (home / n).exists()]


def _stem(word: str) -> str:
    """„ataskaitą“ -> „ataskait“: be galūnės, kad tiktų bet kuris linksnis."""
    return word if len(word) <= 4 else word[: max(4, len(word) - 2)]


def _name_words(name: str) -> str:
    return " " + " ".join(plain(w) for w in name.replace("_", " ").replace("-", " ").replace(".", " ").split()) + " "


class FileFinder:
    def __init__(
        self,
        roots: Iterable[Path] | None = None,
        opener: Callable[[Path], None] | None = None,
        revealer: Callable[[Path], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
    ):
        self.roots = [Path(r) for r in (roots if roots is not None else default_roots())]
        self.opener = opener or _open_default
        self.revealer = revealer or _reveal_default
        self.clock = clock
        self.now = now or (lambda: datetime.now().astimezone())
        self.last: list[Found] = []

    # ---- paieška ----
    def search(self, query: str, kind: str = "", folders: bool = False) -> list[Found]:
        words = [p for _, p in tokens(query) if p not in STOP and len(p) >= 2]
        exts: set[str] = set()
        for w in [p for _, p in tokens(f"{query} {kind}")]:
            for key, e in KIND_EXT.items():
                if w.startswith(key):
                    exts |= e
        plain_words = [w for w in words if not any(w.startswith(k) for k in KIND_EXT)]
        if not plain_words and not exts:
            raise ToolError("Nepasakei, kokio failo ieškoti.")
        found = self._walk(plain_words, exts, folders)
        if not found and exts and plain_words != words:
            found = self._walk(words, set(), folders)  # „video projektas“ gali būti ir pavadinimo dalis
        return found

    def _walk(self, words: list[str], exts: set[str], folders: bool) -> list[Found]:
        stems = [_stem(w) for w in words]
        deadline = self.clock() + SEARCH_SECONDS
        found: list[Found] = []
        seen = 0
        for root in self.roots:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith((".", "$", "~")) and d.lower() not in SKIP_DIRS]
                parent = _name_words(os.path.basename(dirpath))
                entries = [(d, True) for d in dirnames] if folders else []
                entries += [] if folders else [(f, False) for f in filenames]
                for name, is_dir in entries:
                    seen += 1
                    if name.startswith(("~$", ".")):
                        continue
                    ext = os.path.splitext(name)[1].lower()
                    if exts and not is_dir and ext not in exts:
                        continue
                    hay = _name_words(name)
                    hits = sum(1 for s in stems if f" {s}" in hay)
                    if stems and hits < len(stems):
                        # „nuotrauka iš Palangos“: žodis gali būti aplanko, kuriame failas, pavadinime
                        if not all(f" {s}" in hay or f" {s}" in parent for s in stems):
                            continue
                    full = Path(dirpath) / name
                    try:
                        mtime = full.stat().st_mtime
                    except OSError:
                        continue
                    exact = sum(1 for w in words if f" {w} " in hay)
                    found.append(Found(full, mtime, is_dir, exact + hits))
                if seen > MAX_ENTRIES or self.clock() > deadline:
                    break
            if seen > MAX_ENTRIES or self.clock() > deadline:
                break
        found.sort(key=lambda f: (f.score, f.mtime), reverse=True)
        return found

    def _where(self, f: Found) -> str:
        for root in self.roots:
            try:
                rel = f.path.parent.relative_to(root)
            except ValueError:
                continue
            base = {"desktop": "darbalaukyje", "documents": "dokumentuose", "downloads": "atsisiuntimuose",
                    "pictures": "paveikslėliuose", "music": "muzikoje", "videos": "vaizdo įrašuose",
                    "onedrive": "OneDrive"}.get(root.name.lower(), root.name)
            return base if str(rel) == "." else f"{base}, aplanke {rel.name}"
        return f"aplanke {f.path.parent.name}"

    def _age(self, f: Found) -> str:
        when = datetime.fromtimestamp(f.mtime, tz=self.now().tzinfo)
        days = (self.now().date() - when.date()).days
        if days == 0:
            return f"šiandien {clock(when)}"
        if days == 1:
            return "vakar"
        if days < 7:
            return f"prieš {days} d."
        return f"{when.year if when.year != self.now().year else ''} {MONTHS_GEN[when.month - 1]} {when.day} d.".strip()

    def find(self, query: str, action: str = "show", kind: str = "") -> str:
        folders = any(plain(w).startswith(FOLDER_WORDS) for w in f"{query} {kind}".split())
        results = self.search(query, kind, folders)
        self.last = results[:MAX_RESULTS]
        if not results:
            return f"Neradau {'aplanko' if folders else 'failo'} „{query.strip()}“."
        best = results[0]
        what = f"„{best.path.name}“ {self._where(best)}, keistas {self._age(best)}"
        if action == "open":
            if best.is_dir or best.path.suffix.lower() in SAFE_OPEN:
                self.opener(best.path)
                done = f"Atidarau {what}."
            else:
                self.revealer(best.path)
                done = f"Radau {what}. Programų nepaleidžiu, parodžiau jį aplanke."
        elif action == "show":
            self.revealer(best.path)
            done = f"Radau {what}. Parodžiau jį aplanke."
        else:
            done = f"Radau {what}."
        if len(results) > 1:
            others = "; ".join(f"„{f.path.name}“" for f in results[1:MAX_RESULTS])
            more = len(results) - 1
            done += f" Dar {more} panaš{'us' if more == 1 else 'ūs'}: {others}."
        return done

    def tool(self) -> Tool:
        return tool(
            "find_file",
            "Ieško failo ar aplanko vartotojo aplankuose (darbalaukis, dokumentai, atsisiuntimai, paveikslėliai, OneDrive) "
            "pagal pavadinimo žodžius. action: show (parodyti Explorer lange), open (atidaryti; programos nepaleidžiamos), "
            "none (tik pasakyti). kind: \"\" arba pdf, word, excel, nuotrauka, muzika, video, aplankas.",
            {"query": {"type": "string", "description": "Žodžiai iš failo pavadinimo"},
             "action": {"type": "string", "enum": ["show", "open", "none"]},
             "kind": {"type": "string"}},
            lambda a: self.find(str(a.get("query", "")), str(a.get("action", "show")), str(a.get("kind", ""))),
        )

    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        toks = [t for t in tokens(text) if t[1] not in ("jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu")]
        words = [p for _, p in toks]
        if len(words) < 2 or len(words) > 10 or words[0] not in FIND_VERBS:
            return None
        file_at = next((i for i, w in enumerate(words[:4]) if w.startswith(FILE_WORDS)), None)
        if file_at is None:
            return None
        if words[0] == "kur" and "yra" not in words[:3]:
            return None
        query = " ".join(o for o, p in toks if p not in STOP or any(p.startswith(k) for k in KIND_EXT))
        if not [p for _, p in tokens(query) if p not in STOP]:
            if not any(w.startswith(tuple(KIND_EXT)) for w in words):
                return None
        action = "open" if words[0] in OPEN_VERBS else "show"
        kind = "aplankas" if any(w.startswith(FOLDER_WORDS) for w in words) else ""
        return "find_file", {"query": query, "action": action, "kind": kind}


def _open_default(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        raise ToolError("Failus atidaryti moku tik Windows kompiuteryje.")


def _reveal_default(path: Path) -> None:
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        raise ToolError("Failus parodyti moku tik Windows kompiuteryje.")
