"""Jarvis balsas: Microsoft Edge neuroniniai balsai per edge-tts. Nemokama, be paskyros ir rakto,
bet reikia interneto. Numatytas balsas – lietuviškas vyriškas „Leonas“, šiek tiek lėtesnis ir žemesnis,
kad skambėtų ramiau, kaip liokajus."""

from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path

from ..config import ROOT

log = logging.getLogger("jarvis.voice")

CACHE_DIR = ROOT / "cache" / "tts"
CACHE_MAX_CHARS = 200  # trumpi, dažnai kartojami atsakymai („Paleidžiu Raid.“)


class EdgeTTS:
    """Įgarsinimas užtrunka ~2–3 s, todėl trumpi atsakymai išsaugomi diske ir kitą kartą grojami iškart."""

    def __init__(self, voice: str = "lt-LT-LeonasNeural", rate: str = "-5%", pitch: str = "-4Hz",
                 cache_dir: Path | None = CACHE_DIR, fetch=None, fx: bool = False, apply_fx=None):
        self.voice = voice
        self.rate = rate
        self.pitch = pitch
        self.fx = fx
        if apply_fx is None:
            from .fx import mp3_with_fx as apply_fx
        self._apply_fx = apply_fx
        self.cache_dir = cache_dir
        self._fetch = fetch or self._edge

    def _edge(self, text: str) -> bytes:
        import edge_tts

        communicate = edge_tts.Communicate(text, self.voice, rate=self.rate, pitch=self.pitch)
        return b"".join(c["data"] for c in communicate.stream_sync() if c["type"] == "audio")

    def _cache_path(self, text: str) -> Path | None:
        if self.cache_dir is None or len(text) > CACHE_MAX_CHARS:
            return None
        key = hashlib.sha256(f"{self.voice}|{self.rate}|{self.pitch}|fx={self.fx}|{text}".encode()).hexdigest()[:32]
        return self.cache_dir / f"{key}.mp3"

    def synthesize(self, text: str) -> bytes:
        """Grąžina MP3 baitus."""
        text = speakable(text)
        path = self._cache_path(text)
        if path is not None and path.is_file():
            return path.read_bytes()
        data = self._fetch(text)
        if data and self.fx:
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

    def warm(self, phrases) -> None:
        """Iš anksto įgarsina dažnas frazes (klaidos nutylimos – pvz. nėra interneto)."""
        for phrase in phrases:
            try:
                self.synthesize(phrase)
            except Exception as exc:
                log.warning("Nepavyko iš anksto įgarsinti „%s“: %s", phrase, exc)
                return


def speakable(text: str) -> str:
    """Pašalina tai, ko nereikia skaityti balsu: Markdown žymes, nuorodas, emoji."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # [tekstas](nuoroda) -> tekstas
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF☀-➿]", "", text)
    return " ".join(text.split())
