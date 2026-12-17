"""Nutraukimas kalbant: „Jarvis, užteks“ / „Jarvis, o rytoj?“, kol Jarvis dar kalba."""

from __future__ import annotations

import threading

import numpy as np

from jarvis.voice.assistant import VoiceAssistant, is_stop
from jarvis.voice.audio import Endpointer
from jarvis.voice.bargein import BargeIn, after_wake, mentions_wake

from .test_conversation import ChatAPI, LangTTS, SeqSTT
from .test_voice import FakeMic, FakeWake, loud, quiet


class StopSpeaker:
    def __init__(self):
        self.played, self.stops, self.resumes = [], 0, 0

    def play_pcm(self, samples, rate):
        self.played.append(len(samples))

    def stop(self):
        self.stops += 1

    def resume(self):
        self.resumes += 1


class FakeBarge:
    """Pertraukia kiekvieną atsakymą (arba tik pirmus `times`), lange – „Jarvis …“."""

    def __init__(self, times=1, window=True):
        self.times, self.window = times, window
        self.heard = threading.Event()
        self.audio = None
        self.spoken = []

    def start(self, text):
        self.spoken.append(text)
        self.heard.clear()
        if self.times > 0:
            self.times -= 1
            self.heard.set()
            self.audio = np.concatenate(loud(5)) if self.window else None

    def stop(self):
        return self.heard.is_set()


def make(stt, api=None, barge=None, frames=None, followup_s=2.0):
    return VoiceAssistant(api or ChatAPI(), FakeMic(frames if frames is not None else quiet(60)), FakeWake(),
                          stt, LangTTS(), StopSpeaker(), Endpointer(silence_ms=400),
                          decode=lambda d: (np.zeros(2400, dtype=np.int16), 24000),
                          followup_s=followup_s, barge=barge or FakeBarge())


# ---------- teksto pagalbininkai ----------

def test_after_wake_takes_text_after_last_name():
    assert after_wake("rytoj bus saulėta Jarvis, užteks") == "užteks"
    assert after_wake("Jarvis o rytoj?") == "o rytoj?"
    assert after_wake("Jarvis") == ""
    assert after_wake("rytoj bus saulėta") is None


def test_mentions_wake_anywhere():
    assert mentions_wake("taip ir toliau Džiarvis stop")
    assert not mentions_wake("rytoj bus lietaus")


def test_stop_words():
    assert is_stop("užteks")
    assert is_stop("gana, ačiū")
    assert is_stop("tylėk")
    assert is_stop("ačiū")
    assert not is_stop("o rytoj?")
    assert not is_stop("užteks man to lietaus, kokia prognozė savaitgaliui")


# ---------- pokalbis ----------

def test_interrupt_with_new_command_asks_it():
    api = ChatAPI("Šiandien saulėta ir šilta, vakare gali palyti.", "Rytoj lis.")
    a = make(SeqSTT("Jarvis, o rytoj?"), api, followup_s=0)
    a.converse("koks oras?")
    assert api.commands == ["koks oras?", "o rytoj?"]


def test_interrupt_with_stop_ends_conversation():
    api = ChatAPI("Labai ilgas atsakymas apie orus.")
    a = make(SeqSTT("kalba Jarvis užteks"), api)
    a.converse("koks oras?")
    assert api.commands == ["koks oras?"]  # po „užteks“ nauja komanda nesiunčiama
    assert a.speaker.played[-1] == 4320  # krentantis signalas (2 natos po 0,09 s, 24 kHz)


def test_only_name_then_command():
    api = ChatAPI("Ilgas atsakymas.", "Įjungiu.")
    frames = quiet(25) + loud(5) + quiet(20)  # po vardo – pauzė, tada komanda
    a = make(SeqSTT("Jarvis", "įjunk televizorių"), api, frames=frames, followup_s=0)
    a.converse("papasakok apie orą")
    assert api.commands == ["papasakok apie orą", "įjunk televizorių"]


def test_hey_mode_interrupt_records_command():
    api = ChatAPI("Ilgas atsakymas.", "Gerai.")
    frames = quiet(2) + loud(5) + quiet(20)
    a = make(SeqSTT("pauzė"), api, barge=FakeBarge(window=False), frames=frames, followup_s=0)
    a.converse("papasakok")
    assert api.commands == ["papasakok", "pauzė"]


