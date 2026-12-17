"""Nutraukimas kalbant (barge-in): kol Jarvis kalba, jį galima pertraukti pasakius „Jarvis“.

Kompiuterio mikrofonas girdi ir patį Jarvį (garsiakalbiai), todėl vien garso stiprumu pertraukimo
atpažinti negalima: Jarvis pertrauktų pats save. Todėl kalbant klausomasi tik vardo:

- „name“ režimas: kas ~0,8 s Whisper atpažįsta paskutines ~3 s garso. Jei jose girdisi „Jarvis“,
  jis patikrinamas dar kartą be užuominos (kaip PR #89: kad televizorius ar užuomina triukšme
  nepažadintų), o Jarvio paties žodžiai atmetami (jei atsakyme pačiame yra „Jarvis“, ta dalis nesiklauso).
- „hey“ režimas (procesorius): openWakeWord „Hey Jarvis“ modelis tikrina kiekvieną kadrą.

Išgirdus vardą, grojimas iškart sustabdomas, o VoiceAssistant išklauso komandą („Jarvis, užteks“,
„Jarvis, o rytoj?“ ar tik „Jarvis“ ir tada komanda).
"""

from __future__ import annotations

import logging
import threading
import time
import unicodedata
from collections import deque

import numpy as np

from .audio import FRAME_MS, rms

log = logging.getLogger("jarvis.voice")

WINDOW_S = 3.0  # kiek paskutinių sekundžių atpažinti
STEP_S = 0.8  # kaip dažnai
MIN_LEVEL = 300.0  # tylesnio lango net neatpažįstame


def _plain(word: str) -> str:
    word = unicodedata.normalize("NFKD", word.lower())
    return "".join(c for c in word if c.isalnum() and not unicodedata.combining(c))


def after_wake(text: str) -> str | None:
    """Tekstas po paskutinio „Jarvis“ lange („…ir rytoj bus Jarvis užteks“ -> „užteks“). None – vardo nėra."""
    from .assistant import WAKE_NAMES

    words = text.split()
    for i in range(len(words) - 1, -1, -1):
        if _plain(words[i]) in WAKE_NAMES:
            return " ".join(words[i + 1:]).lstrip(" ,.!?;:–-").strip()
    return None


def mentions_wake(text: str) -> bool:
    """Laisvas patikrinimas (be užuominos): bet kur tekste yra į „Jarvis“ panašus žodis."""
    from .assistant import WAKE_NAMES, _WAKE_LIKE

    return any(_plain(w) in WAKE_NAMES or _WAKE_LIKE.search(_plain(w)) for w in text.split())


class BargeIn:
    """Foninė gija, kuri kol Jarvis kalba skaito mikrofoną ir laukia vardo.

    Naudojimas: start(tekstas) prieš grojimą, stop() po jo. `heard` – ar pertraukta,
    `audio` – „name“ režime paskutinis langas (su vardu ir galbūt komandos pradžia)."""

    def __init__(self, mic, speaker, stt=None, wake=None, window_s: float = WINDOW_S, step_s: float = STEP_S):
        self.mic = mic
        self.speaker = speaker
        self.stt = stt
        self.wake = wake
        self.window_frames = max(1, int(window_s * 1000 / FRAME_MS))
        self.step_frames = max(1, int(step_s * 1000 / FRAME_MS))
        self.heard = threading.Event()
        self.audio: np.ndarray | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._spoken = ""

    @property
    def by_name(self) -> bool:
        return self.wake is None

    def start(self, spoken: str) -> None:
        self.heard.clear()
        self._stop.clear()
        self.audio = None
        self._spoken = spoken
        if self.by_name and mentions_wake(spoken):
            # Jarvis pats ištars „Jarvis“ – kad nepertrauktų savęs, šio atsakymo nesiklausome
            log.debug("Atsakyme yra „Jarvis“, nutraukimas kalbant išjungtas")
            self._thread = None
            return
        if self.wake is not None:
            self.wake.reset()
        self._thread = threading.Thread(target=self._run, name="jarvis-barge-in", daemon=True)
        self._thread.start()

    def stop(self) -> bool:
        """Sustabdo klausymąsi. Grąžina True, jei Jarvis buvo pertrauktas."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        if self.wake is not None:
            self.wake.reset()
        resume = getattr(self.speaker, "resume", None)
        if resume is not None:
            resume()  # kad vėl skambėtų signalai ir kitas atsakymas
        return self.heard.is_set()

    def _run(self) -> None:
        window: deque[np.ndarray] = deque(maxlen=self.window_frames)
        since = 0
        try:
            while not self._stop.is_set():
                frame = self.mic.read()
                if self._stop.is_set():
                    return
                if self.wake is not None:
                    if self.wake.heard(frame):
                        self._interrupt(None)
                        return
                    continue
                window.append(frame)
                since += 1
                if since < self.step_frames or len(window) < self.step_frames:
                    continue
                since = 0
                audio = np.concatenate(window)
                if self._addressed(audio):
                    self._interrupt(audio)
                    return
        except Exception:  # klaida klausantis neturi sugadinti atsakymo
            log.exception("Nutraukimo klausymas sustojo")

    def _addressed(self, audio: np.ndarray) -> bool:
        if rms(audio) < MIN_LEVEL:
            return False
        text = self.stt.transcribe(audio)
        if not text or after_wake(text) is None:
            return False
        if self._echo(text):
            log.debug("Girdžiu save, ne nutraukimas: %s", text)
            return False
        check = getattr(self.stt, "transcribe_unprompted", None)
        if check is not None and not mentions_wake(check(audio)):
            log.info("„Jarvis“ girdisi tik su užuomina, nenutraukiu: %s", text)
            return False
        log.info("Pertraukė kalbant: %s", text)
        return True

    def _echo(self, text: str) -> bool:
        """Ar atpažintas langas – tik paties Jarvio žodžiai (be tikro vardo)."""
        spoken = {_plain(w) for w in self._spoken.split()}
        rest = after_wake(text) or ""
        words = [_plain(w) for w in rest.split()]
        words = [w for w in words if w]
        # Po vardo – vien Jarvio sakomi žodžiai: greičiausiai Whisper „išgirdo“ vardą jo balse
        return len(words) >= 3 and sum(w in spoken for w in words) / len(words) >= 0.8

    def _interrupt(self, audio: np.ndarray | None) -> None:
        self.audio = audio
        self.heard.set()
        stop = getattr(self.speaker, "stop", None)
        if stop is not None:
            try:
                stop()
            except Exception:
                log.exception("Nepavyko sustabdyti grojimo")
        # trumpai leidžiame garsiakalbiui nutilti, kad komandos įrašas neprasidėtų nuo aido
        time.sleep(0.05)
