"""Jarvis balsas per Google Gemini TTS: daug natūralesnis už Edge, valdomas nuotaika (ramus, rafinuotas
britų liokajus) ir moka lietuviškai. Reikia nemokamo AI Studio rakto (GEMINI_API_KEY).

Galima susikurti savo originalų balsą („Voice design“): python -m jarvis.voice --design-voice.
Tai ne aktoriaus klonas – balsas aprašomas žodžiais (amžius, tembras, akcentas, charakteris).
Jei Gemini neatsako (nėra interneto, baigėsi limitas), Jarvis kalba atsarginiu Edge balsu.
"""

from __future__ import annotations

import base64
import io
import logging
import time
import wave
from pathlib import Path

import httpx
import numpy as np

from .tts import CACHE_DIR, EdgeTTS, speakable

log = logging.getLogger("jarvis.voice")

API = "https://generativelanguage.googleapis.com/v1beta"
VOICE_FILE = "gemini_voice.txt"  # data/ aplanke: --design-voice pasirinktas balsas

# Situacinė nuotaika (pastovūs bruožai – amžius, akcentas – nustatomi balso aprašyme, ne čia)
STYLE = ("calm, composed and quietly confident; unhurried with precise, crisp diction and a hint of dry, "
         "understated warmth, like a discreet butler briefing his employer")

# Originalūs personažai balso kūrimui. Jokių aktorių ar tikrų žmonių – tik aprašymas žodžiais.
PERSONAS = {
    "baritonas": ("A refined British man in his late forties with a crisp Received Pronunciation accent. "
                  "Warm, smooth baritone; calm, unhurried and impeccably polite, with a dry, understated wit. "
                  "He sounds like a discreet, highly capable butler who now runs a sophisticated AI system. "
                  "Close-mic studio quality, no background noise."),
    "tenoras": ("A composed British man in his late thirties with a clean, modern Received Pronunciation accent. "
                "Light, clear tenor with precise articulation; efficient, softly spoken and quietly amused. "
                "He sounds like an elegant digital assistant in a high-tech workshop. "
                "Close-mic studio quality, no background noise."),
    "vyresnis": ("A distinguished British gentleman in his early sixties with an old-fashioned Received "
                 "Pronunciation accent. Deep, soft, slightly husky voice; patient, reassuring and gently ironic, "
                 "like a trusted family butler of many years. Close-mic studio quality, no background noise."),
}
DESIGN_LANG = "en-GB"


class GeminiError(RuntimeError):
    pass


def saved_voice(data_dir: Path | None) -> str:
    """Balsas, išsaugotas su --design-voice (arba tuščia)."""
    if data_dir is None:
        return ""
    try:
        return (Path(data_dir) / VOICE_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def save_voice(data_dir: Path, voice: str) -> Path:
    path = Path(data_dir) / VOICE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(voice + "\n", encoding="utf-8")
    return path


def find_audio(obj) -> tuple[bytes, str] | None:
    """Ieško atsakyme base64 garso (laukų išdėstymas API versijose skiriasi): (baitai, mime tipas)."""
    if isinstance(obj, dict):
        mime = str(obj.get("mime_type") or obj.get("mimeType") or "")
        data = obj.get("data")
        if isinstance(data, str) and data and (obj.get("type") == "audio" or mime.startswith("audio")):
            return base64.b64decode(data), mime or "audio/wav"
        for key in ("output_audio", "steps", "outputs", "content", "candidates", "parts", "inlineData",
                    "inline_data", "sample_audio"):
            if key in obj:
                found = find_audio(obj[key])
                if found:
                    return found
        for value in obj.values():
            if isinstance(value, (dict, list)):
                found = find_audio(value)
                if found:
                    return found
    elif isinstance(obj, list):
        for item in reversed(obj):  # paskutinis garso gabalas – galutinis atsakymas
            found = find_audio(item)
            if found:
                return found
    return None


def to_wav(data: bytes, mime: str) -> bytes:
    """Gemini grąžina WAV arba „audio/l16“ (24 kHz mono 16 bit be antraštės) – visada grąžiname WAV."""
    if data[:4] == b"RIFF":
        return data
    rate = 24000
    if "rate=" in mime:
        try:
            rate = int(mime.split("rate=")[1].split(";")[0])
        except ValueError:
            pass
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)
    return buf.getvalue()


def _wav_to_mp3(data: bytes) -> bytes:
    """WAV -> MP3 (mažesnis failas telefonui). Be lameenc grąžina WAV – jį groja ir kompiuteris, ir telefonas."""
    try:
        from .fx import encode_mp3
        with wave.open(io.BytesIO(data)) as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
            return encode_mp3(pcm, w.getframerate())
    except (ImportError, wave.Error, EOFError):
        return data


