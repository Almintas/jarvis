"""Pažadinimo žodis „Hey Jarvis“ su openWakeWord. Veikia jūsų kompiuteryje, nemokamai, be interneto.

openWakeWord paruoštas modelis išmokytas frazei „Hey Jarvis“ (angliškai). Dažnai suveikia ir vien
nuo „Jarvis“; jei per retai, sumažinkite JARVIS_WAKE_THRESHOLD (pvz. 0.35), jei per dažnai – padidinkite.
Modelio licencija CC BY-NC-SA 4.0: tinka asmeniniam, nekomerciniam naudojimui.
"""

from __future__ import annotations

import numpy as np


class WakeWord:
    def __init__(self, model: str = "hey_jarvis", threshold: float = 0.5):
        import openwakeword
        from openwakeword.model import Model
        from openwakeword.utils import download_models

        if model in openwakeword.MODELS:
            download_models([model])  # tik pirmą kartą, kelis MB; vėliau naudojama iš disko
        self._model = Model(wakeword_models=[model], inference_framework="onnx")
        self.threshold = threshold

    def heard(self, frame: np.ndarray) -> bool:
        scores = self._model.predict(frame)
        return max(scores.values(), default=0.0) >= self.threshold

    def reset(self) -> None:
        self._model.reset()
