"""Jarvis balsas: Microsoft Edge neuroniniai balsai per edge-tts. Nemokama, be paskyros ir rakto,
bet reikia interneto. Numatytas balsas – lietuviškas vyriškas „Leonas“, šiek tiek lėtesnis ir žemesnis,
kad skambėtų ramiau, kaip liokajus."""

from __future__ import annotations

import re


class EdgeTTS:
    def __init__(self, voice: str = "lt-LT-LeonasNeural", rate: str = "-5%", pitch: str = "-4Hz"):
        self.voice = voice
        self.rate = rate
        self.pitch = pitch

    def synthesize(self, text: str) -> bytes:
        """Grąžina MP3 baitus."""
        import edge_tts

        communicate = edge_tts.Communicate(speakable(text), self.voice, rate=self.rate, pitch=self.pitch)
        return b"".join(c["data"] for c in communicate.stream_sync() if c["type"] == "audio")


def speakable(text: str) -> str:
    """Pašalina tai, ko nereikia skaityti balsu: Markdown žymes, nuorodas, emoji."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # [tekstas](nuoroda) -> tekstas
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF☀-➿]", "", text)
    return " ".join(text.split())