QUOTA_PAUSE_S = 3 * 3600  # limitas atsinaujina kartą per parą; tikriname retai


def _quota_exhausted(exc: Exception) -> bool:
    text = str(exc)
    return "429" in text or "RESOURCE_EXHAUSTED" in text or "quota" in text.lower()


def _post(http: httpx.Client, key: str, path: str, body: dict) -> dict:
    resp = http.post(f"{API}/{path}", json=body, headers={"x-goog-api-key": key})
    if resp.status_code >= 400:
        try:
            msg = resp.json().get("error", {}).get("message", "")
        except ValueError:
            msg = resp.text[:200]
        raise GeminiError(f"Gemini {resp.status_code}: {msg}")
    return resp.json()


class GeminiTTS(EdgeTTS):
    """Kaip EdgeTTS (talpykla, efektas, warm), tik įgarsina Gemini. Klaidos atveju – atsarginis Edge balsas."""

    def __init__(self, key: str, voice: str = "Charon", model: str = "gemini-3.8-flash-tts", lang: str = "lt",
                 fallback: EdgeTTS | None = None, style: str = STYLE, cache_dir: Path | None = CACHE_DIR,
                 fx: bool = False, apply_fx=None, http: httpx.Client | None = None):
        super().__init__(f"gemini:{model}:{voice}", "", "", cache_dir=cache_dir, fx=fx, apply_fx=apply_fx,
                         fetch=lambda text: b"")
        self._fetch = self._gemini
        self.key = key
        self.gemini_voice = voice
        self.model = model
        self.lang = lang
        self.style = style
        self.fallback = fallback
        # Gemini įgarsina kelias sekundes; ilgiau laukti neverta – tada kalbame atsarginiu balsu
        self._http = http or httpx.Client(timeout=12.0)
        self.clock = time.monotonic
        self._paused_until = 0.0  # išnaudojus nemokamą limitą (10 užklausų per dieną) Gemini nebeklausiame

    def _gemini(self, text: str) -> bytes:
        body = {
            "model": self.model,
            "input": [{"type": "user_input", "content": [{
                "type": "text", "text": text,
                "annotations": [{"type": "speech_metadata", "style": self.style}],
            }]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": self.gemini_voice}]},
        }
        found = find_audio(_post(self._http, self.key, "interactions", body))
        if not found:
            raise GeminiError("Gemini atsakyme nėra garso")
        wav = to_wav(*found)
        return wav if self.fx else _wav_to_mp3(wav)  # efektas pats perkoduoja į MP3

    def synthesize(self, text: str, lang: str | None = None) -> bytes:
        if lang and lang not in ("lt", self.lang) and self.fallback is not None:
            return self.fallback.synthesize(text, lang)  # vertimas – tos kalbos Edge balsu
        if self.fallback is not None and self.clock() < self._paused_until:
            cached = self._cache_path(speakable(text))
            if cached is not None and cached.is_file():
                return cached.read_bytes()  # anksčiau įgarsinta Gemini – groja iš talpyklos
            return self.fallback.synthesize(text)
        try:
            return super().synthesize(text)
        except Exception as exc:
            if self.fallback is None:
                raise
            if _quota_exhausted(exc):
                # Kitaip kiekvienas atsakymas pirma laukdavo Gemini atsisakymo ir tik tada kalbėdavo Edge balsu
                self._paused_until = self.clock() + QUOTA_PAUSE_S
                log.warning("Gemini balso dienos limitas išnaudotas – %d val. kalbu atsarginiu balsu",
                            QUOTA_PAUSE_S // 3600)
            else:
                log.warning("Gemini balsas neatsakė (%s) – kalbu atsarginiu balsu", exc)
            return self.fallback.synthesize(text)


def design_voice(key: str, description: str, name: str, model: str = "gemini-3.8-flash-tts",
                 language_code: str = DESIGN_LANG, http: httpx.Client | None = None) -> tuple[str, bytes]:
    """Sukuria ir išsaugo Gemini projekte naują balsą pagal aprašymą. Grąžina (voice_... id, pavyzdys WAV)."""
    http = http or httpx.Client(timeout=90.0)
    body = {
        "store": True,
        "voice": {
            "model": model,
            "type": "prompted",
            "display_name": name,
            "gender": "male",
            "language_code": language_code,
            "prompted": {"input": description},
        },
    }
    data = _post(http, key, "voices", body)
    voice_id = str(data.get("id") or data.get("name") or "")
    if not voice_id:
        raise GeminiError("Gemini negrąžino balso id")
    found = find_audio(data.get("sample_audio") or data)
    return voice_id, to_wav(*found) if found else b""
