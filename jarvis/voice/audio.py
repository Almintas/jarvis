"""Mikrofonas, kalbos pabaigos aptikimas ir garso grojimas.

Sunkios bibliotekos (sounddevice, miniaudio) importuojamos tik kai jų reikia,
todėl testai ir serveris veikia ir be jų.
"""

from __future__ import annotations

import queue
from dataclasses import dataclass, field

import numpy as np

SAMPLE_RATE = 16000
FRAME = 1280  # 80 ms – tiek, kiek vienu kartu nori openWakeWord
FRAME_MS = FRAME * 1000 // SAMPLE_RATE


def rms(frame: np.ndarray) -> float:
    if frame.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))


@dataclass
class Endpointer:
    """Nustato, kada žmogus baigė kalbėti, pagal garso stiprumą.

    Triukšmo lygis matuojamas prieš komandą (kol laukiama „Hey Jarvis“),
    kalba laikoma tai, kas bent `ratio` kartų garsiau už triukšmą.
    """

    silence_ms: int = 900
    max_s: float = 12.0
    wait_s: float = 5.0  # kiek laukti, kol žmogus pradės kalbėti
    ratio: float = 3.0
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

    def play_pcm(self, samples: np.ndarray, sample_rate: int) -> None:
        import sounddevice as sd

        sd.play(samples, sample_rate, device=self.device)
        sd.wait()


def chime(rising: bool = True, sample_rate: int = 24000) -> np.ndarray:
    """Trumpas švelnus dviejų natų signalas: „klausausi“ (kyla) arba „nesupratau“ (krenta)."""
    notes = (880.0, 1320.0) if rising else (660.0, 440.0)
    parts = []
    for freq in notes:
        t = np.arange(int(sample_rate * 0.09)) / sample_rate
        env = np.minimum(1.0, np.minimum(t, t[::-1]) / 0.015)
        parts.append(0.18 * env * np.sin(2 * np.pi * freq * t))
    return (np.concatenate(parts) * 32767).astype(np.int16)
