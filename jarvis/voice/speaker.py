"""Balso atpažinimas: Jarvis reaguoja tik į savininko balsą, ne į televizorių ar svečius.

Kiekviena frazė paverčiama balso „atspaudu“ (CAM++ modelis, 512 skaičių) ir palyginama su įrašytu
savininko atspaudu. Viskas vyksta jūsų kompiuteryje, nemokamai ir be interneto (modelis ~30 MB
atsisiunčiamas vieną kartą). Balso atspaudas įrašomas komanda `python -m jarvis.voice --enroll`
ir saugomas data/voiceprint.npy (į GitHub nekeliamas).
"""

from __future__ import annotations

import logging
import threading
import urllib.request
from pathlib import Path

import numpy as np

from ..config import ROOT

log = logging.getLogger("jarvis.voice")

SAMPLE_RATE = 16000
MODEL_NAME = "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/{MODEL_NAME}"
MODEL_PATH = ROOT / "models" / MODEL_NAME
# Trumpos frazės („taip“, „ačiū“) duoda netikslesnį atspaudą, todėl joms slenkstis švelnesnis
SHORT_S = 1.5
SHORT_MARGIN = 0.08
WINDOW_S = 3.0  # ilga frazė tikrinama ir tokio ilgio dalimis
WINDOW_MARGIN = 0.15  # tik jei visa frazė ne daug žemiau ribos (kad televizorius nepraeitų)
MIN_S = 0.4  # trumpiau nei tai – neįmanoma spręsti, praleidžiama
# Tyliai kalbant balso atspaudas prastesnis: logai rodė savininką su 0,15–0,40 prie ribos 0,45, ir frazė
# „Jarvis, …“ dingdavo be žodžio. Tokia frazė dar atpažįstama, bet priimama tik jei joje aiškiai
# pasakytas „Jarvis“ (televizorius jo beveik niekada nesako). Žr. assistant.step_name.
RESCUE_MARGIN = 0.25
# Visai prie ribos (pvz. 0,39 prie 0,45): televizorius tiek beveik niekada nesurenka (logai: 0,0–0,27),
# todėl užtenka, kad frazė prasidėtų „Jarvis“ ir turėtų komandą
CLOSE_MARGIN = 0.12


def _download(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    log.info("Atsisiunčiamas balso atpažinimo modelis (~30 MB, tik pirmą kartą)…")
    tmp = path.with_suffix(".part")
    urllib.request.urlretrieve(MODEL_URL, tmp)  # noqa: S310 – fiksuotas https adresas
    tmp.replace(path)


def _load_extractor(path: Path):
    import sherpa_onnx

    if not path.is_file():
        _download(path)
    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(path), num_threads=2)
    if not config.validate():
        raise RuntimeError(f"Netinkamas balso modelis: {path}")
    return sherpa_onnx.SpeakerEmbeddingExtractor(config)


