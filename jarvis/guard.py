"""Apsaugos režimas: kol jūsų nėra, Jarvis saugo kompiuterį.

„Jarvis, įjunk apsaugą“ (kompiuteriui ar telefonui) -> po GRACE_S sekundžių (kad spėtumėte atsitraukti)
Jarvis ima stebėti klaviatūrą ir pelę (Windows GetLastInputInfo) bei ar kompiuteris atrakinamas.
Kai kas nors jį paliečia:
  1. kamera padaro dvi nuotraukas (ir ekrano nuotrauką, jei kompiuteris neužrakintas),
  2. nuotraukos išsaugomos data/security/ (tik šiame kompiuteryje),
  3. į telefoną siunčiamas pranešimas su nuotrauka (Announcer, kind="security"; kompiuteris jo garsiai nesako,
     kad žmogus nesužinotų),
  4. kompiuteris užrakinamas (JARVIS_GUARD_LOCK=0 – neužrakinti).
Jei naudojimas tęsiasi, pranešama vėl ne dažniau nei kas REPEAT_S, iš viso ne daugiau MAX_ALERTS kartų.

„Jarvis, išjunk apsaugą“ arba „aš grįžau“ išjungia. Telefonas apie išjungimą visada gauna pranešimą, o jei tuo metu
kas nors ką tik naudojo kompiuterį, ir nuotrauką: taip svetimas negali tyliai išjungti apsaugos balsu.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from .lt import clock, plain
from .tools.base import Tool, ToolError, tool

GRACE_S = 30
REPEAT_S = 120
MAX_ALERTS = 5
KEEP_PHOTOS = 60
# Jei išjungiant apsaugą kompiuteriu naudotasi per tiek sekundžių, pridedama nuotrauka
DISARM_PHOTO_IF_ACTIVE_S = 60
PHOTO_NAME = re.compile(r"^[0-9]{8}-[0-9]{6}-[a-z0-9]{1,12}\.jpg$")


class CameraError(Exception):
    pass


# ---------- tikri Windows veiksmai ----------

def _last_input_ms() -> int | None:
    """Kada paskutinį kartą paspaustas klavišas ar pajudinta pelė (Windows tick, ms). Ne Windows – None."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not ctypes.WinDLL("user32").GetLastInputInfo(ctypes.byref(info)):
        return None
    return int(info.dwTime)


def _idle_seconds() -> float | None:
    last = _last_input_ms()
    if last is None:
        return None
    import ctypes

    now = ctypes.WinDLL("kernel32").GetTickCount() & 0xFFFFFFFF
    return ((now - last) & 0xFFFFFFFF) / 1000.0


def _is_locked() -> bool:
    """Ar rodomas užrakinimo ekranas (įvesties darbalaukis ne „Default“)."""
    if sys.platform != "win32":
        return False
    import ctypes

    user32 = ctypes.WinDLL("user32")
    desk = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
    if not desk:
        return True
    try:
        return not user32.SwitchDesktop(desk)
    finally:
        user32.CloseDesktop(desk)


def _lock() -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.WinDLL("user32").LockWorkStation()


def _camera_photos(index: int = 0, shots: int = 2, gap_s: float = 1.5) -> list[bytes]:
    """Kelios JPEG nuotraukos iš internetinės kameros (OpenCV)."""
    try:
        import cv2
    except ImportError as exc:
        raise CameraError("Neįdiegtas OpenCV: pip install -r requirements.txt") from exc
    backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
    cap = cv2.VideoCapture(index, backend)
    if not cap.isOpened():
        cap.release()
        raise CameraError("Kamera nepasiekiama (išjungta ar naudojama kitos programos)")
    try:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        out: list[bytes] = []
        # Pirmi kadrai būna tamsūs, kol kamera prisitaiko prie šviesos
        next_shot = time.monotonic() + 1.2
        deadline = next_shot + shots * gap_s + 3
        while len(out) < shots and time.monotonic() < deadline:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            if time.monotonic() >= next_shot:
                ok, jpg = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                if ok:
                    out.append(jpg.tobytes())
                next_shot = time.monotonic() + gap_s
        if not out:
            raise CameraError("Kamera negrąžino vaizdo")
        return out
    finally:
        cap.release()


def _screen_photo() -> bytes | None:
    try:
        from .tools.screen import _default_grab, to_jpeg

        return to_jpeg(_default_grab())
    except Exception:
        return None


# ---------- apsauga ----------

