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


def write_wav(audio: np.ndarray) -> bytes:
    """int16 mėginiai -> WAV (16 kHz, mono, 16-bit PCM)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(audio.astype(np.int16).tobytes())
    return buf.getvalue()


def leveled_mp3(data: bytes, level: str) -> bytes:
    """Kaip kompiuterio garsiakalbyje (assistant.level): kiekvienas įrašas suvedamas į tą patį garsumą, šūktelėti
    skiemenys patylinami, o „Minutėlę.“ / „Galvoju.“ (level="thinking") skamba tyliau už atsakymą. Telefonas groja
    MP3 tiesiai, todėl tai daroma čia. Trūksta paketų ar nepavyksta – grąžinamas originalas."""
    try:
        from .assistant import THINKING_GAIN, _decode_mp3, level as level_pcm
        from .fx import encode_mp3

        samples, rate = _decode_mp3(data)
        if samples.size == 0:
            return data
        return encode_mp3(level_pcm(samples, THINKING_GAIN if level == "thinking" else 1.0), rate)
    except Exception:
        return data


class VoiceService:
    """Tingiai sukuria Whisper ir balsą; Whisper kvietimai eina po vieną (modelis vienas)."""

    def __init__(self, stt=None, tts=None, speaker=None):
        self._stt = stt
        self._tts = tts
        self._speaker = speaker
        self._lock = threading.Lock()

    def _settings(self):
        from .settings import load_voice_settings

        return load_voice_settings()

    def _whisper(self):
        if self._stt is None:
            from .stt import WhisperSTT

            vs = self._settings()
            self._stt = WhisperSTT(vs.whisper_model, vs.whisper_device, vs.whisper_compute, beam_size=vs.whisper_beam)
        return self._stt

    def transcribe(self, audio: np.ndarray) -> str:
        with self._lock:
            return self._whisper().transcribe(audio)

    def transcribe_wake(self, audio: np.ndarray) -> str:
        """Telefono frazė, kurioje laukiama „Jarvis“: vardo klausomasi atidžiau (WhisperSTT.transcribe_wake)."""
        with self._lock:
            stt = self._whisper()
            return getattr(stt, "transcribe_wake", stt.transcribe)(audio)

    def second_opinion(self, audio: np.ndarray) -> str | None:
        """Kompiuterio balso klientui: ką girdi įprastas Whisper, jei frazė prasideda „Jarvis“ (kitaip None)."""
        with self._lock:
            check = getattr(self._whisper(), "second_opinion", None)
            return check(audio) if check else None

    def release_second(self) -> None:
        with self._lock:
            if self._stt is not None and hasattr(self._stt, "release_second"):
                self._stt.release_second()

    def transcribe_between(self, audio: np.ndarray, langs: tuple[str, ...]) -> tuple[str, str]:
        """Gyvas vertimas: (tekstas, kalba), kalba – viena iš `langs`."""
        with self._lock:
            return self._whisper().transcribe_between(audio, langs)

    def confirm_wake(self, audio: np.ndarray) -> bool:
        """Antras patikrinimas, kai Whisper išgirdo „Jarvis“: atpažįstama dar kartą be užuominos su
        žodžiu „Jarvis“. Užuomina triukšme ar svetimoje kalboje kartais „pasufleruoja“ vardą, ir
        Jarvis įsijungdavo, kai niekas jo nekvietė. Jei ir be užuominos girdisi panašus žodis – tikras."""
        from .assistant import sounds_like_wake

        with self._lock:
            stt = self._whisper()
            check = getattr(stt, "transcribe_unprompted", None)
            if check is None:
                return True
            return sounds_like_wake(check(audio))

    def is_owner(self, audio: np.ndarray) -> bool:
        """Ar kalba savininkas (jei balsas įrašytas: python -m jarvis.voice --enroll)."""
        if self._speaker is None:
            from .speaker import SpeakerCheck

            vs = self._settings()
            self._speaker = SpeakerCheck(vs.voiceprint, vs.speaker_threshold, vs.speaker_check)
        self._verified = False
        if not self._speaker.active:
            return True
        try:
            ok = self._speaker.is_owner(audio)
            self._verified = ok and getattr(self._speaker, "verified", False)
            return ok
        except ImportError:  # sherpa-onnx neįdiegtas – patikra praleidžiama
            return True

    def owner_verified(self) -> bool:
        """Ar paskutinė [is_owner] frazė tikrai patikrinta pagal įrašytą balsą (ne tik praleista)."""
        return getattr(self, "_verified", False)

    def warm_up(self) -> None:
        """Įkelia Whisper fone paleidus serverį, kad pirmas kvietimas nelauktų modelio."""
        try:
            with self._lock:
                stt = self._whisper()
            if hasattr(stt, "load_second_ear"):
                stt.start_second_ear()
        except Exception as exc:  # be balso paketų serveris veikia ir toliau
            import logging

            logging.getLogger("jarvis.voice").info("Whisper iš anksto neįkeltas: %s", exc)

    def near_owner(self) -> bool:
        """Ar paskutinė atmesta frazė buvo netoli savininko balso ribos (žr. speaker.RESCUE_MARGIN)."""
        return self._speaker is not None and self._speaker.near_owner()

    def close_to_owner(self) -> bool:
        """Ar paskutinė atmesta frazė buvo visai prie ribos (žr. speaker.CLOSE_MARGIN)."""
        return self._speaker is not None and self._speaker.close_to_owner()

    def _voice(self):
        if self._tts is None:
            from .tts import make_tts

            self._tts = make_tts(self._settings())
        return self._tts

    def synthesize(self, text: str, lang: str | None = None, level: str | None = None) -> bytes:
        """`level` – telefonui: „reply“ (atsakymas) ar „thinking“ („Minutėlę.“ – tyliau), suvienodintas garsumas."""
        tts = self._voice()
        mp3 = tts.synthesize(text, lang) if lang else tts.synthesize(text)
        return leveled_mp3(mp3, level) if level else mp3

    def phone_voice(self) -> dict:
        """Kompiuterio Gemini balso nustatymai telefonui: be kompiuterio jis kalba tuo pačiu balsu
        (tas pats raktas, balsas, modelis, stilius ir efektas). Edge balsu kalbant – tik {"engine": "edge"}."""
        tts = self._voice()
        key = getattr(tts, "key", "")
        voice = getattr(tts, "gemini_voice", "")
        if not key or not voice:
            return {"engine": "edge"}
        return {
            "engine": "gemini",
            "key": key,
            "voice": voice,
            "model": getattr(tts, "model", ""),
            "style": getattr(tts, "style", ""),
            "fx": bool(getattr(tts, "fx", False)),
            "id": str(getattr(tts, "voice_id", "")),
        }

    def voice_id(self) -> str:
        """Kuo kalba Jarvis (balsas, tempas, efektas) – telefonas pagal tai atnaujina savo talpyklą."""
        return str(getattr(self._voice(), "voice_id", ""))