class SpeakerCheck:
    """`is_owner(audio)` – ar kalba savininkas. Kol balsas neįrašytas, praleidžia visus."""

    def __init__(self, voiceprint: Path, threshold: float = 0.45, enabled: bool = True,
                 model_path: Path = MODEL_PATH, extractor=None):
        self.path = Path(voiceprint)
        self.threshold = threshold
        self.enabled = enabled
        self.model_path = model_path
        self._extractor = extractor
        self._lock = threading.Lock()
        self._print: np.ndarray | None = None
        self.last_gap = 0.0  # kiek paskutinė patikrinta frazė buvo žemiau ribos (0 – praėjo)
        self._mtime = 0.0

    # ---- atspaudas ----
    @property
    def voiceprint(self) -> np.ndarray | None:
        """Įrašytas savininko atspaudas (perskaitomas iš naujo, jei failas pasikeitė)."""
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            self._print = None
            return None
        if self._print is None or mtime != self._mtime:
            try:
                self._print = _unit(np.load(self.path))
                self._mtime = mtime
            except (OSError, ValueError) as exc:
                log.warning("Nepavyko perskaityti balso atspaudo %s: %s", self.path, exc)
                return None
        return self._print

    @property
    def active(self) -> bool:
        return self.enabled and self.voiceprint is not None

    def embed(self, audio: np.ndarray) -> np.ndarray:
        """16 kHz mono int16 -> normalizuotas balso atspaudas."""
        with self._lock:
            if self._extractor is None:
                self._extractor = _load_extractor(self.model_path)
            ex = self._extractor
            stream = ex.create_stream()
            stream.accept_waveform(SAMPLE_RATE, audio.astype(np.float32) / 32768.0)
            stream.input_finished()
            return _unit(np.asarray(ex.compute(stream), dtype=np.float32))

    def score(self, audio: np.ndarray) -> float:
        voiceprint = self.voiceprint
        if voiceprint is None:
            return 1.0
        return float(np.dot(self.embed(audio), voiceprint))

    def near_owner(self) -> bool:
        """Ar ką tik atmesta frazė buvo netoli ribos (tyliai kalbantis savininkas, ne aiškiai kitas balsas)."""
        return 0.0 < self.last_gap <= RESCUE_MARGIN

    def close_to_owner(self) -> bool:
        """Ar ką tik atmesta frazė buvo visai prie ribos (žr. CLOSE_MARGIN)."""
        return 0.0 < self.last_gap <= CLOSE_MARGIN

    def is_owner(self, audio: np.ndarray) -> bool:
        self.last_gap = 0.0
        self.verified = False  # True tik kai balsas iš tikrųjų palygintas ir tiko
        if not self.active or audio.size < MIN_S * SAMPLE_RATE:
            return True
        try:
            score = self.score(audio)
        except Exception as exc:  # modelio klaida neturi išjungti Jarvis
            log.warning("Balso patikra nepavyko (%s), praleidžiu", exc)
            return True
        limit = self.threshold - (SHORT_MARGIN if audio.size < SHORT_S * SAMPLE_RATE else 0.0)
        ok = score >= limit
        if not ok and score >= limit - WINDOW_MARGIN and audio.size >= 2 * WINDOW_S * SAMPLE_RATE:
            # Ilgoje frazėje su triukšmu (televizorius) jūsų balsas „praskiedžiamas“: tikriname ir atskiras jos dalis
            best = self.best_window(audio)
            if best >= limit:
                log.info("Balsas: visa frazė %.2f, bet jos dalis %.2f (riba %.2f) – savininkas", score, best, limit)
                self.verified = True
                return True
        if not ok:
            self.last_gap = limit - score
        log.info("Balsas: %.2f (riba %.2f) – %s", score, limit, "savininkas" if ok else "ne savininkas, ignoruoju")
        self.verified = ok
        return ok

    def best_window(self, audio: np.ndarray) -> float:
        """Geriausias panašumas tarp WINDOW_S ilgio frazės dalių (kas pusę lango)."""
        size, hop = int(WINDOW_S * SAMPLE_RATE), int(WINDOW_S * SAMPLE_RATE / 2)
        best = -1.0
        for start in range(0, max(1, audio.size - size + 1), hop):
            try:
                best = max(best, self.score(audio[start:start + size]))
            except Exception:
                break
        return best

    def enroll(self, recordings: list[np.ndarray]) -> np.ndarray:
        """Iš kelių įrašų sudaro ir išsaugo savininko atspaudą."""
        prints = [self.embed(a) for a in recordings if a.size >= MIN_S * SAMPLE_RATE]
        if not prints:
            raise ValueError("Per trumpi įrašai")
        voiceprint = _unit(np.mean(prints, axis=0))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "wb") as f:
            np.save(f, voiceprint)
        self._print, self._mtime = voiceprint, self.path.stat().st_mtime
        return voiceprint


def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).ravel()
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v