def test_filler_and_interpret_are_not_interruptible():
    barge = FakeBarge(times=5)
    a = make(SeqSTT(), barge=barge)
    a.say("Galvoju.", state="thinking")
    a.say("Hello", lang="en", interruptible=False)
    assert barge.spoken == []
    assert a._interrupted is False


def test_no_barge_keeps_old_behaviour():
    api = ChatAPI("Šiandien saulėta.")
    a = VoiceAssistant(api, FakeMic(quiet(60)), FakeWake(), SeqSTT(), LangTTS(), StopSpeaker(),
                       Endpointer(silence_ms=400), decode=lambda d: (np.zeros(2400, dtype=np.int16), 24000),
                       followup_s=0)
    a.converse("koks oras?")
    assert api.commands == ["koks oras?"]


def test_interrupted_announcement_runs_new_command():
    api = ChatAPI("Įjungiu šviesą.")
    a = make(SeqSTT("Jarvis įjunk šviesą"), api, followup_s=0)
    a.announcements.put("Primenu: išjunk orkaitę.")
    a.announce_pending()
    assert api.commands == ["įjunk šviesą"]


# ---------- foninis klausymasis ----------

class WindowSTT:
    def __init__(self, text, unprompted=None):
        self.text = text
        self.unprompted = text if unprompted is None else unprompted
        self.calls = 0

    def transcribe(self, audio):
        self.calls += 1
        return self.text

    def transcribe_unprompted(self, audio):
        return self.unprompted


class EndlessMic:
    def __init__(self, frames=None, then=None):
        self.frames = list(frames or [])
        self.then = loud(1)[0] if then is None else then
        self.reads = 0

    def read(self):
        self.reads += 1
        return self.frames.pop(0) if self.frames else self.then

    def drain(self):
        pass


def run_barge(barge, spoken="Šiandien saulėta."):
    barge.start(spoken)
    barge._thread.join(timeout=3) if barge._thread else None
    return barge.stop()


def test_barge_hears_name_and_stops_speaker():
    speaker = StopSpeaker()
    b = BargeIn(EndlessMic(), speaker, stt=WindowSTT("saulėta Jarvis užteks"), step_s=0.16, window_s=0.32)
    assert run_barge(b) is True
    assert speaker.stops == 1 and speaker.resumes == 1
    assert b.audio is not None and b.audio.size > 0


def test_barge_ignores_name_only_from_prompt():
    """Kaip PR #89: be užuominos „Jarvis“ nesigirdi – ne pertraukimas."""
    speaker = StopSpeaker()
    stt = WindowSTT("Jarvis užteks", unprompted="saulėta ir šilta")
    b = BargeIn(EndlessMic(), speaker, stt=stt, step_s=0.16, window_s=0.32)
    b.start("Šiandien saulėta.")
    while stt.calls < 3:
        threading.Event().wait(0.01)
    assert b.stop() is False
    assert speaker.stops == 0


def test_barge_ignores_own_words():
    speaker = StopSpeaker()
    stt = WindowSTT("Jarvis vakare gali palyti lietus")
    b = BargeIn(EndlessMic(), speaker, stt=stt, step_s=0.16, window_s=0.32)
    b.start("Šiandien saulėta, vakare gali palyti lietus.")
    while stt.calls < 3:
        threading.Event().wait(0.01)
    assert b.stop() is False


def test_barge_off_when_answer_says_jarvis():
    stt = WindowSTT("Jarvis užteks")
    b = BargeIn(EndlessMic(), StopSpeaker(), stt=stt)
    b.start("Aš esu Jarvis, jūsų asistentas.")
    assert b._thread is None
    assert b.stop() is False and stt.calls == 0


def test_barge_skips_quiet_audio():
    stt = WindowSTT("Jarvis užteks")
    mic = EndlessMic(then=quiet(1)[0])
    b = BargeIn(mic, StopSpeaker(), stt=stt, step_s=0.16, window_s=0.32)
    b.start("Labas.")
    while mic.reads < 50:
        threading.Event().wait(0.01)
    assert b.stop() is False and stt.calls == 0


def test_barge_hey_mode_uses_wake_model():
    speaker = StopSpeaker()
    wake = FakeWake(hits={4})
    b = BargeIn(EndlessMic(), speaker, wake=wake)
    assert run_barge(b) is True
    assert b.audio is None and speaker.stops == 1
