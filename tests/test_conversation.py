"""Natūralesnis pokalbis: tęsinys be „Jarvis“, balso patikra ir vertėjas."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from jarvis.brain import Brain
from jarvis.server import create_app
from jarvis.translate import TranslateCommands, TranslateError, Translator, parse
from jarvis.voice.assistant import VoiceAssistant, is_goodbye
from jarvis.voice.audio import Endpointer
from jarvis.voice.client import Answer, ServerError
from jarvis.voice.service import VoiceService
from jarvis.voice.settings import load_voice_settings
from jarvis.voice.speaker import SpeakerCheck

from .test_jarvis import FakeClaude, Recorder, make_settings, resp, text
from .test_voice import AUTH, FakeMic, FakeSpeaker, FakeWake, loud, quiet, wav


# ---------- vertimo komandų atpažinimas ----------

@pytest.mark.parametrize("said,expected_text,to", [
    ("Kaip angliškai labas rytas?", "labas rytas?", "en"),
    ("Jarvis, kaip bus vokiškai ačiū labai", "ačiū labai", "de"),
    ("kaip pasakyti rusiškai, kad vėluosiu", "kad vėluosiu", "ru"),
    ("Išversk į anglų kalbą: aš vėluosiu penkias minutes", "aš vėluosiu penkias minutes", "en"),
    ("išversk į lenkų mano vardas Almintas", "mano vardas Almintas", "pl"),
    ("Kaip bus labanakt itališkai?", "labanakt", "it"),
    ("Išversk labas rytas į prancūzų kalbą", "labas rytas", "fr"),
    ("Ką reiškia thank you very much?", "thank you very much?", "lt"),
    ("išversk good morning", "good morning", ""),
])
def test_parse_translation_requests(said, expected_text, to):
    cmd = parse(said)
    assert cmd is not None and not cmd.interpret
    assert cmd.text == expected_text and cmd.to == to


@pytest.mark.parametrize("said", [
    "kaip sekasi", "kaip ten oras", "išversk, kas parašyta ekrane", "pasakyk anekdotą", "paleisk Raid",
    "kiek valandų", "kaip angliškai",
])
def test_parse_ignores_other_commands(said):
    assert parse(said) is None


@pytest.mark.parametrize("said,lang", [
    ("vertimo režimas", "en"), ("Jarvis, įjunk vertimo režimą vokiečių kalba", "de"),
    ("būk mano vertėjas, kalbėsiu su lenku", "pl"), ("būk mano vertėjas", "en"), ("gyvas vertimas į rusų kalbą", "ru"),
    ("versk pokalbį į ispanų kalbą", "es"),
])
def test_parse_interpret_start(said, lang):
    assert parse(said).interpret == lang


@pytest.mark.parametrize("said", ["baik vertimą", "Jarvis, baik versti", "užteks versti", "išjunk vertimo režimą"])
def test_parse_interpret_stop(said):
    assert parse(said).interpret == "off"


class FakeTranslator:
    def __init__(self, detected="lt", fail=False):
        self.detected, self.fail = detected, fail
        self.calls = []

    def translate(self, text, to, source="auto"):
        self.calls.append((text, to, source))
        if self.fail:
            raise TranslateError("nepavyko išversti. Ar yra internetas?")
        return f"[{to}] {text}", self.detected


def test_translate_command_reply_is_spoken_in_target_language():
    reply = TranslateCommands(FakeTranslator()).handle("kaip angliškai labas rytas")
    assert reply.text == "[en] labas rytas" and reply.lang == "en"


def test_meaning_of_lithuanian_word_goes_to_claude():
    assert TranslateCommands(FakeTranslator(detected="lt")).handle("ką reiškia gyvenimas") is None
    reply = TranslateCommands(FakeTranslator(detected="en")).handle("ką reiškia thank you")
    assert reply.text == "[lt] thank you" and reply.lang is None


def test_translate_without_language_picks_direction():
    t = FakeTranslator(detected="en")
    reply = TranslateCommands(t).handle("išversk good morning")
    assert t.calls[-1][1] == "lt" and reply.lang is None


def test_translate_failure_goes_to_claude():
    assert TranslateCommands(FakeTranslator(fail=True)).handle("kaip angliškai labas") is None


def test_translator_falls_back_to_mymemory():
    import httpx

    def handler(req):
        if "googleapis" in req.url.host:
            return httpx.Response(429)
        assert req.url.params["langpair"] == "lt|en"
        return httpx.Response(200, json={"responseData": {"translatedText": "Good morning"}})

    t = Translator(http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert t.translate("Labas rytas", "en") == ("Good morning", "lt")


def test_translator_reads_google_answer():
    import httpx

    def handler(req):
        return httpx.Response(200, json=[[["Good morning, ", "Labas rytas, "], ["how are you", "kaip sekasi"]],
                                         None, "lt"])

    t = Translator(http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert t.translate("Labas rytas, kaip sekasi", "en") == ("Good morning, how are you", "lt")


# ---------- serveris ----------

class FakeVoice(VoiceService):
    def __init__(self, text="", lang="lt", owner=True, unprompted=None, verified=False):
        super().__init__()
        self.text, self.lang, self.owner, self.verified = text, lang, owner, verified
        self.unprompted = text if unprompted is None else unprompted
        self.spoken = []

    def transcribe_wake(self, audio):
        return self.transcribe(audio)

    def owner_verified(self):
        return self.verified

    def confirm_wake(self, audio):
        from jarvis.voice.assistant import sounds_like_wake

        return sounds_like_wake(self.unprompted)

    def transcribe(self, audio):
        return self.text

    def transcribe_between(self, audio, langs):
        return self.text, self.lang

    def is_owner(self, audio):
        return self.owner

    def synthesize(self, text, lang=None):
        self.spoken.append((text, lang))
        return b"mp3"


@pytest.fixture
def make_client(tmp_path, apps, log):
    def make(voice=None, translator=None):
        launcher = Recorder().launcher(apps)
        brain = Brain(FakeClaude([resp("end_turn", text("Taip."))]), "m", launcher, log)
        return TestClient(create_app(make_settings(tmp_path), brain=brain, log=log, launcher=launcher,
                                     voice=voice or FakeVoice(), translator=translator or FakeTranslator()))
    return make


def test_command_returns_translation_language(make_client):
    c = make_client()
    body = c.post("/command", json={"text": "kaip vokiškai labas"}, headers=AUTH).json()
    assert body["reply"] == "[de] labas" and body["lang"] == "de"
    body = c.post("/command", json={"text": "vertimo režimas anglų kalba"}, headers=AUTH).json()
    assert body["interpret"] == "en" and "baik vertimą" in body["reply"]


def test_speak_uses_language_voice(make_client):
    voice = FakeVoice()
    c = make_client(voice=voice)
    assert c.post("/speak", json={"text": "Good morning", "lang": "en"}, headers=AUTH).status_code == 200
    assert c.post("/speak", json={"text": "Labas", "lang": "xx"}, headers=AUTH).status_code == 200
    assert voice.spoken == [("Good morning", "en"), ("Labas", None)]


def test_translate_endpoint(make_client):
    c = make_client()
    r = c.post("/translate", json={"text": "labas", "to": "en"}, headers=AUTH)
    assert r.json() == {"text": "[en] labas", "lang": "en", "source": "lt"}
    assert c.post("/translate", json={"text": "labas", "to": "zz"}, headers=AUTH).status_code == 400


def test_interpret_endpoint_translates_both_ways(make_client):
    headers = {**AUTH, "Content-Type": "audio/wav"}
    c = make_client(voice=FakeVoice("Labas, kaip sekasi?", "lt"))
    body = c.post("/interpret?to=en", content=wav(loud(10)[0]), headers=headers).json()
    assert body == {"heard": "Labas, kaip sekasi?", "source": "lt", "text": "[en] Labas, kaip sekasi?",
                    "lang": "en", "stop": False}
    c = make_client(voice=FakeVoice("I am fine", "en"))
    body = c.post("/interpret?to=en", content=wav(loud(10)[0]), headers=headers).json()
    assert body["text"] == "[lt] I am fine" and body["lang"] == "lt"
    c = make_client(voice=FakeVoice("Baik vertimą", "lt"))
    assert c.post("/interpret?to=en", content=wav(loud(10)[0]), headers=headers).json()["stop"] is True


def test_hear_ignores_other_voices(make_client):
    headers = {**AUTH, "Content-Type": "audio/wav"}
    c = make_client(voice=FakeVoice("Jarvis, paleisk Raid", owner=False))
    body = c.post("/hear", content=wav(loud(10)[0]), headers=headers).json()
    assert body["addressed"] is False and body["owner"] is False


def test_hear_ignores_name_suggested_only_by_whisper_prompt(make_client):
    headers = {**AUTH, "Content-Type": "audio/wav"}
    # Su užuomina „Pokalbis su asistentu Jarvis“ triukšmas virto „Jarvis“, be jos – ne
    c = make_client(voice=FakeVoice("Jarvis.", unprompted="Ačiū, kad žiūrėjote."))
    body = c.post("/hear", content=wav(loud(10)[0]), headers=headers).json()
    assert body["addressed"] is False
    # Tikras kvietimas be užuominos užrašomas kitaip, bet vis tiek panašus į „Jarvis“
    c = make_client(voice=FakeVoice("Jarvis, paleisk Raid", unprompted="Džiarvis, paleisk Raid"))
    body = c.post("/hear", content=wav(loud(10)[0]), headers=headers).json()
    assert body["addressed"] is True and body["command"] == "paleisk Raid"


def test_hear_trusts_verified_owner_voice_without_second_check(make_client):
    headers = {**AUTH, "Content-Type": "audio/wav"}
    # 12-23 12:38 „Hei Jarvis, paleisk siurblį“ atmestas, nors balsas tiko (0,69)
    c = make_client(voice=FakeVoice("Hei Jarvis, paleisk siurblį.", unprompted="Hei, paleisk siurblį.",
                                    verified=True))
    body = c.post("/hear", content=wav(loud(10)[0]), headers=headers).json()
    assert body["addressed"] is True and body["command"] == "paleisk siurblį."


def test_speaker_check_marks_only_real_comparisons_as_verified():
    from jarvis.voice.speaker import SpeakerCheck

    class Always(SpeakerCheck):
        active = True

        def score(self, audio):
            return 0.69

    check = Always("nėra.npy")
    assert check.is_owner(np.zeros(16000 * 2, dtype=np.int16)) and check.verified
    assert check.is_owner(np.zeros(1000, dtype=np.int16)) and not check.verified  # per trumpa – tik praleista


def test_voice_service_warm_up_loads_whisper_once():
    loads = []

    class Stub(VoiceService):
        def _whisper(self):
            loads.append(1)

    Stub().warm_up()
    assert loads == [1]


@pytest.mark.parametrize("text, ok", [
    ("Jarvis, kiek valandų", True), ("Džiarvis kiek valandų", True), ("Hey Žarvys", True),
    ("Ei, Džarvi", True), ("Ačiū, kad žiūrėjote.", False), ("", False),
    ("Vakar buvo šalta, Jarvis", False),
])
def test_sounds_like_wake(text, ok):
    from jarvis.voice.assistant import sounds_like_wake

    assert sounds_like_wake(text) is ok


def test_hear_follow_up_needs_no_name(make_client):
    headers = {**AUTH, "Content-Type": "audio/wav"}
    c = make_client(voice=FakeVoice("o rytoj?"))
    assert c.post("/hear", content=wav(loud(10)[0]), headers=headers).json()["addressed"] is False
    body = c.post("/hear?follow_up=1", content=wav(loud(10)[0]), headers=headers).json()
    assert body["addressed"] is True and body["command"] == "o rytoj?"


# ---------- balso ciklas: tęsinys be „Jarvis“ ----------

class ChatAPI:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.commands, self.states, self.translations = [], [], []

    def state(self, state, text="", duration_ms=None):
        self.states.append((state, text))

    def command(self, text):
        self.commands.append(text)
        return self.answers.pop(0) if self.answers else "Gerai."

    def translate(self, text, to, source="auto"):
        self.translations.append((text, to, source))
        return f"[{to}] {text}"


class SeqSTT:
    def __init__(self, *texts, langs=()):
        self.texts, self.langs = list(texts), list(langs)
        self.calls = 0

    def transcribe(self, audio):
        self.calls += 1
        return self.texts.pop(0) if self.texts else ""

    def transcribe_between(self, audio, langs):
        return self.transcribe(audio), self.langs.pop(0) if self.langs else "lt"


class LangTTS:
    def __init__(self):
        self.said = []

    def synthesize(self, text, lang=None):
        self.said.append((text, lang))
        return b"mp3"


class Owner:
    def __init__(self, *answers):
        self.answers = list(answers)

    def is_owner(self, audio):
        return self.answers.pop(0) if self.answers else True


def assistant(frames, stt, api=None, followup_s=2.0, verifier=None):
    return VoiceAssistant(api or ChatAPI(), FakeMic(frames), FakeWake(), stt, LangTTS(), FakeSpeaker(),
                          Endpointer(silence_ms=400), decode=lambda d: (np.zeros(2400, dtype=np.int16), 24000),
                          verifier=verifier, followup_s=followup_s)


def test_follow_up_continues_without_wake_word():
    frames = loud(5) + quiet(10) + loud(5) + quiet(40)
    a = assistant(frames, SeqSTT("Jarvis, koks oras?", "o rytoj?"),
                  ChatAPI("Šiandien saulėta.", "Rytoj lis."))
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == ["koks oras?", "o rytoj?"]
    assert [s for s, _ in a.api.states].count("listening") == 2  # po kiekvieno atsakymo
    assert a.api.states[-1][0] == "idle"


def test_follow_up_off_returns_to_waiting():
    frames = loud(5) + quiet(10) + loud(5) + quiet(40)
    a = assistant(frames, SeqSTT("Jarvis, koks oras?", "o rytoj?"), followup_s=0)
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == ["koks oras?"]


def test_question_announcement_listens_for_answer():
    a = assistant(loud(5) + quiet(40), SeqSTT("taip"), ChatAPI("Nakties režimas įjungtas."))
    a.announcements.put("Jau 22 valanda. Gal įjungti nakties režimą?")
    assert a.announce_pending() is True
    assert a.api.commands == ["taip"]
    assert a.api.states[-1][0] == "idle"


def test_plain_announcement_does_not_listen():
    a = assistant(loud(5) + quiet(40), SeqSTT("taip"))
    a.announcements.put("Primenu: išjungti orkaitę.")
    a.announce_pending()
    assert a.api.commands == [] and a.stt.calls == 0


def test_goodbye_ends_conversation_without_reply():
    frames = loud(5) + quiet(10) + loud(5) + quiet(40)
    a = assistant(frames, SeqSTT("Jarvis, koks oras?", "Ačiū!"))
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == ["koks oras?"]
    assert is_goodbye("ačiū, Jarvis") and is_goodbye("Gerai, ačiū.") and not is_goodbye("ačiū, o rytoj?")


def test_follow_up_ignores_other_voices():
    frames = loud(5) + quiet(10) + loud(5) + quiet(40)
    a = assistant(frames, SeqSTT("Jarvis, koks oras?", "o rytoj?"), verifier=Owner(True, False))
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == ["koks oras?"]
    assert a.stt.calls == 1  # svetimo balso net neatpažinome


class PlainSTT(SeqSTT):
    """SeqSTT + atpažinimas be užuominų (kaip WhisperSTT.transcribe_unprompted)."""

    def __init__(self, *texts, plain=()):
        super().__init__(*texts)
        self.plain = list(plain)

    def transcribe_unprompted(self, audio):
        return self.plain.pop(0) if self.plain else ""


class NearOwner(Owner):
    """Balsas žemiau ribos, bet netoli jos (tyliai kalbantis savininkas)."""

    def __init__(self, *answers, near=True):
        super().__init__(*answers)
        self.near = near

    def near_owner(self):
        return self.near


def test_quiet_owner_with_clear_wake_word_is_heard():
    stt = PlainSTT("Jarvis, paleisk siurblį", plain=["Džiarvis, paleisk siurblį"])
    a = assistant(loud(5) + quiet(30), stt, verifier=NearOwner(False))
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == ["paleisk siurblį"]


def test_quiet_voice_without_real_wake_word_is_ignored():
    # Užuomina „pasufleravo“ „Jarvis“, bet be jos girdisi tik televizoriaus tekstas
    stt = PlainSTT("Jarvis, šiandien žinios", plain=["šiandien vakaro žinios"])
    a = assistant(loud(5) + quiet(30), stt, verifier=NearOwner(False))
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == []


class CloseOwner(NearOwner):
    def close_to_owner(self):
        return True


def test_voice_just_below_limit_with_command_needs_no_second_check():
    # Per muziką Whisper be užuominos vardo neišgirdo, bet balsas visai prie ribos (0,42 prie 0,45)
    stt = PlainSTT("Jarvis, sustabdyk YouTube", plain=["Sustabdyk YouTube"])
    a = assistant(loud(5) + quiet(30), stt, verifier=CloseOwner(False))
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == ["sustabdyk YouTube"]


def test_voice_just_below_limit_without_command_still_checked():
    stt = PlainSTT("Jarvis.", plain=["Tai va."])
    a = assistant(loud(5) + quiet(30), stt, verifier=CloseOwner(False))
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == [] and a.api.states.count(("listening", "")) == 0


def test_far_from_owner_voice_is_not_even_transcribed():
    stt = PlainSTT("Jarvis, paleisk Raid")
    a = assistant(loud(5) + quiet(30), stt, verifier=NearOwner(False, near=False))
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == [] and stt.calls == 0


def test_follow_up_drops_wake_word_misheard_as_hint_name():
    frames = loud(5) + quiet(10) + loud(5) + quiet(40)
    stt = PlainSTT("Jarvis, paleisk siurblį", "Žalgiris pati lik iki 50", plain=["Džiarvis, patildyk iki 50"])
    a = assistant(frames, stt)
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == ["paleisk siurblį", "pati lik iki 50"]


def test_follow_up_keeps_real_question_about_zalgiris():
    frames = loud(5) + quiet(10) + loud(5) + quiet(40)
    stt = PlainSTT("Jarvis, koks oras?", "Žalgiris su kuo žais?", plain=["Žalgiris su kuo žais"])
    a = assistant(frames, stt)
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == ["koks oras?", "Žalgiris su kuo žais?"]


def test_name_mode_ignores_tv_voice():
    a = assistant(loud(5) + quiet(30), SeqSTT("Jarvis, paleisk Raid"), verifier=Owner(False))
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == [] and a.stt.calls == 0


def test_server_error_does_not_keep_listening():
    class Failing(ChatAPI):
        def command(self, text):
            self.commands.append(text)
            raise ServerError("limitas")

    a = assistant(loud(5) + quiet(10) + loud(5) + quiet(40), SeqSTT("Jarvis, koks oras?", "o rytoj?"), Failing())
    while a.mic.frames:
        a.step_name()
    assert a.api.commands == ["koks oras?"]


# ---------- vertimas balsu ----------

def test_translation_reply_spoken_in_its_language():
    a = assistant(loud(5) + quiet(30), SeqSTT("Jarvis, kaip angliškai labas?"),
                  ChatAPI(Answer("Hello", lang="en")), followup_s=0)
    while a.mic.frames:
        a.step_name()
    assert a.tts.said == [("Hello", "en")]


def test_live_interpreting_both_directions_until_stop():
    frames = loud(5) + quiet(10) + loud(5) + quiet(10) + loud(5) + quiet(10) + loud(5) + quiet(40)
    stt = SeqSTT("Jarvis, vertimo režimas", "Labas, kaip sekasi?", "I am fine, thanks", "Baik vertimą",
                 langs=["lt", "en", "lt"])
    api = ChatAPI(Answer("Vertimo režimas.", interpret="en"))
    a = assistant(frames, stt, api)
    while a.mic.frames:
        a.step_name()
    assert api.translations == [("Labas, kaip sekasi?", "en", "lt"), ("I am fine, thanks", "lt", "en")]
    assert a.tts.said == [("Vertimo režimas.", None), ("[en] Labas, kaip sekasi?", "en"),
                          ("[lt] I am fine, thanks", None), ("Baigiu vertimą.", None)]
    assert api.commands == ["vertimo režimas"]  # vertimo metu frazės nėra komandos


# ---------- balso atspaudas ----------

class FakeExtractor:
    """„Atspaudas“ – garso dažnis: 200 Hz savininkas, 900 Hz televizorius."""

    def create_stream(self):
        return FakeStream()

    def compute(self, stream):
        spectrum = np.abs(np.fft.rfft(stream.audio))
        v = np.zeros(8)
        v[min(7, int(np.argmax(spectrum) * 16000 / len(stream.audio) / 125))] = 1.0
        return v.tolist()


class FakeStream:
    def accept_waveform(self, rate, audio):
        self.audio = audio

    def input_finished(self):
        pass


def tone(freq, seconds=2.0):
    t = np.arange(int(16000 * seconds)) / 16000
    return (8000 * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def test_speaker_check_accepts_owner_rejects_others(tmp_path):
    check = SpeakerCheck(tmp_path / "voiceprint.npy", 0.5, extractor=FakeExtractor())
    assert check.is_owner(tone(900))  # kol balsas neįrašytas – visi
    check.enroll([tone(200), tone(210)])
    assert check.is_owner(tone(205)) and not check.is_owner(tone(900))
    assert check.is_owner(tone(900, 0.2))  # per trumpa spręsti
    assert SpeakerCheck(tmp_path / "voiceprint.npy", 0.5, enabled=False, extractor=FakeExtractor()).is_owner(tone(900))


def test_speaker_check_tells_how_far_below_limit(tmp_path):
    check = SpeakerCheck(tmp_path / "voiceprint.npy", 0.5, extractor=FakeExtractor())
    check.enroll([tone(200), tone(210)])
    assert check.is_owner(tone(205)) and not check.near_owner()
    assert not check.is_owner(tone(900)) and check.last_gap > 0
    check.last_gap = 0.1
    assert check.near_owner()
    check.last_gap = 0.4
    assert not check.near_owner()
    check.last_gap = 0.1
    assert check.close_to_owner()
    check.last_gap = 0.2
    assert check.near_owner() and not check.close_to_owner()


def test_speaker_check_survives_model_errors(tmp_path):
    class Broken(FakeExtractor):
        def compute(self, stream):
            raise RuntimeError("onnx")

    good = SpeakerCheck(tmp_path / "v.npy", 0.5, extractor=FakeExtractor())
    good.enroll([tone(200)])
    assert SpeakerCheck(tmp_path / "v.npy", 0.5, extractor=Broken()).is_owner(tone(900))


def test_conversation_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_FOLLOWUP_S", "0")
    monkeypatch.setenv("JARVIS_SPEAKER_CHECK", "0")
    vs = load_voice_settings(tmp_path / "nera.env")
    assert vs.followup_s == 0 and vs.speaker_check is False and vs.voiceprint.name == "voiceprint.npy"


def test_long_noisy_phrase_checks_parts_of_it(tmp_path):
    """Televizorius fone „praskiedžia“ jūsų balsą ilgoje frazėje – tikrinamos ir atskiros jos dalys."""
    from jarvis.voice.speaker import SAMPLE_RATE

    class PartCheck(SpeakerCheck):
        def score(self, audio):  # „savininko“ mėginiai = 1000
            return 0.7 * float(np.mean(audio == 1000))

    check = PartCheck(tmp_path / "v.npy", 0.45, extractor=FakeExtractor())
    np.save(tmp_path / "v.npy", np.ones(8, dtype=np.float32))
    owner = np.full(6 * SAMPLE_RATE, 1000, dtype=np.int16)
    tv = np.full(6 * SAMPLE_RATE, 7, dtype=np.int16)
    assert check.is_owner(np.concatenate([owner, tv]))  # visa frazė 0,35, bet pirma pusė 0,7
    assert not check.is_owner(np.concatenate([tv, tv]))  # vien televizorius – ne
    # visai nepanaši frazė dalimis nebetikrinama (kad televizorius nepraeitų per atsitiktinę dalį)
    little = np.concatenate([np.full(2 * SAMPLE_RATE, 1000, dtype=np.int16), np.full(10 * SAMPLE_RATE, 7, dtype=np.int16)])
    assert not check.is_owner(little)
