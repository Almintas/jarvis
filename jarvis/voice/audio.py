"""Mikrofonas, kalbos pabaigos aptikimas ir garso grojimas.

Sunkios bibliotekos (sounddevice, miniaudio) importuojamos tik kai jų reikia,
todėl testai ir serveris veikia ir be jų.
"""

from __future__ import annotations

import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np

SAMPLE_RATE = 16000
FRAME = 1280  # 80 ms – tiek, kiek vienu kartu nori openWakeWord
FRAME_MS = FRAME * 1000 // SAMPLE_RATE


def rms(frame: np.ndarray) -> float:
    if frame.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))


# Kalba – tai, kas tiek kartų garsiau už foninį triukšmą. Su 3,0 tyliai kalbant (ar per atstumą) frazė
# kartais net neprasidėdavo.
SPEECH_RATIO = 2.5


@dataclass
class Endpointer:
    """Nustato, kada žmogus baigė kalbėti, pagal garso stiprumą.

    Triukšmo lygis matuojamas prieš komandą (kol laukiama „Hey Jarvis“),
    kalba laikoma tai, kas bent `ratio` kartų garsiau už triukšmą.
    """

    # Logai: po sakinio pabaigos Jarvis tylėdavo 1,4 s, kol suprasdavo, kad baigta. Pauzę sakinio viduje
    # („paleisk ir…“, „ee“) vis tiek dengia assistant.complete(): tada dar 3 s laukiama tęsinio.
    silence_ms: int = 900
    max_s: float = 15.0
    wait_s: float = 5.0  # kiek laukti, kol žmogus pradės kalbėti
    ratio: float = SPEECH_RATIO
    min_level: float = 300.0  # int16 RMS: tyliau už tai niekada nelaikoma kalba
    noise: float = 100.0
    frames: list[np.ndarray] = field(default_factory=list)
    _heard: bool = False
    _quiet_ms: int = 0

    def calibrate(self, frame: np.ndarray) -> None:
        """Lėtai seka foninio triukšmo lygį (kviečiama laukiant pažadinimo žodžio)."""
        self.noise = 0.95 * self.noise + 0.05 * rms(frame)

    @property
    def threshold(self) -> float:
        return max(self.min_level, self.noise * self.ratio)

    def reset(self) -> None:
        self.frames = []
        self._heard = False
        self._quiet_ms = 0

    @property
    def heard_speech(self) -> bool:
        return self._heard

    def feed(self, frame: np.ndarray) -> bool:
        """Prideda kadrą. Grąžina True, kai įrašymą reikia baigti."""
        self.frames.append(frame)
        elapsed_ms = len(self.frames) * FRAME_MS
        if rms(frame) >= self.threshold:
            self._heard = True
            self._quiet_ms = 0
        elif self._heard:
            self._quiet_ms += FRAME_MS
        if self._heard and self._quiet_ms >= self.silence_ms:
            return True
        if not self._heard and elapsed_ms >= self.wait_s * 1000:
            return True
        return elapsed_ms >= self.max_s * 1000

    def audio(self) -> np.ndarray:
        if not self.frames:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(self.frames)


NOISE_PERCENTILE = 20  # nuolatinio triukšmo lygis – tyliausios 20 % ilgos frazės vietų
NOISE_MAX = 1200.0  # int16 RMS: aukščiau triukšmo lygio nekeliame, kad balsas vis dar būtų girdimas


