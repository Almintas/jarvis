"""Kalbos atpažinimas jūsų kompiuteryje su Whisper (faster-whisper). Nemokama, veikia be interneto
(modelis atsisiunčiamas vieną kartą, ~1,6 GB)."""

from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger("jarvis.voice")

SAMPLE_RATE = 16000

# Užuomina Whisper'iui: kokie žodžiai tikėtini. Padeda teisingai užrašyti „Jarvis“ ir „Raid“.
PROMPT = "Jarvis, paleisk Raid. Atidaryk programą. Kiek dabar valandų?"


def _load_whisper(model: str, device: str, compute_type: str):
    from faster_whisper import WhisperModel

    return WhisperModel(model, device=device, compute_type=compute_type)


class WhisperSTT:
    """Whisper modelis. Su device="auto" pirmiausia bandoma NVIDIA vaizdo plokštė, bet jei jai trūksta
    CUDA bibliotekų (pvz. cublas64_12.dll), automatiškai pereinama prie procesoriaus."""

    def __init__(self, model: str = "large-v3-turbo", device: str = "auto", compute_type: str = "int8",
                 loader=_load_whisper):
        self._name, self._compute, self._loader = model, compute_type, loader
        self.device = device
        self._model = loader(model, device, compute_type)
        if device != "cpu":
            try:
                self._run(np.zeros(SAMPLE_RATE // 2, dtype=np.float32))  # bandomasis atpažinimas
            except Exception as exc:  # CUDA bibliotekos paaiškėja tik pirmo atpažinimo metu
                self._fallback_to_cpu(exc)

    def _fallback_to_cpu(self, exc: Exception) -> None:
        log.warning("Whisper per vaizdo plokštę neveikia (%s). Naudoju procesorių.", exc)
        self.device = "cpu"
        self._model = self._loader(self._name, "cpu", self._compute)

    def _run(self, samples: np.ndarray) -> str:
        segments, _ = self._model.transcribe(
            samples,
            language="lt",
            beam_size=5,
            vad_filter=True,
            initial_prompt=PROMPT,
            condition_on_previous_text=False,
        )
        return " ".join(s.text for s in segments if s.no_speech_prob < 0.6)

    def transcribe(self, audio: np.ndarray) -> str:
        """audio: 16 kHz mono int16. Grąžina lietuvišką tekstą (arba tuščią eilutę)."""
        if audio.size == 0:
            return ""
        samples = audio.astype(np.float32) / 32768.0
        try:
            return clean(self._run(samples))
        except Exception as exc:
            if self.device == "cpu":
                raise
            self._fallback_to_cpu(exc)
            return clean(self._run(samples))


def clean(text: str) -> str:
    text = " ".join(text.split()).strip()
    # Whisper kartais „išgirsta“ užuominą, kai nieko nepasakyta
    return "" if text == PROMPT or len(text) < 2 else text
