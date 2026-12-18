"""Jarvis balsas per Google Gemini TTS: daug natūralesnis už Edge, valdomas nuotaika (ramus, rafinuotas
liokajus) ir moka lietuviškai. Reikia AI Studio rakto (GEMINI_API_KEY). Tier 1 turi dienos limitą
(po 100 užklausų per dieną kiekvienam modeliui); jį pasiekus tas pats balsas įgarsinamas kitu modeliu
(flash -> lite -> 3.1 flash -> 2.5 pro), tik tada Edge.

Modelis (JARVIS_GEMINI_TTS_MODEL): flash (numatytas, greitas), lite (pigiausias), pro (lėtesnis) arba
pilnas modelio vardas. Palyginti ausimi: python -m jarvis.voice --compare-tts.

Galima susikurti savo originalų balsą („Voice design“): python -m jarvis.voice --design-voice.
Tai ne aktoriaus klonas – balsas aprašomas žodžiais (amžius, tembras, akcentas, charakteris).
Jei Gemini neatsako (nėra interneto, baigėsi limitas), Jarvis kalba atsarginiu Edge balsu.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import time
import wave
from pathlib import Path
from typing import Iterator

import httpx
import numpy as np

from .tts import CACHE_DIR, EdgeTTS

log = logging.getLogger("jarvis.voice")

API = "https://generativelanguage.googleapis.com/v1beta"
VOICE_FILE = "gemini_voice.txt"  # data/ aplanke: --design-voice pasirinktas balsas

# Situacinė nuotaika (pastovūs bruožai – amžius, akcentas – nustatomi balso aprašyme, ne čia)
STYLE = ("calm, composed and quietly confident; unhurried with precise, crisp diction and a hint of dry, "
         "understated warmth, like a discreet butler briefing his employer")
# Lietuviškai: ta pati nuotaika, bet tarimas – gimtakalbio lietuvio, be angliško akcento
STYLE_LT = ("Speak fluent, native Lithuanian (lt-LT) exactly like a born Lithuanian radio announcer from Vilnius: "
            "correct Lithuanian word stress and vowel length, clear soft and hard consonants, a lightly rolled r, "
            "pure Lithuanian vowels (no English diphthongs, no aspirated p/t/k, no English r) and natural "
            "Lithuanian sentence melody. Absolutely no English or other foreign accent. Read numbers, dates and "
            "units the Lithuanian way. Mood: " + STYLE)
STYLES = {"lt": STYLE_LT}
STYLE_VERSION = 2
LANG_CODES = {"lt": "lt-LT", "en": "en-GB"}
STREAM_RATE = 24000  # Gemini srautas: audio/l16, 24 kHz mono

# Trumpi vardai .env nustatymui; „pro“ – tik senesnės kartos (2.5), naujesnio Pro TTS dar nėra
MODELS = {
    "flash": "gemini-3.8-flash-tts",
    "lite": "gemini-3.8-flash-lite-tts",
    "pro": "gemini-2.5-pro-preview-tts",
}
DEFAULT_MODEL = MODELS["flash"]


def resolve_model(name: str) -> str:
    name = (name or "").strip()
    return MODELS.get(name.lower(), name) or DEFAULT_MODEL


def style_for(lang: str) -> str:
    return STYLES.get(lang, STYLE)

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


# 429: per daug užklausų per minutę arba baigėsi mokėjimo kreditas. Kurį laiką kalbame atsarginiu balsu,
# kad kiekvienas atsakymas nelauktų Gemini atsisakymo, ir netrukus bandome vėl.
QUOTA_PAUSE_S = 10 * 60
PAUSE_FILE = "gemini_pause.json"  # cache/tts/: iki kada kuris modelis ilsisi (išlieka po perkrovimo)
PERSIST_MIN_S = 15 * 60  # išsaugomos tik ilgos (dienos limito) pauzės


# Kai baigiasi vieno modelio limitas, tas pats balsas (pvz. Charon) įgarsinamas kitu modeliu: kiekvienas
# modelis turi atskirą limitą (Tier 1: po 100 per dieną, Pro – 50), o balsas skamba taip pat (ne kaip Edge)
SPARE_ORDER = (MODELS["flash"], MODELS["lite"], "gemini-3.1-flash-tts-preview", MODELS["pro"])


def model_chain(model: str) -> list[str]:
    """Pirma pasirinktas modelis, tada kiti atsarginiai ta pačia tvarka."""
    return [model] + [m for m in SPARE_ORDER if m != model]


def retry_after_s(exc: Exception) -> int:
    """„Please retry in 12h41m54s“ / „retry in 32s“ -> sekundės (0, jei nenurodyta)."""
    import re

    m = re.search(r"retry in ((?:\d+h)?(?:\d+m)?(?:[\d.]+s)?)", str(exc))
    if not m or not m.group(1):
        return 0
    parts = dict((unit, float(num)) for num, unit in re.findall(r"([\d.]+)([hms])", m.group(1)))
    return int(parts.get("h", 0) * 3600 + parts.get("m", 0) * 60 + parts.get("s", 0))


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

    def __init__(self, key: str, voice: str = "Charon", model: str = DEFAULT_MODEL, lang: str = "lt",
                 fallback: EdgeTTS | None = None, style: str | None = None, cache_dir: Path | None = CACHE_DIR,
                 fx: bool = False, apply_fx=None, http: httpx.Client | None = None):
        super().__init__(f"gemini:{model}:{voice}", "", "", cache_dir=cache_dir, fx=fx, apply_fx=apply_fx,
                         fetch=lambda text: b"")
        self._fetch = self._gemini
        self.key = key
        self.gemini_voice = voice
        self.model = model = resolve_model(model)
        # stiliaus versija – pakeitus tarimo instrukciją seni įrašai talpykloje ir telefone perkuriami
        self.voice = f"gemini:{model}:{voice}:s{STYLE_VERSION}"
        self.lang = lang
        self.style = style if style is not None else style_for(lang)
        self.respell = lang == "lt"
        self.fallback = fallback
        # Gemini įgarsina kelias sekundes (Pro – ilgiau); dar ilgiau laukti neverta – tada atsarginis balsas
        self._http = http or httpx.Client(timeout=25.0 if self.legacy else 12.0)
        self.clock = time.monotonic
        self._paused_until = 0.0  # gavus 429 kurį laiką Gemini nebeklausiame
        # Dienos limitas galioja ir po Jarvio perkrovimo (atnaujinimai jį perkrauna kelis kartus per vakarą):
        # pauzė išsaugoma diske, kad po kiekvieno paleidimo nereikėtų vėl laukti Gemini atsisakymo
        self.wall = time.time
        self._pause_file = Path(cache_dir) / PAUSE_FILE if cache_dir is not None else None
        self._wall_until = float(self._read_pauses().get(self.model, 0.0))

    @property
    def legacy(self) -> bool:
        """2.5 kartos modeliai (pvz. Pro) nepalaiko interactions – jiems senasis generateContent."""
        return self.model.startswith(("gemini-2", "gemini-3.1"))

    def _gemini(self, text: str) -> bytes:
        wav = to_wav(*self._request(text))
        return wav if self.fx else _wav_to_mp3(wav)  # efektas pats perkoduoja į MP3

    def _request(self, text: str) -> tuple[bytes, str]:
        lang_code = LANG_CODES.get(self.lang)
        if self.legacy:
            speech = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.gemini_voice}}}
            if lang_code:
                speech["languageCode"] = lang_code
            body = {
                # senesni modeliai stilių supranta tik iš paties teksto; dvitaškis atskiria, ką ištarti
                "contents": [{"parts": [{"text": f"{self.style}\n\nSay exactly this text and nothing else:\n{text}"}]}],
                "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": speech},
            }
            found = find_audio(_post(self._http, self.key, f"models/{self.model}:generateContent", body))
            if not found:
                raise GeminiError("Gemini atsakyme nėra garso")
            return found
        found = find_audio(_post(self._http, self.key, "interactions", self._interactions_body(text)))
        if not found:
            raise GeminiError("Gemini atsakyme nėra garso")
        return found

    def _interactions_body(self, text: str) -> dict:
        speaker = {"voice": self.gemini_voice}
        lang_code = LANG_CODES.get(self.lang)
        if lang_code:
            speaker["language"] = lang_code
        return {
            "model": self.model,
            "input": [{"type": "user_input", "content": [{
                "type": "text", "text": text,
                "annotations": [{"type": "speech_metadata", "style": self.style}],
            }]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [speaker]},
        }

    # ---- srautinis įgarsinimas ----
    # Visas sakinys Gemini įgarsinamas per ~4–5 s, o srautu pirmas garsas ateina jau po ~2 s ir likęs –
    # greičiau, nei groja. Todėl atsakymas pradedamas groti, kol Gemini dar baigia jį įgarsinti.
    def can_stream(self, text: str, lang: str | None = None) -> bool:
        """Ar šį tekstą verta įgarsinti srautu: naujas (ne talpykloje), lietuviškas, Gemini neilsi."""
        if self.legacy or (lang and lang not in ("lt", self.lang)) or self.paused:
            return False
        return self.cached(text) is None

    def stream(self, text: str) -> Iterator[np.ndarray]:
        """Įgarsina srautu: grąžina int16 mono STREAM_RATE Hz gabalus, kai tik jie ateina. Klaida prieš pirmą
        gabalą – GeminiError (tada kviečiama įprasta synthesize() su atsarginiais balsais). Pabaigoje visas
        įrašas išsaugomas talpykloje, kaip ir synthesize()."""
        prepared = self.prepare(text)
        body = dict(self._interactions_body(prepared), stream=True)
        pieces: list[np.ndarray] = []
        leftover = b""
        with self._http.stream("POST", f"{API}/interactions?alt=sse", json=body,
                               headers={"x-goog-api-key": self.key}) as resp:
            if resp.status_code >= 400:
                resp.read()
                try:
                    msg = resp.json().get("error", {}).get("message", "")
                except ValueError:
                    msg = resp.text[:200]
                raise GeminiError(f"Gemini {resp.status_code}: {msg}")
            for line in resp.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if not payload or payload == "[DONE]":
                    continue
                try:
                    found = find_audio(json.loads(payload))
                except ValueError:
                    continue
                if not found:
                    continue
                raw = leftover + found[0]
                cut = len(raw) - len(raw) % 2  # l16 gabalas gali baigtis per pusę mėginio
                leftover = raw[cut:]
                if cut:
                    chunk = np.frombuffer(raw[:cut], dtype="<i2").astype(np.int16)
                    pieces.append(chunk)
                    yield chunk
        if not pieces:
            raise GeminiError("Gemini atsakyme nėra garso")
        self._save_streamed(prepared, np.concatenate(pieces))

    def _save_streamed(self, prepared: str, pcm: np.ndarray) -> None:
        path = self._cache_path(prepared)
        if path is None:
            return
        try:
            from .fx import encode_mp3, jarvis_fx

            data = encode_mp3(jarvis_fx(pcm, STREAM_RATE) if self.fx else pcm, STREAM_RATE)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except Exception as exc:  # talpykla – tik pagreitis, ne būtinybė
            log.warning("Nepavyko išsaugoti balso talpykloje: %s", exc)

    @property
    def paused(self) -> bool:
        return self.clock() < self._paused_until or self.wall() < self._wall_until

    def _read_pauses(self) -> dict:
        if self._pause_file is None:
            return {}
        try:
            data = json.loads(self._pause_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_pause(self, seconds: float) -> None:
        if self._pause_file is None or seconds < PERSIST_MIN_S:
            return  # trumpa (per minutę) pauzė po perkrovimo nebeaktuali
        self._wall_until = self.wall() + seconds
        data = {m: t for m, t in self._read_pauses().items() if isinstance(t, (int, float)) and t > self.wall()}
        data[self.model] = self._wall_until
        try:
            self._pause_file.parent.mkdir(parents=True, exist_ok=True)
            self._pause_file.write_text(json.dumps(data), encoding="utf-8")
        except OSError as exc:
            log.warning("Nepavyko išsaugoti Gemini pauzės: %s", exc)

    def cached(self, text: str) -> bytes | None:
        """Įrašas talpykloje, įgarsintas tuo pačiu balsu bet kuriuo modeliu (flash, lite, 3.1, pro): kai vieno
        modelio limitas baigiasi, kitas modelis nebeįgarsina iš naujo to, kas jau yra, ir atvirkščiai."""
        text = self.prepare(text)
        for model in model_chain(self.model):
            path = self._cache_path(text, f"gemini:{model}:{self.gemini_voice}:s{STYLE_VERSION}")
            if path is not None and path.is_file():
                try:
                    return path.read_bytes()
                except OSError:
                    continue
        return None

    def own_cached(self, text: str) -> bytes | None:
        """Įrašas, įgarsintas būtent šiuo (pagrindiniu) modeliu."""
        path = self._cache_path(self.prepare(text))
        if path is not None and path.is_file():
            try:
                return path.read_bytes()
            except OSError:
                return None
        return None

    # Dažnos frazės („Galvoju.“) iš anksto įgarsinamos pagrindiniu modeliu. Jei kol buvo pasiektas dienos limitas
    # jos buvo įgarsintos atsarginiu (lite) modeliu, toks įrašas skamba kitaip (garsiau, su kitu akcentu) –
    # todėl warm jį perįgarsina pagrindiniu, o iki tol groja esamas.
    def warm_cached(self, phrase: str) -> bytes | None:
        return self.own_cached(phrase)

    def warm_one(self, phrase: str) -> None:
        self.synthesize(phrase, fresh=True)

    def synthesize(self, text: str, lang: str | None = None, fresh: bool = False) -> bytes:
        if lang and lang not in ("lt", self.lang) and self.fallback is not None:
            return self.fallback.synthesize(text, lang)  # vertimas – tos kalbos Edge balsu
        cached = self.own_cached(text) if fresh else self.cached(text)
        if cached is not None:
            return cached  # jau įgarsinta tuo pačiu balsu (bet kuriuo modeliu) – nauja užklausa nereikalinga
        if self.fallback is not None and self.paused:
            return self.fallback.synthesize(text)
        try:
            return super().synthesize(text)
        except Exception as exc:
            if self.fallback is None:
                raise
            if _quota_exhausted(exc):
                # Kitaip kiekvienas atsakymas pirma laukdavo Gemini atsisakymo ir tik tada kalbėdavo atsarginiu.
                # Dienos limitas („retry in 12h41m“) – laukiame tiek, kiek sako Gemini.
                # „retry in 32s“ (per minutę) – trumpai; „retry in 12h41m“ (per dieną) – ilgai
                pause = retry_after_s(exc) or QUOTA_PAUSE_S
                self._paused_until = self.clock() + pause
                self._save_pause(pause)
                spare = isinstance(self.fallback, GeminiTTS)
                log.warning("Gemini balsas (%s) atsisakė (%s) – %d s kalbu %s", self.model, exc, pause,
                            f"tuo pačiu balsu per {self.fallback.model}" if spare else "atsarginiu balsu")
            else:
                log.warning("Gemini balsas neatsakė (%s) – kalbu atsarginiu balsu", exc)
            return self.fallback.synthesize(text)


def design_voice(key: str, description: str, name: str, model: str = DEFAULT_MODEL,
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
