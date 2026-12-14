"""Veido atpažinimas: Jarvis pažįsta savininką ir pasisveikina, kai jis prisėda prie kompiuterio.

Viskas nemokama ir vietoje, be interneto (tik modeliai parsisiunčiami vieną kartą):
- OpenCV YuNet randa veidą kadre, SFace paverčia jį 128 skaičių „atspaudu“ (OpenCV Zoo modeliai, ~39 MB,
  saugomi data/models/).
- „Jarvis, išmok mano veidą“: kamera kelias sekundes daro kadrus, išsaugomi tik atspaudai (skaičiai)
  data/faces/owner.npy, jokių nuotraukų. „Pamiršk mano veidą“ juos ištrina.
- Kai kompiuteris buvo užrakintas arba nenaudojamas bent JARVIS_GREET_AWAY minučių ir vėl paliečiamas,
  kamera trumpam (~2 s) įsijungia. Jei mato savininką, Jarvis pasisveikina kompiuterio balsu.
  Svetimam nieko nesakoma; telefonas pasisveikinimų negauna. Kol įjungta apsauga, nesisveikinama.
"""

from __future__ import annotations

import hashlib
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from .camera import CameraError, grab_frames
from .guard import _idle_seconds, _is_locked
from .lt import plain
from .tools.base import Tool, ToolError, tool

