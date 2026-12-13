"""Balso ciklas: „Hey Jarvis“ → klausausi → galvoju → kalbu → pasiruošęs.

Visos dalys (mikrofonas, pažadinimas, atpažinimas, balsas, serveris) perduodamos iš išorės,
todėl ciklą galima testuoti be garso plokštės ir be modelių.
"""

from __future__ import annotations

import logging
import time

import numpy as np

from .audio import Endpointer, chime
from .client import ServerError

log = logging.getLogger("jarvis.voice")

NOT_HEARD = "Atsiprašau, pone, neišgirdau."
STT_FAILED = "Atsiprašau, pone, nepavyko atpažinti kalbos."


class VoiceAssistant:
    def __init__(self, api, mic, wake, stt, tts, speaker, endpointer: Endpointer | None = None,
                 decode=None):
        self.api = api
        self.mic = mic
        self.wake = wake
        self.stt = stt
        self.tts = tts
        self.speaker = speaker
        self.endpointer = endpointer or Endpointer()
        # MP3 -> (int16 mėginiai, dažnis). Atskirai nuo grojimo, kad HUD žinotų tikrą trukmę.
        self.decode = decode or _decode_mp3

    # ---- pažadinimas ----
    def run(self) -> None:
        self.api.state("idle")
        while True:
            try:
                self.step()
            except KeyboardInterrupt:
                raise
            except Exception:  # viena klaida neturi išjungti Jarvis – vėl laukiame „Hey Jarvis“
                log.exception("Klaida pokalbio metu, toliau laukiu „Hey Jarvis“")
                time.sleep(0.5)

    def step(self) -> bool:
        """Apdoroja vieną mikrofono kadrą. Grąžina True, jei buvo pokalbis."""
        frame = self.mic.read()
        if not self.wake.heard(frame):
            self.endpointer.calibrate(frame)
            return False
        log.info("Išgirdau „Hey Jarvis“")
        self.turn()
        return True

    # ---- vienas pokalbis ----
    def turn(self) -> str | None:
        """Įrašo komandą, nusiunčia serveriui ir atsako balsu. Grąžina atpažintą tekstą."""
        try:
            self.api.state("listening")
            self.speaker.play_pcm(chime(rising=True), 24000)
            self.mic.drain()
            audio = self.record()
            if audio is None:
                return None
            self.api.state("thinking")
            started = time.monotonic()
            try:
                text = self.stt.transcribe(audio)
            except Exception:
                log.exception("Nepavyko atpažinti kalbos")
                self.say(STT_FAILED, state="error")
                return None
            log.info("Atpažinta per %.1f s: %s", time.monotonic() - started, text or "(nieko)")
            if not text:
                self.say(NOT_HEARD)
                return None
            try:
                reply = self.api.command(text)
            except ServerError as exc:
                log.warning("Serverio klaida: %s", exc)
                self.say(f"Atsiprašau, pone, nepavyko. {exc}", state="error")
                return text
            self.say(reply)
            return text
        finally:
            self.mic.drain()
            self.wake.reset()
            self.endpointer.reset()
            self.api.state("idle")

    def record(self) -> np.ndarray | None:
        ep = self.endpointer
        ep.reset()
        while not ep.feed(self.mic.read()):
            pass
        if not ep.heard_speech:
            log.info("Nieko nepasakyta, grįžtu laukti")
            self.speaker.play_pcm(chime(rising=False), 24000)
            return None
        return ep.audio()

    def say(self, text: str, state: str = "speaking") -> None:
        try:
            samples, rate = self.decode(self.tts.synthesize(text))
        except Exception as exc:  # be interneto Edge balsas neveikia – tekstas lieka ekrane
            log.warning("Nepavyko įgarsinti: %s", exc)
            self.api.state(state, text)
            return
        duration_ms = int(len(samples) * 1000 / rate) if rate else None
        self.api.state(state, text, duration_ms)
        self.speaker.play_pcm(samples, rate)


def _decode_mp3(data: bytes) -> tuple[np.ndarray, int]:
    import miniaudio

    decoded = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1)
    return np.frombuffer(decoded.samples, dtype=np.int16), decoded.sample_rate
