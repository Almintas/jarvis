"""„Jarvio“ stiliaus garso efektas: švarus, „studijinis“ AI asistento skambesys.

Ankstesnis efektas (trumpi 5–13 ms aidai) skambėjo dėžiškai ir metališkai, kaip šalme. Filmo
asistentas skamba kitaip: aiškus, artimas balsas, lengvas sintetinis „dvigubinimas“ ir erdvus, bet
trumpas aidas didelėje tuščioje patalpoje. Todėl dabar:

1. nupjaunami žemi ūžesiai (< ~90 Hz), kad balsas būtų kompaktiškas, ne „bumbantis“;
2. paryškinamas aiškumas (> ~3,5 kHz) – „brangaus mikrofono“ skambesys;
3. lengvas dvigubinimas: ta pati frazė, vėluojanti ~9 ms ir lėtai plaukiojanti (±0,5 ms) – subtilus
   skaitmeninis atspalvis, bet žodžiai lieka aiškūs;
4. trumpas išsklaidytas aidas (Schroeder reverb, ~0,4 s) vietoj atskirų atspindžių.

Veikia su bet kuriuo balsu. MP3 perkoduoti reikia paketo lameenc; jei jo nėra, grąžinamas originalas.
"""

from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger("jarvis.voice")

TAIL_S = 0.35          # aido uodega po paskutinio žodžio
LOW_CUT_HZ = 90.0      # žemiau – nupjaunama
AIR_HZ = 3500.0        # aukščiau – paryškinama
AIR_GAIN = 0.22
DOUBLE_MS = 9.0        # dvigubinimo vėlinimas
DOUBLE_DEPTH_MS = 0.5  # kiek „plaukioja“
DOUBLE_LFO_HZ = 0.35
DOUBLE_GAIN = 0.2
REVERB_RT_S = 0.4      # per kiek laiko aidas nuslopsta 60 dB
COMBS_MS = (29.7, 37.1, 41.1, 43.7)
ALLPASS = ((5.0, 0.5), (1.7, 0.5))
WET = 0.14
DRY = 0.9
PEAK = 0.89


def _movavg(x: np.ndarray, n: int) -> np.ndarray:
    """Centruotas slenkantis vidurkis (paprastas žemų dažnių filtras)."""
    n = max(1, int(n))
    if n == 1:
        return x.copy()
    c = np.concatenate([[0.0], np.cumsum(x, dtype=np.float64)])
    half = n // 2
    lo = np.clip(np.arange(len(x)) - half, 0, len(x))
    hi = np.clip(np.arange(len(x)) - half + n, 0, len(x))
    return ((c[hi] - c[lo]) / n).astype(np.float32)


def _feedback(y: np.ndarray, d: int, g: float) -> np.ndarray:
    """y[n] += g * y[n - d] (rekursyviai). Skaičiuojama blokais po d mėginių – greita su numpy."""
    if d <= 0:
        return y
    for k in range(d, len(y), d):
        end = min(k + d, len(y))
        y[k:end] += g * y[k - d:end - d]
    return y


def _delayed(x: np.ndarray, d: int) -> np.ndarray:
    out = np.zeros_like(x)
    if 0 < d < len(x):
        out[d:] = x[:-d]
    return out


def _reverb(x: np.ndarray, rate: int) -> np.ndarray:
    wet = np.zeros_like(x)
    for ms in COMBS_MS:
        d = int(rate * ms / 1000)
        g = 10 ** (-3 * (ms / 1000) / REVERB_RT_S)
        wet += _feedback(_delayed(x, d), d, g)
    wet /= len(COMBS_MS)
    for ms, g in ALLPASS:
        d = int(rate * ms / 1000)
        wet = _feedback(-g * wet + _delayed(wet, d), d, g)
    return _movavg(wet, 3)  # švelnesnis aidas


def _doubled(x: np.ndarray, rate: int, offset: int = 0) -> np.ndarray:
    n = np.arange(len(x), dtype=np.float64)
    phase = 2 * np.pi * DOUBLE_LFO_HZ * (n + offset) / rate  # offset – kad srautu LFO nešokinėtų
    lag = rate * (DOUBLE_MS + DOUBLE_DEPTH_MS * np.sin(phase)) / 1000
    return np.interp(n - lag, n, x, left=0.0).astype(np.float32)


