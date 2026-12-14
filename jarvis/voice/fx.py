"""„Jarvio“ stiliaus garso efektai: lengvas metalinis atspalvis ir trumpas kambario aidas.

Efektai švelnūs, kad lietuviški žodžiai liktų aiškūs. Veikia su bet kuriuo balsu.
MP3 perkoduoti reikia paketo lameenc; jei jo nėra, grąžinamas originalus garsas.
"""

from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger("jarvis.voice")

# (vėlinimas ms, stiprumas): trumpi vėlinimai duoda metalinį „šalmo“ atspalvį
METAL = ((5.0, 0.32), (9.0, 0.22), (13.0, 0.12))
# ankstyvieji atspindžiai: maža, kieta patalpa
ROOM = ((29.0, 0.16), (43.0, 0.11), (61.0, 0.07), (83.0, 0.045), (109.0, 0.03))
DRY = 0.78


def _delayed(x: np.ndarray, delay_ms: float, rate: int) -> np.ndarray:
    d = int(rate * delay_ms / 1000)
    out = np.zeros_like(x)
    if 0 < d < len(x):
        out[d:] = x[:-d]
    return out


def jarvis_fx(samples: np.ndarray, rate: int) -> np.ndarray:
    """int16 mono -> int16 mono su efektais (ilgis pailgėja aido uodega)."""
    if samples.size == 0:
        return samples
    tail = int(rate * 0.15)
    x = np.concatenate([samples.astype(np.float32) / 32768.0, np.zeros(tail, dtype=np.float32)])
    metal = sum(g * _delayed(x, ms, rate) for ms, g in METAL)
    y = DRY * x + metal
    y = y + sum(g * _delayed(y, ms, rate) for ms, g in ROOM)
    peak = float(np.max(np.abs(y))) or 1.0
    y = y * (0.89 / peak) if peak > 0.89 else y
    return (y * 32767).astype(np.int16)


def fx_available() -> bool:
    """Ar įdiegti paketai, reikalingi efektui pritaikyti MP3 failui."""
    try:
        import lameenc  # noqa: F401
        import miniaudio  # noqa: F401
    except ImportError:
        return False
    return True


def mp3_with_fx(data: bytes) -> bytes:
    """MP3 -> MP3 su efektais. Jei trūksta paketų, grąžina originalą."""
    try:
        import lameenc
        import miniaudio
    except ImportError:
        log.warning("Balso efektams reikia paketų miniaudio ir lameenc (pip install -r requirements-voice.txt)")
        return data
    decoded = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1)
    pcm = jarvis_fx(np.frombuffer(decoded.samples, dtype=np.int16), decoded.sample_rate)
    enc = lameenc.Encoder()
    enc.set_bit_rate(64)
    enc.set_in_sample_rate(decoded.sample_rate)
    enc.set_channels(1)
    enc.set_quality(2)
    return bytes(enc.encode(pcm.tobytes()) + enc.flush())
