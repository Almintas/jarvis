"""Jarvio balsai. Nemokami Microsoft Edge balsai: lietuviškas „Leonas“ ir britiški „Ryan“, „Thomas“.

Pasirenkama .env: JARVIS_VOICE=leonas | ryan | thomas. Tai ne aktoriaus balso klonas, o įprasti
Edge balsai su „Jarvio“ stiliaus efektais (žr. jarvis/voice/fx.py).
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


PRESETS = {
    "leonas": Voice("leonas", "lt-LT-LeonasNeural", "lt", "-8%", "-6Hz", "Leonas (lietuviškai)"),
    "ryan": Voice("ryan", "en-GB-RyanNeural", "en", "-6%", "-5Hz", "Ryan (britų anglų)"),
    "thomas": Voice("thomas", "en-GB-ThomasNeural", "en", "-6%", "-5Hz", "Thomas (britų anglų)"),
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