class Segmenter:
    """Nuolat klausosi ir išskiria atskiras frazes (kalba iki tylos) – pažadinimui žodžiu „Jarvis“."""

    def __init__(self, silence_ms: int = 700, max_s: float = 12.0, min_speech_ms: int = 240,
                 ratio: float = SPEECH_RATIO, min_level: float = 300.0, preroll_frames: int = 4):
        self.silence_ms = silence_ms
        self.max_frames = int(max_s * 1000 / FRAME_MS)
        self.min_speech_frames = max(1, min_speech_ms // FRAME_MS)
        self.ratio = ratio
        self.min_level = min_level
        self.noise = 100.0
        self._preroll: deque[np.ndarray] = deque(maxlen=preroll_frames)
        self.reset()

    @property
    def threshold(self) -> float:
        return max(self.min_level, self.noise * self.ratio)

    def reset(self) -> None:
        self._frames: list[np.ndarray] = []
        self._speech = 0
        self._quiet_ms = 0

    @property
    def active(self) -> bool:
        return bool(self._frames)

    @property
    def duration_s(self) -> float:
        """Kiek sekundžių jau trunka dabartinė (dar nebaigta) frazė."""
        return len(self._frames) * FRAME_MS / 1000

    def peek(self) -> np.ndarray:
        """Dabartinės frazės pradžia (frazė nebaigiama ir nenutraukiama)."""
        if not self._frames:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(self._frames)

    def _adapt_noise(self) -> None:
        """Frazė truko iki ribos be jokios pauzės: tai nuolatinis triukšmas (televizorius, ventiliatorius), ne kalba.
        Triukšmo lygis matuojamas tik tyloje, todėl įsijungus triukšmui slenkstis likdavo per žemas – Jarvis be
        perstojo „girdėdavo“ 12 s frazes, o jūsų žodžiai susimaišydavo su triukšmu ir balso patikra jų neatpažindavo.
        Dabar triukšmo lygis pakeliamas iki tyliausių šios frazės vietų."""
        levels = [rms(f) for f in self._frames]
        floor = float(np.percentile(levels, NOISE_PERCENTILE)) if levels else 0.0
        if floor > self.noise:
            self.noise = min(floor, NOISE_MAX)

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        """Grąžina visą frazę, kai ji baigiasi; kitaip None."""
        loud = rms(frame) >= self.threshold
        if not self._frames:
            if not loud:
                self.noise = 0.95 * self.noise + 0.05 * rms(frame)
                self._preroll.append(frame)
                return None
            self._frames = list(self._preroll)  # kad nenukirstų pirmo skiemens
            self._preroll.clear()
        self._frames.append(frame)
        if loud:
            self._speech += 1
            self._quiet_ms = 0
        else:
            self._quiet_ms += FRAME_MS
        if self._quiet_ms >= self.silence_ms or len(self._frames) >= self.max_frames:
            if self._quiet_ms < self.silence_ms:
                self._adapt_noise()
            audio, speech = np.concatenate(self._frames), self._speech
            self.reset()
            return audio if speech >= self.min_speech_frames else None
        return None


def _device(value: str | None):
    if value is None:
        return None
    return int(value) if value.isdigit() else value


class Microphone:
    """Nuolatinis 16 kHz mono srautas iš mikrofono, skaidomas po 80 ms."""

    def __init__(self, device: str | None = None):
        import sounddevice as sd

        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=500)
        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=FRAME,
            device=_device(device),
            callback=self._callback,
        )

    def _callback(self, indata, frames, time, status) -> None:  # noqa: ARG002
        try:
            self._queue.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def __enter__(self) -> "Microphone":
        self._stream.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stream.stop()
        self._stream.close()

    def read(self) -> np.ndarray:
        return self._queue.get()

    def drain(self) -> None:
        """Išmeta viską, kas įrašyta, kol Jarvis pats kalbėjo (kad neišgirstų savęs)."""
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return


class Speaker:
    def __init__(self, device: str | None = None):
        self.device = _device(device)
        self._stopped = threading.Event()

    def play_pcm(self, samples: np.ndarray, sample_rate: int) -> None:
        """Groja iki galo arba kol kita gija iškvies stop() (nutraukimas kalbant)."""
        import sounddevice as sd

        if self._stopped.is_set():
            return
        sd.play(samples, sample_rate, device=self.device)
        deadline = time.monotonic() + len(samples) / max(1, sample_rate) + 2.0
        while time.monotonic() < deadline:
            if self._stopped.wait(0.03):
                sd.stop()
                return
            stream = sd.get_stream()
            if not stream.active:
                break
        sd.wait()

    def play_stream(self, chunks, sample_rate: int) -> None:
        """Groja int16 gabalus, kol jie dar ateina (srautinis įgarsinimas). Kaip play_pcm: stop() nutraukia."""
        import sounddevice as sd

        if self._stopped.is_set():
            return
        step = max(1, sample_rate // 10)  # rašome po 0,1 s, kad stop() suveiktų greitai
        with sd.OutputStream(samplerate=sample_rate, channels=1, dtype="int16", device=self.device) as out:
            for chunk in chunks:
                for i in range(0, len(chunk), step):
                    if self._stopped.is_set():
                        out.abort()
                        return
                    out.write(np.ascontiguousarray(chunk[i:i + step], dtype=np.int16).reshape(-1, 1))

    def stop(self) -> None:
        """Nutraukia grojimą; kol nepaskambinta resume(), naujas garsas negroja."""
        self._stopped.set()

    def resume(self) -> None:
        self._stopped.clear()


def chime(rising: bool = True, sample_rate: int = 24000) -> np.ndarray:
    """Trumpas švelnus dviejų natų signalas: „klausausi“ (kyla) arba „nesupratau“ (krenta)."""
    notes = (880.0, 1320.0) if rising else (660.0, 440.0)
    parts = []
    for freq in notes:
        t = np.arange(int(sample_rate * 0.09)) / sample_rate
        env = np.minimum(1.0, np.minimum(t, t[::-1]) / 0.015)
        parts.append(0.18 * env * np.sin(2 * np.pi * freq * t))
    return (np.concatenate(parts) * 32767).astype(np.int16)
