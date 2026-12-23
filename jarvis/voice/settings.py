"""Balso kliento nustatymai iš .env. Viskas nemokama: Whisper, Edge balsas, openWakeWord."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from ..config import ROOT, ConfigError
from ..voices import UnknownVoice, current_voice


@dataclass(frozen=True)
class VoiceSettings:
    whisper_model: str
    whisper_device: str
    whisper_compute: str
    whisper_beam: int
    tts_voice: str
    tts_rate: str
    tts_pitch: str
    tts_fx: bool
    wake_mode: str
    wake_model: str
    wake_threshold: float
    silence_ms: int
    max_record_s: float
    input_device: str | None
    output_device: str | None
    followup_s: float = 6.0
    speaker_check: bool = True
    speaker_threshold: float = 0.45
    voiceprint: Path | None = None
    tts_engine: str = "edge"  # edge | gemini
    tts_lang: str = "lt"
    gemini_key: str = ""
    gemini_voice: str = ""
    gemini_model: str = "gemini-3.8-flash-tts"
    barge_in: bool = True


def _float(name: str, default: str) -> float:
    raw = os.environ.get(name, default).strip()
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} turi būti skaičius, o ne „{raw}“.") from exc


def _device(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def load_voice_settings(env_file=None) -> VoiceSettings:
    load_dotenv(env_file or ROOT / ".env")

    threshold = _float("JARVIS_WAKE_THRESHOLD", "0.5")
    if not 0 < threshold < 1:
        raise ConfigError("JARVIS_WAKE_THRESHOLD turi būti tarp 0 ir 1 (pvz. 0.5).")
    # 1,4 s: lėtai kalbant su pauzėmis („ee…“) Jarvis nebenutraukia sakinio per anksti
    silence_ms = int(_float("JARVIS_SILENCE_MS", "900"))
    if silence_ms < 200:
        raise ConfigError("JARVIS_SILENCE_MS turi būti bent 200.")

    wake_mode = os.environ.get("JARVIS_WAKE", "auto").strip().lower()
    if wake_mode not in ("auto", "name", "hey"):
        raise ConfigError("JARVIS_WAKE turi būti auto, name (žodis „Jarvis“) arba hey („Hey Jarvis“).")

    followup_s = _float("JARVIS_FOLLOWUP_S", "6")
    if not 0 <= followup_s <= 30:
        raise ConfigError("JARVIS_FOLLOWUP_S turi būti nuo 0 (išjungta) iki 30 sekundžių.")
    speaker_threshold = _float("JARVIS_SPEAKER_THRESHOLD", "0.45")
    if not 0 < speaker_threshold < 1:
        raise ConfigError("JARVIS_SPEAKER_THRESHOLD turi būti tarp 0 ir 1 (pvz. 0.45).")
    data_dir = Path(os.environ.get("JARVIS_DATA_DIR", "data").strip() or "data")
    if not data_dir.is_absolute():
        data_dir = ROOT / data_dir
    # JARVIS_VOICE (leonas / ryan / thomas) – paruošti balsai; jei nenustatyta, galioja JARVIS_TTS_*
    try:
        preset = current_voice()
    except UnknownVoice as exc:
        raise ConfigError(str(exc)) from exc
    fx = os.environ.get("JARVIS_VOICE_FX", "jarvis").strip().lower()
    if fx not in ("jarvis", "none"):
        raise ConfigError("JARVIS_VOICE_FX turi būti jarvis (efektai) arba none (be efektų).")

    engine = preset.engine if preset else "edge"
    gemini_key = (os.environ.get("GEMINI_API_KEY", "") or os.environ.get("JARVIS_GEMINI_KEY", "")).strip()
    if engine == "gemini" and not gemini_key:
        raise ConfigError(f"JARVIS_VOICE={preset.key} reikia Gemini rakto: aistudio.google.com/apikey → "
                          ".env GEMINI_API_KEY=...")
    from .gemini_tts import resolve_model, saved_voice
    from .stt import resolve_model as resolve_whisper

    return VoiceSettings(
        # auto: lietuviškas modelis (models/whisper-lt), jei įkeltas; kitaip large-v3-turbo
        whisper_model=resolve_whisper(os.environ.get("JARVIS_WHISPER_MODEL", "auto").strip()),
        whisper_device=os.environ.get("JARVIS_WHISPER_DEVICE", "auto").strip(),
        whisper_compute=os.environ.get("JARVIS_WHISPER_COMPUTE", "int8").strip(),
        whisper_beam=max(1, int(_float("JARVIS_WHISPER_BEAM", "5"))),
        tts_voice=preset.edge if preset else os.environ.get("JARVIS_TTS_VOICE", "lt-LT-LeonasNeural").strip(),
        tts_rate=preset.rate if preset else os.environ.get("JARVIS_TTS_RATE", "-5%").strip(),
        tts_pitch=preset.pitch if preset else os.environ.get("JARVIS_TTS_PITCH", "-4Hz").strip(),
        tts_fx=fx == "jarvis",
        wake_mode=wake_mode,
        wake_model=os.environ.get("JARVIS_WAKE_MODEL", "hey_jarvis").strip(),
        wake_threshold=threshold,
        silence_ms=silence_ms,
        max_record_s=_float("JARVIS_MAX_RECORD_S", "12"),
        input_device=_device("JARVIS_MIC_DEVICE"),
        output_device=_device("JARVIS_SPEAKER_DEVICE"),
        followup_s=followup_s,
        # Kol Jarvis kalba, jį galima pertraukti „Jarvis, …“ (0 – išjungti)
        barge_in=os.environ.get("JARVIS_BARGE_IN", "1").strip().lower() not in ("0", "false", "no", "ne", "off"),
        speaker_check=os.environ.get("JARVIS_SPEAKER_CHECK", "1").strip().lower() not in ("0", "false", "no", "ne", "off"),
        speaker_threshold=speaker_threshold,
        voiceprint=data_dir / "voiceprint.npy",
        tts_engine=engine,
        tts_lang=preset.lang if preset else "lt",
        gemini_key=gemini_key,
        # savas (--design-voice) balsas, arba vienas iš paruoštų Gemini balsų (pvz. Charon, Algieba)
        gemini_voice=os.environ.get("JARVIS_GEMINI_VOICE", "").strip() or saved_voice(data_dir) or "Charon",
        # flash (numatytas) | lite | pro | pilnas modelio vardas
        gemini_model=resolve_model(os.environ.get("JARVIS_GEMINI_TTS_MODEL", "")),
    )