def _effect(x: np.ndarray, rate: int, offset: int = 0) -> np.ndarray:
    """Efektas be garsumo ribojimo: float -> float. `offset` – kelintas mėginys tai yra visame įraše."""
    x = x - _movavg(x, rate / LOW_CUT_HZ)
    x = x + AIR_GAIN * (x - _movavg(x, rate / AIR_HZ))
    voice = x + DOUBLE_GAIN * _doubled(x, rate, offset)
    return DRY * voice + WET * _reverb(voice, rate)


def jarvis_fx(samples: np.ndarray, rate: int) -> np.ndarray:
    """int16 mono -> int16 mono su efektu (ilgis pailgėja aido uodega TAIL_S)."""
    if samples.size == 0:
        return samples
    x = np.concatenate([samples.astype(np.float32) / 32768.0, np.zeros(int(rate * TAIL_S), dtype=np.float32)])
    y = _effect(x, rate)
    peak = float(np.max(np.abs(y))) or 1.0
    y = y * (PEAK / peak) if peak > PEAK else y
    return np.clip(y * 32767, -32768, 32767).astype(np.int16)


class LiveFx:
    """Tas pats efektas srautui: garsas ateina gabalais ir groja, kol dar ateina likęs.

    Kiekvieną kartą efektas perskaičiuojamas paskutiniam lange (HISTORY_S prieš negrotą dalį) – aidas per
    tiek nuslopsta, todėl rezultatas praktiškai toks pat kaip viso įrašo. Paskutinės MARGIN_S negrojamos,
    kol neateis tolesnis garsas (filtrai žiūri šiek tiek į priekį). Garsumas ribojamas apkarpant, ne
    mažinant viso įrašo (visas įrašas dar nežinomas)."""

    HISTORY_S = 1.0
    MARGIN_S = 0.02
    STEP_S = 0.1  # perskaičiuojama ne dažniau kaip kas tiek garso

    def __init__(self, rate: int):
        self.rate = rate
        self._buf = np.zeros(0, dtype=np.float32)
        self._done = 0

    def feed(self, samples: np.ndarray) -> np.ndarray:
        """Naujas gabalas (int16) -> paruoštas groti garsas (int16, gali būti tuščias)."""
        self._buf = np.concatenate([self._buf, samples.astype(np.float32) / 32768.0])
        end = len(self._buf) - int(self.rate * self.MARGIN_S)
        if end - self._done < self.rate * self.STEP_S:
            return np.zeros(0, dtype=np.int16)
        return self._emit(end)

    def finish(self) -> np.ndarray:
        """Srautas baigėsi: likusi dalis su aido uodega."""
        self._buf = np.concatenate([self._buf, np.zeros(int(self.rate * TAIL_S), dtype=np.float32)])
        return self._emit(len(self._buf))

    def _emit(self, end: int) -> np.ndarray:
        if end <= self._done:
            return np.zeros(0, dtype=np.int16)
        start = max(0, self._done - int(self.rate * self.HISTORY_S))
        # skaičiuojame su visu jau gautu garsu (ir po `end`), kad filtrai matytų, kas toliau
        y = _effect(self._buf[start:], self.rate, start)[self._done - start:end - start]
        self._done = end
        return np.clip(y * 32767, -32768 * PEAK, 32767 * PEAK).astype(np.int16)


def fx_available() -> bool:
    """Ar įdiegti paketai, reikalingi efektui pritaikyti MP3 failui."""
    try:
        import lameenc  # noqa: F401
        import miniaudio  # noqa: F401
    except ImportError:
        return False
    return True


def encode_mp3(pcm: np.ndarray, rate: int) -> bytes:
    import lameenc

    enc = lameenc.Encoder()
    enc.set_bit_rate(64)
    enc.set_in_sample_rate(rate)
    enc.set_channels(1)
    enc.set_quality(2)
    return bytes(enc.encode(pcm.astype(np.int16).tobytes()) + enc.flush())


def mp3_with_fx(data: bytes) -> bytes:
    """MP3 (ar WAV) -> MP3 su efektu. Jei trūksta paketų, grąžina originalą."""
    try:
        import lameenc  # noqa: F401
        import miniaudio
    except ImportError:
        log.warning("Balso efektams reikia paketų miniaudio ir lameenc (pip install -r requirements-voice.txt)")
        return data
    decoded = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1)
    pcm = jarvis_fx(np.frombuffer(decoded.samples, dtype=np.int16), decoded.sample_rate)
    return encode_mp3(pcm, decoded.sample_rate)
