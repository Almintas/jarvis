"""Kalbos atpažinimas jūsų kompiuteryje su Whisper (faster-whisper). Nemokama, veikia be interneto
(modelis atsisiunčiamas vieną kartą, ~1,6 GB)."""

from __future__ import annotations

import numpy as np

# Užuomina Whisper'iui: kokie žodžiai tikėtini. Padeda teisingai užrašyti „Jarvis“ ir „Raid“.
PROMPT = "Jarvis, paleisk Raid. Atidaryk programą. Kiek dabar valandų?"


class WhisperSTT:
    def __init__(self, model: str = "large-v3-turbo", device: str = "auto", compute_type: str = "int8"):
        from faster_whisper import WhisperModel

        self._model = WhisperModel(model, device=device, compute_type=compute_type)

    def transcribe(self, audio: np.ndarray) -> str:
        """audio: 16 kHz mono int16. Grąžina lietuvišką tekstą (arba tuščią eilutę)."""
        if audio.size == 0:
            return ""
        samples = audio.astype(np.float32) / 32768.0
        segments, _ = self._model.transcribe(
            samples,
            language="lt",
            beam_size=5,
            vad_filter=True,
            initial_prompt=PROMPT,
            condition_on_previous_text=False,
        )
        return clean(" ".join(s.text for s in segments if s.no_speech_prob < 0.6))


def clean(text: str) -> str:
    text = " ".join(text.split()).strip()
    # Whisper kartais „išgirsta“ užuominą, kai nieko nepasakyta
    return "" if text == PROMPT or len(text) < 2 else text