MODEL_BASE = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
MODELS = {
    "detector": ("face_detection_yunet_2023mar.onnx", "face_detection_yunet/face_detection_yunet_2023mar.onnx",
                 "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "recognizer": ("face_recognition_sface_2021dec.onnx",
                   "face_recognition_sface/face_recognition_sface_2021dec.onnx",
                   "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}
# SFace kosinusinio panašumo riba tam pačiam žmogui (OpenCV rekomenduoja 0.363); šiek tiek griežčiau
MATCH_THRESHOLD = 0.40
MIN_FACE_PX = 60
ENROLL_FRAMES = 16
MIN_ENROLL = 5
MAX_EMBEDDINGS = 120

# Pasisveikinimas
AWAY_S = 10 * 60
COOLDOWN_S = 10 * 60
ACTIVE_S = 5  # paliestas per tiek sekundžių – žmogus prie kompiuterio
RETRY_S = 15
MEDIA_CHECK_S = 30

log_ = logging.getLogger("jarvis")


def _download(url: str, path: Path, sha256: str) -> None:
    import httpx

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    digest = hashlib.sha256()
    with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r:
        r.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in r.iter_bytes(1 << 16):
                digest.update(chunk)
                f.write(chunk)
    if digest.hexdigest() != sha256:
        tmp.unlink(missing_ok=True)
        raise ToolError("Parsisiųstas veido modelis sugadintas, pabandyk dar kartą.")
    tmp.replace(path)


class FaceEngine:
    """YuNet (veido radimas) + SFace (atspaudas). Modeliai parsisiunčiami pirmą kartą."""

    def __init__(self, model_dir: Path, download: Callable[[str, Path, str], None] = _download):
        self.model_dir = Path(model_dir)
        self.download = download
        self._lock = threading.Lock()
        self._detector = None
        self._recognizer = None

    def _ensure(self) -> None:
        if self._recognizer is not None:
            return
        try:
            import cv2
        except ImportError as exc:
            raise ToolError("Neįdiegtas OpenCV: pip install -r requirements.txt") from exc
        paths = {}
        for key, (name, rel, sha) in MODELS.items():
            path = self.model_dir / name
            if not path.is_file():
                try:
                    self.download(MODEL_BASE + rel, path, sha)
                except ToolError:
                    raise
                except Exception as exc:
                    raise ToolError("Nepavyko parsisiųsti veido atpažinimo modelio. Ar yra internetas?") from exc
            paths[key] = str(path)
        self._detector = cv2.FaceDetectorYN.create(paths["detector"], "", (320, 320), 0.8, 0.3, 5000)
        self._recognizer = cv2.FaceRecognizerSF.create(paths["recognizer"], "")

    def embed(self, frame) -> np.ndarray | None:
        """Didžiausio kadro veido atspaudas (normuotas, 128 skaičių) arba None, jei veido nėra."""
        with self._lock:
            self._ensure()
            h, w = frame.shape[:2]
            self._detector.setInputSize((w, h))
            _, faces = self._detector.detect(frame)
            if faces is None or len(faces) == 0:
                return None
            face = max(faces, key=lambda f: f[2] * f[3])
            if min(face[2], face[3]) < MIN_FACE_PX:
                return None  # per toli ar per mažas
            aligned = self._recognizer.alignCrop(frame, face)
            feature = self._recognizer.feature(aligned).astype(np.float32).ravel()
        norm = float(np.linalg.norm(feature))
        return feature / norm if norm else None


class FaceId:
    """Savininko veidas: išmokimas, pamiršimas ir patikrinimas."""

    def __init__(self, data_dir: Path, engine: FaceEngine | None = None,
                 frames: Callable[[int, float], list] | None = None, log=None, camera_index: int = 0):
        self.file = Path(data_dir) / "faces" / "owner.npy"
        self.engine = engine or FaceEngine(Path(data_dir) / "models")
        self.frames = frames or (lambda count, gap: grab_frames(camera_index, count, gap, width=640, height=480))
        self.log = log
        self._lock = threading.Lock()
        self.embeddings = self._load()

    def _load(self) -> np.ndarray | None:
        try:
            data = np.load(self.file)
        except (OSError, ValueError):
            return None
        return data.astype(np.float32) if data.ndim == 2 and len(data) else None

    def _write_log(self, action: str, **fields) -> None:
        if self.log is not None:
            self.log.write(action, **fields)

    @property
    def enrolled(self) -> bool:
        return self.embeddings is not None

    def _embeddings(self, frames) -> list[np.ndarray]:
        out = []
        for frame in frames:
            e = self.engine.embed(frame)
            if e is not None:
                out.append(e)
        return out

    def enroll(self) -> str:
        try:
            frames = self.frames(ENROLL_FRAMES, 0.3)
        except CameraError as exc:
            raise ToolError(f"{exc}.") from exc
        found = self._embeddings(frames)
        if len(found) < MIN_ENROLL:
            raise ToolError("Nepavyko gerai pamatyti veido. Atsisėsk priešais kamerą, kad veidas būtų apšviestas, "
                            "ir pabandyk dar kartą.")
        new = np.stack(found)
        # Jei kadre šmėstelėjo kitas žmogus: paliekami tik į vidurkį panašūs atspaudai
        center = new.mean(axis=0)
        center /= np.linalg.norm(center)
        new = new[new @ center >= 0.6]
        if len(new) < MIN_ENROLL:
            raise ToolError("Kadre mačiau per daug skirtingų veidų. Pabandyk, kai prie kameros būsi vienas.")
        with self._lock:
            again = self.enrolled
            if again:
                best = float(np.max(self.embeddings @ center))
                if best < MATCH_THRESHOLD - 0.1:
                    raise ToolError("Šis veidas nepanašus į jau įsimintą. Jei nori įsiminti iš naujo, pirma pasakyk "
                                    "„pamiršk mano veidą“.")
                new = np.concatenate([self.embeddings, new])[-MAX_EMBEDDINGS:]
            self.file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.file.with_name("owner.tmp.npy")
            np.save(tmp, new.astype(np.float32))
            tmp.replace(self.file)
            self.embeddings = new
        self._write_log("face_enrolled", samples=len(new), again=again)
        if again:
            return "Papildžiau tavo veido atspaudą. Dabar atpažinsiu dar geriau."
        return "Įsiminiau tavo veidą. Kai prisėsi prie kompiuterio, pasisveikinsiu."

    def forget(self) -> str:
        with self._lock:
            if not self.enrolled:
                return "Tavo veido ir taip neprisimenu."
            self.file.unlink(missing_ok=True)
            self.embeddings = None
        self._write_log("face_forgotten")
        return "Pamiršau tavo veidą. Daugiau kamera tavęs neieškos."

    def score(self, frames) -> float | None:
        """Didžiausias panašumas į savininką tarp kadrų; None – veido kadruose nėra."""
        if not self.enrolled:
            return None
        found = self._embeddings(frames)
        if not found:
            return None
        return float(np.max(np.stack(found) @ self.embeddings.T))

    def check(self) -> bool | None:
        """True – prie kompiuterio savininkas, False – kažkas kitas, None – veido nesimato ar kamera užimta."""
        if not self.enrolled:
            return None
        try:
            frames = self.frames(3, 0.4)
        except CameraError:
            return None
        score = self.score(frames)
        if score is None:
            return None
        self._write_log("face_check", owner=score >= MATCH_THRESHOLD, score=round(score, 3))
        return score >= MATCH_THRESHOLD

    def status_text(self) -> str:
        if not self.enrolled:
            return "Tavo veido dar nepažįstu. Pasakyk „išmok mano veidą“."
        return "Tavo veidą pažįstu ir pasisveikinu, kai prisėdi prie kompiuterio."

    def whoami(self) -> str:
        if not self.enrolled:
            return self.status_text()
        result = self.check()
        if result is None:
            return "Dabar tavęs nematau. Gal kamera užimta ar uždengta?"
        return "Taip, matau tave." if result else "Matau kažką, bet ne tave."

    # ---- įrankis ir greitos komandos ----
    def tool(self) -> Tool:
        def run(args: dict) -> str:
            action = args.get("action")
            if action == "enroll":
                return self.enroll()
            if action == "forget":
                return self.forget()
            if action == "check":
                return self.whoami()
            if action == "status":
                return self.status_text()
            raise ToolError("Nežinomas veiksmas")

        return tool(
            "face_id",
            "Savininko veido atpažinimas kamera (tik šiame kompiuteryje): enroll – išmokti vartotojo veidą (jis turi "
            "žiūrėti į kamerą), forget – pamiršti, check – ar dabar prie kompiuterio vartotojas, status – ar veidas "
            "išmoktas. Atpažinęs vartotoją, Jarvis pasisveikina, kai šis prisėda prie kompiuterio.",
            {"action": {"type": "string", "enum": ["enroll", "forget", "check", "status"]}},
            run,
        )

    def match(self, text: str) -> tuple[str, dict] | None:
        words = [plain(w) for w in text.split()]
        words = [w for w in words if w and w not in FILLER]
        if not words or len(words) > 6:
            return None
        face = any(w.startswith("veid") for w in words)
        if face:
            if words[0] in FORGET_VERBS:
                return "face_id", {"action": "forget"}
            if words[0] in LEARN_VERBS:
                return "face_id", {"action": "enroll"}
            if words[0] in ("ar", "kaip") and any(w.startswith(("atpazist", "pazist", "zinai", "prisimeni"))
                                                  for w in words):
                return "face_id", {"action": "status"}
            return None
        # „ar atpažįsti mane?“, „ar matai mane?“, „kas aš?“
        if words in (["ar", "atpazisti", "mane"], ["ar", "matai", "mane"], ["ar", "mane", "matai"],
                     ["ar", "mane", "atpazisti"], ["kas", "as"], ["ar", "zinai", "kas", "as"]):
            return "face_id", {"action": "check"}
        return None


LEARN_VERBS = {"ismok", "ismokti", "isimink", "prisimink", "isiminti", "atsimink", "nuskenuok", "skenuok",
               "uzregistruok", "registruok", "irasyk", "pridek", "atnaujink", "papildyk"}
FORGET_VERBS = {"pamirsk", "istrink", "panaikink", "pamirsti", "trink"}
FILLER = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a", "tai", "dabar", "mano",
          "tu", "dar", "karta", "is", "naujo"}


def _media_playing() -> bool:
    """Ar kas nors groja (filmas, YouTube, muzika): tada žmogus greičiausiai prie kompiuterio, tik jo neliečia."""
    if sys.platform != "win32":
        return False
    try:
        import asyncio

        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )
    except ImportError:
        return False

    async def run() -> bool:
        manager = await Manager.request_async()
        return any(s.get_playback_info().playback_status == 4 for s in manager.get_sessions())

    try:
        return asyncio.run(run())
    except Exception:  # noqa: BLE001
        return False


