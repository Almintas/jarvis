"""Jarvio balsai.

- leonas / ryan / thomas – nemokami Microsoft Edge balsai (be rakto).
- jarvis / jarvis-en – Google Gemini balsas (nemokamas AI Studio raktas): ramus, rafinuotas britų
  liokajaus personažas. Galima susikurti ir savo originalų balsą: python -m jarvis.voice --design-voice.
  Jei Gemini nepasiekiamas, Jarvis kalba atsarginiu Edge balsu (Leonas / Ryan).

Pasirenkama .env: JARVIS_VOICE=... Tai ne aktoriaus balso klonas: tikro žmogaus balso nekopijuojame,
kuriamas savas balsas su panašia nuotaika ir „Jarvio“ stiliaus efektu (žr. jarvis/voice/fx.py).
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Voice:
    key: str
    edge: str
    lang: str  # „lt“ arba „en“ – kuria kalba Claude atsako
    rate: str
    pitch: str
    label: str
    engine: str = "edge"  # „edge“ arba „gemini“ (tada `edge` – atsarginis balsas)


PRESETS = {
    "leonas": Voice("leonas", "lt-LT-LeonasNeural", "lt", "-8%", "-6Hz", "Leonas (lietuviškai)"),
    "ryan": Voice("ryan", "en-GB-RyanNeural", "en", "-6%", "-5Hz", "Ryan (britų anglų)"),
    "thomas": Voice("thomas", "en-GB-ThomasNeural", "en", "-6%", "-5Hz", "Thomas (britų anglų)"),
    "jarvis": Voice("jarvis", "lt-LT-LeonasNeural", "lt", "-8%", "-6Hz", "Jarvis (Gemini, lietuviškai)", "gemini"),
    "jarvis-en": Voice("jarvis-en", "en-GB-RyanNeural", "en", "-6%", "-5Hz", "Jarvis (Gemini, britų anglų)", "gemini"),
}
DEFAULT = "leonas"


class UnknownVoice(ValueError):
    pass


def current_voice() -> Voice | None:
    """Pasirinktas balsas iš JARVIS_VOICE, arba None, jei nenustatyta (tada galioja JARVIS_TTS_*)."""
    key = os.environ.get("JARVIS_VOICE", "").strip().lower()
    if not key:
        return None
    if key not in PRESETS:
        raise UnknownVoice(f"JARVIS_VOICE turi būti vienas iš: {', '.join(PRESETS)}.")
    return PRESETS[key]


def reply_language() -> str:
    try:
        voice = current_voice()
    except UnknownVoice:
        return "lt"
    return voice.lang if voice else "lt"
