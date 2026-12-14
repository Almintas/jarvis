"""Balso ciklas: „Jarvis“ (arba „Hey Jarvis“) → klausausi → galvoju → kalbu → pasiruošęs.

Du pažadinimo būdai:
- „name“: Whisper nuolat atpažįsta frazes (per vaizdo plokštę ~1 s) ir reaguoja, kai frazė prasideda
  žodžiu „Jarvis“. Galima iškart sakyti „Jarvis, paleisk Raid“.
- „hey“: openWakeWord modelis „Hey Jarvis“, tada signalas ir komanda (tinka procesoriui).

Visos dalys (mikrofonas, pažadinimas, atpažinimas, balsas, serveris) perduodamos iš išorės,
todėl ciklą galima testuoti be garso plokštės ir be modelių.
"""

from __future__ import annotations

import logging
import queue
import re
import time
import unicodedata

import numpy as np

from .audio import Endpointer, Segmenter, chime
from .client import ServerError

log = logging.getLogger("jarvis.voice")

NOT_HEARD = "Atsiprašau, neišgirdau."
STT_FAILED = "Atsiprašau, nepavyko atpažinti kalbos."


# Kaip Whisper užrašo „Jarvis“ lietuviškame tekste (be diakritikų, mažosiomis)
WAKE_NAMES = {"jarvis", "jarvi", "jarvisai", "jarvisas", "jarvy", "dzarvis", "dzarvi", "dzervis", "zarvis",
              "jervis", "jarviz", "dzarvisai", "charvis"}
GREETINGS = {"hey", "hei", "ei", "ej", "labas", "sveikas", "ok", "okay", "nu", "a"}


def _plain(word: str) -> str:
    word = unicodedata.normalize("NFKD", word.lower())
    return "".join(c for c in word if c.isalnum() and not unicodedata.combining(c))


def split_wake(text: str) -> str | None:
    """Jei frazė prasideda „Jarvis“ (galima su „hey“, „labas“ prieš), grąžina likusią komandą
    (gali būti tuščia). Kitaip None."""
    words = text.split()
    for i, word in enumerate(words[:3]):
        plain = _plain(word)
        if plain in WAKE_NAMES:
            if all(_plain(w) in GREETINGS for w in words[:i]):
                rest = " ".join(words[i + 1:])
                return re.sub(r"^[\s,.!?;:–-]+", "", rest).strip()
            return None
    return None


def has_words(text: str) -> bool:
    return any(c.isalnum() for c in text)


class VoiceAssistant:
    def __init__(self, api, mic, wake, stt, tts, speaker, endpointer: Endpointer | None = None,
                 decode=None, segmenter: Segmenter | None = None):
        self.api = api
        self.mic = mic
        self.wake = wake
        self.stt = stt
        self.tts = tts
        self.speaker = speaker
        self.endpointer = endpointer or Endpointer()
        # MP3 -> (int16 mėginiai, dažnis). Atskirai nuo grojimo, kad HUD žinotų tikrą trukmę.
        self.decode = decode or _decode_mp3
        self.segmenter = segmenter or Segmenter(silence_ms=self.endpointer.silence_ms,
                                                max_s=self.endpointer.max_s)
        # Priminimai ir rytinė santrauka iš serverio (pildo client.poll_announcements)
        self.announcements: queue.Queue[str] = queue.Queue()

    # ---- pažadinimas ----
    def run(self, mode: str = "hey") -> None:
        step = self.step_name if mode == "name" else self.step
        self.api.state("idle")
        while True:
            try:
                self.announce_pending()
                step()
            except KeyboardInterrupt:
                raise
            except Exception:  # viena klaida neturi išjungti Jarvis – vėl laukiame „Hey Jarvis“
                log.exception("Klaida pokalbio metu, toliau laukiu „Hey Jarvis“")
                time.sleep(0.5)

    def announce_pending(self) -> bool:
        """Ištaria laukiančius priminimus (tarp komandų, kad nesikirstų su pokalbiu)."""
        if self.announcements.empty():
            return False
        try:
            self.speaker.play_pcm(chime(rising=True), 24000)
            while not self.announcements.empty():
                self.say(self.announcements.get_nowait())
        except queue.Empty:
            pass
        finally:
            self._finish()
        return True

    def step(self) -> bool:
        """Apdoroja vieną mikrofono kadrą. Grąžina True, jei buvo pokalbis."""
        frame = self.mic.read()
        if not self.wake.heard(frame):
            self.endpointer.calibrate(frame)
            return False
        log.info("Išgirdau „Hey Jarvis“")
        self.turn()
        return True

    def step_name(self) -> bool:
        """Režimas „name“: apdoroja vieną kadrą; kai baigiasi frazė, tikrina, ar ji prasideda „Jarvis“."""
        audio = self.segmenter.feed(self.mic.read())
        if audio is None:
            return False
        started = time.monotonic()
        try:
            text = self.stt.transcribe(audio)
        except Exception:
            log.exception("Nepavyko atpažinti frazės")
            return False
        command = split_wake(text) if text else None
        if command is None:
            if text:
                log.debug("Ne man (%.1f s): %s", time.monotonic() - started, text)
            return False
        log.info("Išgirdau per %.1f s: %s", time.monotonic() - started, text)
        if has_words(command):
            self.handle_text(command)  # „Jarvis, paleisk Raid“ – iškart vykdome
        else:
            self.turn()  # tik „Jarvis“ – signalas ir laukiame komandos
        return True

    def handle_text(self, text: str) -> None:
        try:
            self.api.state("thinking")
            self.ask(text)
        finally:
            self._finish()

    def ask(self, text: str) -> None:
        try:
            reply = self.api.command(text)
        except ServerError as exc:
            log.warning("Serverio klaida: %s", exc)
            self.say(f"Atsiprašau, nepavyko. {exc}", state="error")
            return
        if reply is None:
            log.info("Tą pačią komandą jau įvykdė kitas įrenginys, nekartoju")
            return
        self.say(reply)

    def _finish(self) -> None:
        self.mic.drain()
        self.wake.reset()
        self.endpointer.reset()
        self.segmenter.reset()
        self.api.state("idle")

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
            self.ask(text)
            return text
        finally:
            self._finish()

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