class Guard:
    def __init__(
        self,
        data_dir: Path,
        announcer=None,
        log=None,
        grace_s: int = GRACE_S,
        lock_on_alert: bool = True,
        camera: Callable[[], list[bytes]] = _camera_photos,
        screen: Callable[[], bytes | None] = _screen_photo,
        idle_seconds: Callable[[], float | None] = _idle_seconds,
        last_input: Callable[[], int | None] = _last_input_ms,
        is_locked: Callable[[], bool] = _is_locked,
        lock: Callable[[], None] = _lock,
        clock_: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
        background: bool = True,
    ):
        self.dir = Path(data_dir) / "security"
        self.state_file = Path(data_dir) / "guard.json"
        self.announcer = announcer
        self.log = log
        self.grace_s = grace_s
        self.lock_on_alert = lock_on_alert
        self.camera = camera
        self.screen = screen
        self.idle_seconds = idle_seconds
        self.last_input = last_input
        self.is_locked = is_locked
        self.lock = lock
        self.clock = clock_
        self.now = now or (lambda: datetime.now().astimezone())
        self.background = background  # False – nuotraukos daromos iškart (testams)
        self._lock = threading.Lock()
        self.armed = False
        self.armed_since = ""  # kada įjungta (ISO), rodoma telefone
        self.watch_from = 0.0  # nuo kada (clock) stebima
        self.baseline: int | None = None  # paskutinės įvesties laikas stebėjimo pradžioje
        self.was_locked = False
        self.alerts = 0
        self.last_alert = -1e12
        self.events: list[dict] = []  # šio įjungimo įvykiai: {"at", "photos"}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._load()

    # ---- būsena faile: perkrovus serverį apsauga lieka įjungta ----
    def _load(self) -> None:
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if data.get("armed"):
            self.armed = True
            self.armed_since = str(data.get("since", ""))
            self.events = [e for e in data.get("events", []) if isinstance(e, dict)][-20:]
            self.watch_from = self.clock() + self.grace_s
            self.baseline = None

    def _save(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        data = {"armed": self.armed, "since": self.armed_since, "events": self.events[-20:]}
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.state_file)

    def _write_log(self, action: str, **fields) -> None:
        if self.log is not None:
            self.log.write(action, **fields)

    # ---- valdymas ----
    def arm(self) -> str:
        if sys.platform != "win32" and self.last_input is _last_input_ms:
            raise ToolError("Apsaugos režimas veikia tik Windows kompiuteryje.")
        with self._lock:
            if self.armed:
                return "Apsauga jau įjungta."
            self.armed = True
            self.armed_since = self.now().isoformat(timespec="seconds")
            self.watch_from = self.clock() + self.grace_s
            self.baseline = None
            self.alerts = 0
            self.last_alert = -1e12
            self.events = []
            self._save()
        self._write_log("guard_armed")
        return (f"Apsauga įsijungs po {self.grace_s} sekundžių. Jei kas nors palies kompiuterį, "
                "nufotografuosiu ir atsiųsiu nuotrauką į telefoną.")

    def disarm(self) -> str:
        with self._lock:
            if not self.armed:
                return "Apsauga ir taip išjungta."
            self.armed = False
            events = list(self.events)
            self._save()
        idle = None
        try:
            idle = self.idle_seconds()
        except Exception:
            pass
        image = None
        if idle is not None and idle < DISARM_PHOTO_IF_ACTIVE_S:
            photos = self._take_photos("off", with_screen=False)
            image = photos[0] if photos else None
        n = len(events)
        if self.announcer is not None:
            self.announcer.add(f"Apsauga išjungta {clock(self.now())}." + (f" Įspėjimų buvo: {n}." if n else ""),
                               kind="security", image=self.photo_url(image) if image else None)
        self._write_log("guard_disarmed", alerts=n)
        if n:
            return f"Apsauga išjungta. Kol jūsų nebuvo, kompiuteriu naudotasi {n} kart{'ą' if n == 1 else 'us'}, nuotraukos telefone."
        return "Apsauga išjungta. Kol jūsų nebuvo, kompiuterio niekas nelietė."

    def status(self) -> dict:
        return {"armed": self.armed, "since": self.armed_since,
                "watching": self.armed and self.clock() >= self.watch_from,
                "events": [dict(e, photos=[self.photo_url(p) for p in e.get("photos", [])]) for e in self.events]}

    def status_text(self) -> str:
        if not self.armed:
            return "Apsauga išjungta."
        n = len(self.events)
        if n:
            last = self.events[-1].get("time", "")
            return f"Apsauga įjungta. Kompiuteriu naudotasi {n} kart{'ą' if n == 1 else 'us'}, paskutinį kartą {last}."
        return "Apsauga įjungta, kompiuterio niekas nelietė."

    # ---- stebėjimas ----
    def tick(self) -> bool:
        """Vienas patikrinimas (kas sekundę). True – pastebėtas naudojimas ir išsiųstas įspėjimas."""
        if not self.armed or self.clock() < self.watch_from:
            return False
        try:
            last = self.last_input()
            locked = self.is_locked()
        except Exception:
            return False
        if self.baseline is None:
            self.baseline = last
            self.was_locked = locked
            return False
        touched = last is not None and last != self.baseline
        unlocked = self.was_locked and not locked
        self.was_locked = locked
        if not (touched or unlocked):
            return False
        self.baseline = last
        if self.alerts >= MAX_ALERTS or self.clock() - self.last_alert < REPEAT_S:
            return False
        self.alerts += 1
        self.last_alert = self.clock()
        if self.background:
            threading.Thread(target=self._alert, args=(unlocked,), name="jarvis-guard-alert", daemon=True).start()
        else:
            self._alert(unlocked)
        return True

    def _alert(self, unlocked: bool) -> None:
        # Pirmiausia nuotrauka (kol žmogus prie kompiuterio), tik tada užrakinama
        photos = self._take_photos("cam", with_screen=not unlocked)
        if self.lock_on_alert:
            try:
                self.lock()
            except Exception:
                pass
        when = clock(self.now())
        what = "Kažkas atrakino kompiuterį" if unlocked else "Kažkas naudoja kompiuterį"
        text = f"Dėmesio! {what} ({when})."
        text += " Nuotrauka pridėta." if photos else " Nuotraukos padaryti nepavyko."
        with self._lock:
            self.events.append({"at": self.now().isoformat(timespec="seconds"), "time": when, "photos": photos})
            self._save()
        if self.announcer is not None:
            # Pirma kameros nuotrauka (jei kameros nėra – ekrano)
            self.announcer.add(text, kind="security", image=self.photo_url(photos[0]) if photos else None)
        self._write_log("guard_alert", unlocked=unlocked, photos=photos)

    def _take_photos(self, tag: str, with_screen: bool) -> list[str]:
        stamp = self.now().strftime("%Y%m%d-%H%M%S")
        names: list[str] = []
        try:
            for i, jpg in enumerate(self.camera(), 1):
                names.append(self._store(f"{stamp}-{tag}{i}.jpg", jpg))
        except Exception as exc:
            self._write_log("guard_camera_error", error=str(exc))
        if with_screen:
            shot = self.screen()
            if shot:
                names.append(self._store(f"{stamp}-screen.jpg", shot))
        self._cleanup()
        return names

    def _store(self, name: str, data: bytes) -> str:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / name).write_bytes(data)
        return name

    def _cleanup(self) -> None:
        files = sorted(self.dir.glob("*.jpg"))
        for f in files[:-KEEP_PHOTOS]:
            try:
                f.unlink()
            except OSError:
                pass

    @staticmethod
    def photo_url(name: str) -> str:
        return f"/security/photos/{name}"

    def photo_path(self, name: str) -> Path | None:
        if not PHOTO_NAME.match(name):
            return None
        path = self.dir / name
        return path if path.is_file() else None

    # ---- fono gija ----
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="jarvis-guard", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(1.0):
            try:
                self.tick()
            except Exception:
                logging.getLogger("jarvis").exception("Apsaugos klaida")

    # ---- įrankis ir greitos komandos ----
    def tool(self) -> Tool:
        def run(args: dict) -> str:
            action = args.get("action")
            if action == "arm":
                return self.arm()
            if action == "disarm":
                return self.disarm()
            if action == "status":
                return self.status_text()
            raise ToolError("Nežinomas veiksmas")

        return tool(
            "security_mode",
            "Kompiuterio apsaugos režimas, kai vartotojo nėra: arm – įjungti (jei kas nors palies kompiuterį, kamera "
            "nufotografuoja ir nuotrauka siunčiama į telefoną), disarm – išjungti, status – ar įjungta ir ar kas lietė.",
            {"action": {"type": "string", "enum": ["arm", "disarm", "status"]}},
            run,
        )

    def match(self, text: str) -> tuple[str, dict] | None:
        words = [plain(w) for w in text.split()]
        words = [w for w in words if w and w not in FILLER]
        if not words or len(words) > 7 or words[0] in ("primink", "pazadink", "prisimink"):
            return None
        guard_word = any(w.startswith(GUARD_WORDS) for w in words)
        if self.armed and words in (["as", "grizau"], ["grizau"], ["as", "namie"], ["as", "namuose"]):
            return "security_mode", {"action": "disarm"}
        if not guard_word:
            # „saugok kompiuterį“, „budėk“
            if words[0] in ("saugok", "budek", "sergek") and len(words) <= 3:
                return "security_mode", {"action": "arm"}
            if words[0] == "kas" and any(w.startswith("naudoj") for w in words) and any(
                    w.startswith("kompiuter") for w in words):
                return "security_mode", {"action": "status"}
            return None
        if any(w in OFF_VERBS for w in words):
            return "security_mode", {"action": "disarm"}
        if any(w in ON_VERBS for w in words) or words[0].startswith("apsaugos") and any(
                w.startswith("rezim") for w in words):
            return "security_mode", {"action": "arm"}
        if words[0] in ("ar", "kokia") or any(w.startswith(("busen", "ijungt")) for w in words):
            return "security_mode", {"action": "status"}
        return None


GUARD_WORDS = ("apsaug", "sargyb", "signalizacij")
ON_VERBS = {"ijunk", "ijungk", "aktyvuok", "paleisk", "uzdek", "saugok", "jungk", "ijungti", "pradek"}
OFF_VERBS = {"isjunk", "isjungk", "deaktyvuok", "baik", "sustabdyk", "nuimk", "atjunk", "isjungti"}
FILLER = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a", "tai", "man", "mano", "pone",
          "kompiuterio", "kompiuteri", "kompiuteris", "dabar", "tuoj"}
