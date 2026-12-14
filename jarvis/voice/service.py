"""Balsas serveryje: telefonas (ar kitas klientas) siunčia įrašą, serveris atpažįsta ir atsako.

Whisper ir balsas kraunami tik pirmą kartą prireikus, kad serveris be balso paketų veiktų kaip anksčiau.
"""

from __future__ import annotations

import io
import threading
import wave

import numpy as np

from .audio import SAMPLE_RATE

MAX_WAV_BYTES = 4 * 1024 * 1024  # ~2 min. 16 kHz mono 16-bit


class BadAudio(ValueError):
    pass


def read_wav(data: bytes) -> np.ndarray:
    """WAV (16 kHz, mono, 16-bit PCM) -> int16 mėginiai."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            if w.getframerate() != SAMPLE_RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise BadAudio(
                    f"Reikia WAV 16 kHz, mono, 16-bit; gauta {w.getframerate()} Hz, "
                    f"{w.getnchannels()} kan., {w.getsampwidth() * 8}-bit"
                )
            return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    except (wave.Error, EOFError) as exc:
        raise BadAudio(f"Netinkamas WAV failas: {exc}") from exc


class VoiceService:
    """Tingiai sukuria Whisper ir balsą; Whisper kvietimai eina po vieną (modelis vienas)."""

    def __init__(self, stt=None, tts=None):
        self._stt = stt
        self._tts = tts
        self._lock = threading.Lock()

    def _settings(self):
        from .settings import load_voice_settings

        return load_voice_settings()

    def transcribe(self, audio: np.ndarray) -> str:
        with self._lock:
            if self._stt is None:
                from .stt import WhisperSTT

                vs = self._settings()
                self._stt = WhisperSTT(vs.whisper_model, vs.whisper_device, vs.whisper_compute, beam_size=vs.whisper_beam)
            return self._stt.transcribe(audio)

    def synthesize(self, text: str) -> bytes:
        if self._tts is None:
            from .tts import EdgeTTS

            vs = self._settings()
            self._tts = EdgeTTS(vs.tts_voice, vs.tts_rate, vs.tts_pitch, fx=vs.tts_fx)
        return self._tts.synthesize(text)