class Greeter:
    """Fono gija: kai savininkas sugrįžta prie kompiuterio, Jarvis jį atpažįsta ir pasisveikina."""

    def __init__(self, faces: FaceId, personality, announcer, guard=None, log=None, away_s: int = AWAY_S,
                 cooldown_s: int = COOLDOWN_S, enabled: bool = True,
                 idle_seconds: Callable[[], float | None] = _idle_seconds,
                 is_locked: Callable[[], bool] = _is_locked,
                 media_playing: Callable[[], bool] = _media_playing,
                 clock: Callable[[], float] = time.monotonic, background: bool = True,
                 sleep: Callable[[float], None] = time.sleep):
        self.faces = faces
        self.personality = personality
        self.announcer = announcer
        self.guard = guard
        self.log = log
        self.away_s = away_s
        self.cooldown_s = cooldown_s
        self.enabled = enabled
        self.idle_seconds = idle_seconds
        self.is_locked = is_locked
        self.media_playing = media_playing
        self.clock = clock
        self.background = background
        self.sleep = sleep
        # Paleidus Jarvis laikoma, kad savininko „nebuvo“: pirmą kartą prisėdus – pasisveikinama
        self.away = True
        self.away_since: float | None = None
        self.last_greet = -1e12
        self._media_at = -1e12
        self._busy = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> bool:
        """Vienas patikrinimas. True – savininkas ką tik sugrįžo ir pradėtas atpažinimas."""
        if not self.enabled or not self.faces.enrolled:
            return False
        try:
            idle = self.idle_seconds()
            locked = self.is_locked()
        except Exception:
            return False
        if idle is None:
            return False  # ne Windows
        now = self.clock()
        if locked or idle >= self.away_s:
            if not self.away:
                if not locked:
                    if now - self._media_at < MEDIA_CHECK_S:
                        return False
                    self._media_at = now
                    if self.media_playing():
                        return False  # žiūri filmą: ne išėjo
                self.away = True
                self.away_since = now - (0 if locked else idle)
            return False
        if not self.away or idle > ACTIVE_S:
            return False
        self.away = False
        away_for = now - self.away_since if self.away_since is not None else None
        if self.guard is not None and getattr(self.guard, "armed", False):
            return False  # apsauga pati pasirūpins
        if now - self.last_greet < self.cooldown_s:
            return False
        if self.background:
            threading.Thread(target=self._greet, args=(away_for,), name="jarvis-greet", daemon=True).start()
        else:
            self._greet(away_for)
        return True

    def _greet(self, away_for: float | None) -> None:
        if not self._busy.acquire(blocking=False):
            return
        try:
            for attempt in range(2):
                result = self.faces.check()
                if result is not None:
                    break
                if attempt == 0:
                    self.sleep(RETRY_S)  # gal dar tik sėdasi ar pasilenkęs
            if not result:
                return
            self.last_greet = self.clock()
            text = self.personality.greeting(away_for)
            self.announcer.add(text, kind="greeting", only="pc")
            if self.log is not None:
                self.log.write("face_greeting", text=text, away_s=round(away_for) if away_for else None)
        finally:
            self._busy.release()

    def start(self) -> None:
        if self._thread is None and self.enabled:
            self._thread = threading.Thread(target=self._run, name="jarvis-greeter", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(2.0):
            try:
                self.tick()
            except Exception:
                log_.exception("Pasisveikinimo klaida")
