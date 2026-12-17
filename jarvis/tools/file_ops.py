"""Failų tvarkymas balsu: „sukurk aplanką Projektai darbalaukyje“, „perkelk ataskaita.pdf į Dokumentus“,
„pervadink failą“, „kas yra Atsisiuntimuose?“, „ištrink seną failą“.

Saugikliai:
- dirbama tik vartotojo aplanke (C:\\Users\\<vardas>), ne AppData, ne Windows ar Program Files;
- ištrinama tik į Šiukšlinę (galima atkurti) ir tik vartotojui patvirtinus „taip“;
- esami failai niekada neperrašomi;
- programos (.exe, .bat, .ps1 ...) nekuriamos ir nepaleidžiamos.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

from .base import Tool, ToolError, tool
from .confirm import Confirmations
from .windows import normalize

# Vartotojo žodžiai -> aplankas namų kataloge
FOLDERS = {
    "darbalaukis": "Desktop", "darbalaukyje": "Desktop", "darbalauki": "Desktop", "desktop": "Desktop",
    "dokumentai": "Documents", "dokumentuose": "Documents", "dokumentus": "Documents", "documents": "Documents",
    "atsisiuntimai": "Downloads", "atsisiuntimuose": "Downloads", "atsisiuntimus": "Downloads",
    "parsisiuntimai": "Downloads", "downloads": "Downloads",
    "paveiksleliai": "Pictures", "paveikslelius": "Pictures", "paveiksleliuose": "Pictures",
    "nuotraukos": "Pictures", "pictures": "Pictures",
    "muzika": "Music", "muzikoje": "Music", "music": "Music",
    "vaizdo irasai": "Videos", "vaizdo irasuose": "Videos", "videos": "Videos", "video": "Videos",
    "onedrive": "OneDrive",
}
BLOCKED_PARTS = {"appdata", "ntuser.dat", ".ssh", ".gnupg", ".aws", ".git"}
EXECUTABLE = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".msi", ".com", ".scr", ".lnk",
              ".reg", ".hta", ".dll", ".psm1", ".cpl"}
TEXT_EXT = {".txt", ".md", ".csv"}
MAX_LIST = 40
MAX_TEXT = 20_000


def _known_folder(name: str, home: Path) -> Path:
    path = home / name
    # Dažnai darbalaukis ir dokumentai būna OneDrive aplanke
    onedrive = home / "OneDrive" / name
    if not path.exists() and onedrive.exists():
        return onedrive
    return path


def _recycle_default(path: Path) -> None:
    """Perkelia į Šiukšlinę (SHFileOperation su FOF_ALLOWUNDO)."""
    if sys.platform != "win32":
        raise ToolError("Ištrinti į Šiukšlinę galima tik Windows kompiuteryje.")
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW(None, FO_DELETE, str(path) + "\0", None,
                         FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI, False, None, None)
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if code != 0 or op.fAnyOperationsAborted:
        raise ToolError(f"Nepavyko perkelti į Šiukšlinę (klaida {code}).")


def _reveal_default(path: Path) -> None:
    if sys.platform == "win32":
        if path.is_dir():
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["explorer.exe", f"/select,{path}"], shell=False)


class FileOps:
    def __init__(
        self,
        confirmations: Confirmations,
        home: Path | None = None,
        recycle: Callable[[Path], None] = _recycle_default,
        reveal: Callable[[Path], None] = _reveal_default,
    ):
        self.confirmations = confirmations
        self.home = (home or Path.home()).resolve()
        self._recycle = recycle
        self._reveal = reveal

    # ---------- keliai ----------

    def resolve(self, raw: str) -> Path:
        """„Darbalaukis/Projektai“, „Dokumentai\\ataskaita.pdf“, „C:\\Users\\..\\x.txt“ -> saugus kelias."""
        raw = raw.strip().strip('"').replace("\\", "/")
        if not raw:
            raise ToolError("Nurodykite failą ar aplanką.")
        path = Path(raw)
        if not path.is_absolute():
            parts = raw.split("/")
            first = normalize(parts[0])
            if first in FOLDERS:
                path = _known_folder(FOLDERS[first], self.home).joinpath(*parts[1:])
            elif first in ("namai", "home", "vartotojo aplankas"):
                path = self.home.joinpath(*parts[1:])
            else:
                path = _known_folder("Desktop", self.home).joinpath(*parts)  # numatytai – darbalaukis
        path = Path(os.path.abspath(path))
        try:
            rel = path.relative_to(self.home)
        except ValueError:
            raise ToolError("Dirbu tik su failais vartotojo aplanke (Darbalaukis, Dokumentai, Atsisiuntimai ...).")
        if not rel.parts:
            raise ToolError("Patikslinkite aplanką.")
        if any(p.lower() in BLOCKED_PARTS for p in rel.parts):
            raise ToolError("Šio aplanko neliečiu – tai programų ar sistemos duomenys.")
        return path

    def _short(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.home))
        except ValueError:
            return str(path)

    def _existing(self, raw: str) -> Path:
        path = self.resolve(raw)
        if not path.exists():
            raise ToolError(f"„{self._short(path)}“ neradau. Pasitikrink su list arba paieška find_file.")
        return path

    def _target(self, src: Path, raw_dest: str) -> Path:
        dest = self.resolve(raw_dest)
        if dest.is_dir():
            dest = dest / src.name
        if dest.exists():
            raise ToolError(f"„{self._short(dest)}“ jau yra – neperrašau.")
        if not dest.parent.is_dir():
            raise ToolError(f"Aplanko „{self._short(dest.parent)}“ nėra.")
        if src.is_dir() and (dest == src or src in dest.parents):
            raise ToolError("Aplanko negalima perkelti į jį patį.")
        return dest

    # ---------- veiksmai ----------

    def run(self, action: str, path: str, to: str = "", text: str = "") -> str:
        if action == "list":
            p = self._existing(path)
            if not p.is_dir():
                raise ToolError("Tai failas, ne aplankas.")
            # Naujausi pirmi: „atsisiųsk ir atidaryk“ – ką tik atsisiųstas failas sąrašo pradžioje
            items = sorted(p.iterdir(), key=_mtime, reverse=True)
            items = [i for i in items if not i.name.startswith(("~$", ".")) and i.name.lower() != "desktop.ini"]
            if not items:
                return f"„{self._short(p)}“ tuščias."
            names = [i.name + ("/" if i.is_dir() else "") for i in items[:MAX_LIST]]
            more = f" ir dar {len(items) - MAX_LIST}" if len(items) > MAX_LIST else ""
            return f"„{self._short(p)}“ ({len(items)}, naujausi pirmi): " + "; ".join(names) + more + "."
        if action == "open_folder":
            p = self._existing(path)
            self._reveal(p)
            return "Atidariau." if p.is_dir() else "Parodžiau failą aplanke."
        if action == "create_folder":
            p = self.resolve(path)
            if p.exists():
                raise ToolError(f"„{self._short(p)}“ jau yra.")
            p.mkdir(parents=True)
            return f"Sukūriau aplanką {self._short(p)}."
        if action == "create_text_file":
            p = self.resolve(path)
            if p.suffix.lower() not in TEXT_EXT:
                p = p.with_name(p.name + ".txt")
            if p.exists():
                raise ToolError(f"„{self._short(p)}“ jau yra – neperrašau.")
            if len(text) > MAX_TEXT:
                raise ToolError("Per ilgas tekstas.")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            return f"Sukūriau failą {self._short(p)}."
        if action in ("rename", "move", "copy"):
            src = self._existing(path)
            if action == "rename":
                new_name = to.strip().replace("\\", "/")
                if not new_name or "/" in new_name:
                    raise ToolError("Naujas pavadinimas – tik vardas, be aplanko.")
                if src.is_file() and not Path(new_name).suffix:
                    new_name += src.suffix  # „pervadink į Ataskaita“ – plėtinys lieka
                dest = src.with_name(new_name)
                if dest.exists():
                    raise ToolError(f"„{new_name}“ jau yra – neperrašau.")
            else:
                dest = self._target(src, to)
            if dest.suffix.lower() in EXECUTABLE and src.suffix.lower() not in EXECUTABLE:
                raise ToolError("Programos plėtinio failui nesuteikiu.")
            if action == "copy":
                (shutil.copytree if src.is_dir() else shutil.copy2)(src, dest)
                return f"Nukopijavau į {self._short(dest)}."
            shutil.move(str(src), str(dest))
            return f"{'Pervadinau' if action == 'rename' else 'Perkėliau'}: {self._short(dest)}."
        if action == "delete":
            p = self._existing(path)
            if p in {_known_folder(v, self.home) for v in set(FOLDERS.values())}:
                raise ToolError("Pagrindinių aplankų (Darbalaukis, Dokumentai ...) netrinu.")
            what = f"aplanką {self._short(p)} su visu turiniu" if p.is_dir() else f"failą {self._short(p)}"

            def delete() -> str:
                self._recycle(p)
                return f"Perkėliau į Šiukšlinę: {self._short(p)}."

            return self.confirmations.ask(f"ištrinti {what}? Jis bus perkeltas į Šiukšlinę", delete)
        raise ToolError(f"Nežinomas veiksmas: {action}")

    def tool(self) -> Tool:
        return tool(
            "manage_files",
            "Failų ir aplankų tvarkymas vartotojo aplanke. Veiksmai: list (kas aplanke), open_folder (parodyti "
            "Explorer lange), create_folder, create_text_file (text – turinys), rename (to – naujas vardas), "
            "move ir copy (to – kur), delete (perkelia į Šiukšlinę; Jarvis pats paklaus „Ar tikrai?“). "
            "path ir to: „Darbalaukis/Projektai“, „Dokumentai/ataskaita.pdf“, „Atsisiuntimai“ ar pilnas kelias; "
            "be aplanko – darbalaukis. Failo vietą, jei nežinai, pirma surask find_file. Nenaudojami laukai – tušti.",
            {
                "action": {"type": "string", "enum": ["list", "open_folder", "create_folder", "create_text_file",
                                                      "rename", "move", "copy", "delete"]},
                "path": {"type": "string"},
                "to": {"type": "string"},
                "text": {"type": "string"},
            },
            lambda a: self.run(str(a.get("action", "")), str(a.get("path", "")), str(a.get("to", "")),
                               str(a.get("text", ""))),
        )


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0
