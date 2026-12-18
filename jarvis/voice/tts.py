"""Jarvis balsas: Microsoft Edge neuroniniai balsai per edge-tts. Nemokama, be paskyros ir rakto,
bet reikia interneto. Numatytas balsas – lietuviškas vyriškas „Leonas“, šiek tiek lėtesnis ir žemesnis,
kad skambėtų ramiau, kaip liokajus."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections import Counter
from pathlib import Path

from ..config import ROOT

log = logging.getLogger("jarvis.voice")

CACHE_DIR = ROOT / "cache" / "tts"
CACHE_MAX_CHARS = 200
# Padidinti pakeitus efektą (fx.py): seni įrašai kompiuteryje ir telefone tada perkuriami
FX_VERSION = 2  # trumpi, dažnai kartojami atsakymai („Paleidžiu Raid.“)


class EdgeTTS:
    """Įgarsinimas užtrunka ~2–3 s, todėl trumpi atsakymai išsaugomi diske ir kitą kartą grojami iškart."""

    def __init__(self, voice: str = "lt-LT-LeonasNeural", rate: str = "-5%", pitch: str = "-4Hz",
                 cache_dir: Path | None = CACHE_DIR, fetch=None, fx: bool = False, apply_fx=None):
        self.voice = voice
        self.rate = rate
        self.pitch = pitch
        if apply_fx is None:
            from .fx import fx_available
            from .fx import mp3_with_fx as apply_fx

            # be lameenc efekto nėra: talpykla ir telefonas turi žinoti, kad balsas švarus
            fx = fx and fx_available()
        self.fx = fx
        self._apply_fx = apply_fx
        self.cache_dir = cache_dir
        self._fetch = fetch or self._edge
        # tarimo žodynas (pronunciation.py) – tik lietuviškam balsui
        self.respell = voice.startswith("lt-")

    @property
    def voice_id(self) -> str:
        """Balso „parašas“: pasikeitus balsui ar efektui, klientai išmeta senus įrašus."""
        return f"{self.voice}|{self.rate}|{self.pitch}|fx={self.fx}|v{FX_VERSION}"

    def _edge(self, text: str, voice: str | None = None) -> bytes:
        import edge_tts

        if voice and voice != self.voice:  # vertimas – kitos kalbos balsu, įprastu tempu
            communicate = edge_tts.Communicate(text, voice)
        else:
            communicate = edge_tts.Communicate(text, self.voice, rate=self.rate, pitch=self.pitch)
        return b"".join(c["data"] for c in communicate.stream_sync() if c["type"] == "audio")

    def _cache_path(self, text: str, voice: str | None = None) -> Path | None:
        if self.cache_dir is None or len(text) > CACHE_MAX_CHARS:
            return None
        voice = voice or self.voice
        key = hashlib.sha256(f"{voice}|{self.rate}|{self.pitch}|fx={self.fx}|v{FX_VERSION}|{text}".encode()).hexdigest()[:32]
        return self.cache_dir / f"{key}.mp3"

    def synthesize(self, text: str, lang: str | None = None) -> bytes:
        """Grąžina MP3 baitus. `lang` – kitos kalbos tekstas (vertimas) ištariamas tos kalbos balsu."""
        from ..translate import voice_for

        voice = voice_for(lang) if lang and lang != "lt" else None
        text = self.prepare(text, translated=bool(voice))
        path = self._cache_path(text, voice)
        if path is not None and path.is_file():
            return path.read_bytes()
        data = self._fetch(text, voice) if voice else self._fetch(text)
        if data and self.fx and not voice:  # vertimas – švarus kitos kalbos balsas, be Jarvio efekto
            try:
                data = self._apply_fx(data)
            except Exception as exc:  # efektas neturi sugadinti atsakymo
                log.warning("Nepavyko pritaikyti balso efekto: %s", exc)
        if path is not None and data:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            except OSError as exc:
                log.warning("Nepavyko išsaugoti balso talpykloje: %s", exc)
        return data

    def prepare(self, text: str, translated: bool = False) -> str:
        """Tekstas, kurį balsas iš tikrųjų ištars (ir pagal kurį įsimenamas įrašas)."""
        text = speakable(text)
        if self.respell and not translated:
            from .pronunciation import respell

            text = respell(text)
        return text

    def cached(self, text: str) -> bytes | None:
        """Jau įgarsintas įrašas talpykloje (arba None)."""
        path = self._cache_path(self.prepare(text))
        if path is not None and path.is_file():
            try:
                return path.read_bytes()
            except OSError:
                return None
        return None

    @property
    def paused(self) -> bool:
        """Ar balsas šiuo metu laikinai nenaudojamas (Gemini limitas). Edge – niekada."""
        return False

    def warm_cached(self, phrase: str) -> bytes | None:
        """Ar frazė jau paruošta (warm jos nebeįgarsina)."""
        return self.cached(phrase)

    def warm_one(self, phrase: str) -> None:
        self.synthesize(phrase)

    def warm(self, phrases, pause_s: float = 0.0, sleep=time.sleep, limit: int | None = None) -> int:
        """Iš anksto įgarsina dažnas frazes (klaidos nutylimos – pvz. nėra interneto). Jau įgarsintos
        praleidžiamos; po kiekvienos naujos – `pause_s` pertrauka (Gemini leidžia ~10 užklausų per minutę).
        `limit` – daugiausia naujų frazių per kartą (Gemini dienos limitas lieka tikriems atsakymams).
        Pasiekus limitą (paused) ruošimas sustoja. Grąžina, kiek frazių įgarsinta naujai."""
        made = 0
        for phrase in dict.fromkeys(phrases):
            if limit is not None and made >= limit:
                break
            if self.warm_cached(phrase) is not None:
                continue
            if self.paused:
                break
            try:
                self.warm_one(phrase)
            except Exception as exc:
                log.warning("Nepavyko iš anksto įgarsinti „%s“: %s", phrase, exc)
                return made
            made += 1
            if pause_s:
                sleep(pause_s)
        return made


def frequent_replies(log_file: Path | None, min_count: int = 2, limit: int = 60) -> list[str]:
    """Atsakymai, kuriuos Jarvis jau sakė bent `min_count` kartus (iš logs/actions.jsonl): juos verta
    įgarsinti iš anksto, kad kitą kartą skambėtų iškart, tuo pačiu balsu."""
    if not log_file:
        return []
    counts: Counter[str] = Counter()
    try:
        with open(log_file, encoding="utf-8") as f:
            for line in f:
                if '"reply"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                text = str(entry.get("reply", "")).strip()
                if entry.get("event") == "reply" and text and len(text) <= CACHE_MAX_CHARS:
                    counts[text] += 1
    except OSError:
        return []
    return [t for t, n in counts.most_common(limit) if n >= min_count]


def speakable(text: str) -> str:
    """Pašalina tai, ko nereikia skaityti balsu: Markdown žymes, nuorodas, emoji."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # [tekstas](nuoroda) -> tekstas
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF☀-➿]", "", text)
    return " ".join(text.split())


def make_tts(vs) -> EdgeTTS:
    """Balsas pagal nustatymus: Edge, arba Gemini su atsarginiu Edge balsu."""
    edge = EdgeTTS(vs.tts_voice, vs.tts_rate, vs.tts_pitch, fx=vs.tts_fx)
    if getattr(vs, "tts_engine", "edge") != "gemini":
        return edge
    from .gemini_tts import GeminiTTS

    from .gemini_tts import model_chain

    # Baigus modelio limitą – tas pats balsas per kitą Gemini modelį (flash -> lite -> 3.1 -> pro), tik tada Edge
    tts: EdgeTTS = edge
    for model in reversed(model_chain(vs.gemini_model)):
        tts = GeminiTTS(vs.gemini_key, vs.gemini_voice, model, vs.tts_lang, fallback=tts, fx=vs.tts_fx)
    return tts
