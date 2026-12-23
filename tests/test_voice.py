from __future__ import annotations

import json
import time

import httpx
import numpy as np
import pytest

from jarvis.config import ConfigError, Settings
from jarvis.voice.assistant import NOT_HEARD, VoiceAssistant
from jarvis.voice.audio import FRAME, Endpointer, chime
from jarvis.voice.client import JarvisAPI, ServerError
from jarvis.voice.settings import load_voice_settings
from jarvis.voice.stt import PROMPT, clean
from jarvis.voice.tts import speakable

from .test_jarvis import TOKEN, client  # noqa: F401  (fixture)

AUTH = {"Authorization": f"Bearer {TOKEN}"}


def quiet(n=1):
    return [np.zeros(FRAME, dtype=np.int16) for _ in range(n)]


def loud(n=1):
    t = np.arange(FRAME) / 16000
    return [(3000 * np.sin(2 * np.pi * 200 * t)).astype(np.int16) for _ in range(n)]


# ---------- kalbos pabaigos aptikimas ----------

def test_endpointer_stops_after_silence_following_speech():
    ep = Endpointer(silence_ms=400)
    frames = quiet(3) + loud(10) + quiet(10)
    for i, f in enumerate(frames):
        if ep.feed(f):
            break
    assert ep.heard_speech
    assert i == 3 + 10 + 5 - 1  # 400 ms = 5 kadrai po 80 ms
    assert ep.audio().size == (i + 1) * FRAME


def test_endpointer_gives_up_when_nobody_speaks():
    ep = Endpointer(wait_s=0.8)
    stops = [ep.feed(f) for f in quiet(10)]
    assert stops.index(True) == 9 and not ep.heard_speech


def test_endpointer_has_hard_limit():
    ep = Endpointer(max_s=1.6)
    stops = [ep.feed(f) for f in loud(30)]
    assert stops.index(True) == 19


def test_endpointer_adapts_to_background_noise():
    ep = Endpointer()
    for f in loud(200):  # triukšmingas kambarys
        ep.calibrate(f)
    assert ep.threshold > 3000  # toks pat garsas nebelaikomas kalba


def test_chime_is_short_int16():
    c = chime()
    assert c.dtype == np.int16 and 0 < c.size < 24000


# ---------- balso ciklas ----------

class FakeAPI:
    def __init__(self, reply="Paleidžiu Raid: Shadow Legends.", error=None):
        self.reply, self.error = reply, error
        self.states: list[tuple] = []
        self.commands: list[str] = []

    def state(self, state, text="", duration_ms=None):
        self.states.append((state, text, duration_ms))

    def command(self, text):
        self.commands.append(text)
        if self.error:
            raise ServerError(self.error)
        return self.reply


class FakeMic:
    def __init__(self, frames):
        self.frames = list(frames)

    def read(self):
        return self.frames.pop(0) if self.frames else np.zeros(FRAME, dtype=np.int16)

    def drain(self):
        pass


class FakeWake:
    def __init__(self, hits=()):
        self.hits = set(hits)
        self.n = 0
        self.resets = 0

    def heard(self, frame):
        self.n += 1
        return self.n in self.hits

    def reset(self):
        self.resets += 1


class FakeSTT:
    def __init__(self, text="paleisk raid"):
        self.text = text
        self.calls = 0

    def transcribe(self, audio):
        self.calls += 1
        assert audio.dtype == np.int16 and audio.size > 0
        return self.text


class FakeTTS:
    def __init__(self, fail=False):
        self.fail = fail
        self.said: list[str] = []

    def synthesize(self, text):
        if self.fail:
            raise OSError("nėra interneto")
        self.said.append(text)
        return b"mp3"


class FakeSpeaker:
    def __init__(self):
        self.played = []

    def play_pcm(self, samples, rate):
        self.played.append((len(samples), rate))


def make(api=None, frames=None, stt=None, tts=None, wake=None):
    frames = frames if frames is not None else loud(5) + quiet(20)
    return VoiceAssistant(
        api or FakeAPI(), FakeMic(frames), wake or FakeWake(), stt or FakeSTT(), tts or FakeTTS(),
        FakeSpeaker(), Endpointer(silence_ms=400),
        decode=lambda data: (np.zeros(48000, dtype=np.int16), 24000),
    )


def test_turn_goes_through_hud_states_and_speaks_reply():
    a = make()
    assert a.turn() == "paleisk raid"
    assert a.api.commands == ["paleisk raid"]
    assert [s[0] for s in a.api.states] == ["listening", "thinking", "speaking", "idle"]
    assert a.api.states[2] == ("speaking", "Paleidžiu Raid: Shadow Legends.", 2000)
    assert a.tts.said == ["Paleidžiu Raid: Shadow Legends."]
    assert a.speaker.played[-1] == (48000, 24000)
    assert a.wake.resets == 1  # kad Jarvis neišsižadintų nuo savo balso


def test_silence_returns_to_idle_without_asking_claude():
    a = make(frames=quiet(200))
    assert a.turn() is None
    assert a.stt.calls == 0 and a.api.commands == []
    assert [s[0] for s in a.api.states] == ["listening", "idle"]


def test_unrecognised_speech_is_answered_politely():
    a = make(stt=FakeSTT(""))
    a.turn()
    assert a.api.commands == []
    assert a.tts.said == [NOT_HEARD]


def test_server_error_is_spoken_and_shown():
    a = make(api=FakeAPI(error="Claude (Pro planas) klaida: limitas"))
    a.turn()
    assert any(s[0] == "error" and "limitas" in s[1] for s in a.api.states)
    assert a.api.states[-1][0] == "idle"


def test_reply_still_shown_when_voice_fails():
    a = make(tts=FakeTTS(fail=True))
    a.turn()
    assert ("speaking", "Paleidžiu Raid: Shadow Legends.", None) in a.api.states


def test_step_waits_for_wake_word():
    a = make(frames=quiet(3) + loud(5) + quiet(20), wake=FakeWake(hits={3}))
    assert a.step() is False and a.step() is False
    assert a.api.commands == []
    assert a.step() is True
    assert a.api.commands == ["paleisk raid"]


# ---------- serverio klientas ----------

def settings():
    return Settings(token=TOKEN, brain="pro", model="m", host="127.0.0.1", port=8765,
                    apps_file=None, log_file=None)


def test_api_sends_token_and_reads_reply():
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.path == "/command":
            return httpx.Response(200, json={"reply": "Taip.", "actions": []})
        return httpx.Response(200, json={})

    api = JarvisAPI(settings(), transport=httpx.MockTransport(handler))
    assert api.command("labas").text == "Taip."
    api.state("speaking", "Taip.", 1500)
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in seen)
    assert json.loads(seen[1].content) == {"state": "speaking", "text": "Taip.", "duration_ms": 1500}


def test_api_error_detail_becomes_server_error():
    api = JarvisAPI(settings(), transport=httpx.MockTransport(
        lambda r: httpx.Response(502, json={"detail": "Claude klaida"})))
    with pytest.raises(ServerError, match="Claude klaida"):
        api.command("labas")


def test_api_state_ignores_unreachable_server():
    def boom(req):
        raise httpx.ConnectError("nėra")

    JarvisAPI(settings(), transport=httpx.MockTransport(boom)).state("idle")


def test_server_passes_speaking_duration_to_hud(client):  # noqa: F811
    r = client.post("/state", json={"state": "speaking", "text": "Taip", "duration_ms": 2100}, headers=AUTH)
    assert r.json() == {"state": "speaking", "text": "Taip", "duration_ms": 2100}
    assert client.post("/state", json={"state": "idle", "duration_ms": -1}, headers=AUTH).status_code == 422


# ---------- smulkmenos ----------

def test_speakable_removes_markdown_and_links():
    assert speakable("**Gerai**. Žr. [čia](https://x.lt) 😀 `kodas`") == "Gerai. Žr. čia kodas"


def test_whisper_prompt_echo_is_ignored():
    assert clean(f"  {PROMPT} ") == ""
    assert clean(" Paleisk   Raid ") == "Paleisk Raid"
    assert clean("Pokalbis su asistentu.") == ""  # tikri Whisper „aidai“ iš logų
    assert clean("Korbis su asistentu.") == ""
    assert clean("Klausimai apie kompiuterį, programas ir...") == ""  # atsarginės užuominos aidas
    assert clean("Šnekamoji lietuvių kalba.") == ""
    assert clean("Atidaryk programas kompiuteryje") == "Atidaryk programas kompiuteryje"
    assert clean("Puikiai. Pokalbis neblogai dirbi") == "Puikiai. Pokalbis neblogai dirbi"


def test_voice_settings_defaults_are_free(monkeypatch, tmp_path):
    for k in ("JARVIS_TTS_VOICE", "JARVIS_WAKE_THRESHOLD", "JARVIS_WHISPER_MODEL"):
        monkeypatch.delenv(k, raising=False)
    vs = load_voice_settings(tmp_path / "nera.env")
    assert vs.tts_voice == "lt-LT-LeonasNeural"
    assert vs.wake_model == "hey_jarvis"
    monkeypatch.setenv("JARVIS_WAKE_THRESHOLD", "2")
    with pytest.raises(ConfigError):
        load_voice_settings(tmp_path / "nera.env")


# ---------- /voice ir /speak (telefonui) ----------

import io  # noqa: E402
import wave  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from jarvis.brain import Brain  # noqa: E402
from jarvis.server import create_app  # noqa: E402
from jarvis.voice.service import VoiceService  # noqa: E402

from .test_jarvis import FakeClaude, Recorder, make_settings, resp, text  # noqa: E402


def wav(samples: np.ndarray, rate=16000, channels=1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.astype(np.int16).tobytes())
    return buf.getvalue()


@pytest.fixture
def vclient(tmp_path, apps, log):
    stt, tts = FakeSTT("paleisk raid"), FakeTTS()
    launcher = Recorder().launcher(apps)
    brain = Brain(FakeClaude([resp("end_turn", text("Taip."))]), "m", launcher, log)
    c = TestClient(create_app(make_settings(tmp_path), brain=brain, log=log, launcher=launcher,
                              voice=VoiceService(stt, tts)))
    c.stt, c.tts = stt, tts
    return c


def test_voice_endpoint_transcribes_and_runs_command(vclient):
    r = vclient.post("/voice", content=wav(loud(10)[0]), headers={**AUTH, "Content-Type": "audio/wav"})
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "paleisk raid"
    assert body["reply"].startswith("Paleidžiu")
    assert body["actions"][0]["app_id"] == "raid"


def test_voice_endpoint_rejects_wrong_format(vclient):
    r = vclient.post("/voice", content=wav(loud(1)[0], rate=44100), headers=AUTH)
    assert r.status_code == 400 and "16 kHz" in r.json()["detail"]
    assert vclient.post("/voice", content=b"ne wav", headers=AUTH).status_code == 400


def test_voice_endpoint_when_nothing_recognised(vclient):
    vclient.stt.text = ""
    r = vclient.post("/voice", content=wav(quiet(5)[0]), headers=AUTH)
    assert r.json() == {"text": "", "reply": NOT_HEARD, "actions": [], "duplicate": False}


# ---------- /hear ir pasikartojančios komandos (telefonas + kompiuteris) ----------

@pytest.mark.parametrize("said, addressed, command", [
    ("Jarvis, paleisk Raid.", True, "paleisk Raid."),
    ("Hey Jarvis", True, ""),
    ("paleisk raid", False, ""),
    ("", False, ""),
])
def test_hear_only_reports_whether_phrase_is_for_jarvis(vclient, said, addressed, command):
    vclient.stt.text = said
    r = vclient.post("/hear", content=wav(loud(10)[0]), headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"text": said, "addressed": addressed, "command": command, "owner": True}
    assert vclient.get("/state", headers=AUTH).json()["state"] == "idle"  # HUD nepakito, nieko nevykdė


def test_same_command_from_phone_and_pc_runs_once(vclient):
    first = vclient.post("/command", json={"text": "Paleisk Raid"}, headers=AUTH).json()
    second = vclient.post("/command", json={"text": "paleisk raid."},
                          headers={**AUTH, "X-Jarvis-Source": "phone"}).json()
    assert first["duplicate"] is False and first["actions"]
    assert second["duplicate"] is True and second["actions"] == []
    assert second["reply"] == first["reply"]


def test_same_source_may_repeat_command(vclient):
    a = vclient.post("/command", json={"text": "paleisk raid"}, headers=AUTH).json()
    b = vclient.post("/command", json={"text": "paleisk raid"}, headers=AUTH).json()
    assert a["duplicate"] is False and b["duplicate"] is False


def test_duplicate_guard_forgets_after_window():
    from jarvis.server import DuplicateGuard

    now = [0.0]
    g = DuplicateGuard(window_s=8, clock=lambda: now[0])
    assert g.claim("paleisk raid", "pc") is None
    g.done("paleisk raid", "pc", None)
    assert g.claim("Paleisk Raid!", "phone") is not None
    now[0] = 9.0
    assert g.claim("paleisk raid", "phone") is None


def test_duplicate_guard_catches_misheard_copy():
    """Telefonas užrašė „Pagliauas ka Raid“, kompiuteris – „Paleisk Raid“: tas pats sakinys, vykdoma kartą."""
    from jarvis.server import DuplicateGuard

    g = DuplicateGuard(window_s=8, clock=lambda: 0.0)
    assert g.claim("Pagliauas ka Raid.", "phone") is None
    assert g.claim("Paleisk Raid.", "pc") is not None
    assert g.claim("garsiau", "phone") is None
    assert g.claim("tyliau", "pc") is None  # skirtingos komandos nesujungiamos


def test_speak_returns_mp3(vclient):
    r = vclient.post("/speak", json={"text": "Laba diena."}, headers=AUTH)
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"
    assert r.content == b"mp3" and vclient.tts.said == ["Laba diena."]


def test_speak_tells_phone_which_voice(tmp_path, apps, log):
    from jarvis.voice.tts import EdgeTTS

    tts = EdgeTTS(cache_dir=None, fetch=lambda t: b"mp3", fx=True, apply_fx=lambda d: d + b"+fx")
    launcher = Recorder().launcher(apps)
    brain = Brain(FakeClaude([resp("end_turn", text("Taip."))]), "m", launcher, log)
    c = TestClient(create_app(make_settings(tmp_path), brain=brain, log=log, launcher=launcher,
                              voice=VoiceService(FakeSTT(""), tts)))
    r = c.post("/speak", json={"text": "Laba diena."}, headers=AUTH)
    assert r.content == b"mp3+fx" and r.headers["x-jarvis-voice"] == tts.voice_id


@pytest.mark.parametrize("path", ["/voice", "/speak"])
def test_voice_endpoints_need_token(vclient, path):
    assert vclient.post(path, content=b"x").status_code == 401


# ---------- atsparumas klaidoms ----------

from jarvis.voice.assistant import STT_FAILED  # noqa: E402
from jarvis.voice.stt import WhisperSTT  # noqa: E402


class FakeWhisper:
    def __init__(self, device, fail_on_gpu=True):
        self.device, self.fail_on_gpu = device, fail_on_gpu

    def transcribe(self, samples, **kw):
        if self.device != "cpu" and self.fail_on_gpu:
            raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
        seg = type("S", (), {"text": " paleisk raid", "no_speech_prob": 0.0})
        return iter([seg]), None


def test_whisper_falls_back_to_cpu_when_cuda_missing():
    loads = []

    def loader(model, device, compute):
        loads.append(device)
        return FakeWhisper(device)

    stt = WhisperSTT("m", "auto", "int8", loader=loader)
    assert loads == ["auto", "cpu"] and stt.device == "cpu"
    assert stt.transcribe(loud(5)[0]) == "paleisk raid"


def test_whisper_keeps_working_gpu():
    loads = []
    stt = WhisperSTT("m", "auto", "int8", loader=lambda m, d, c: loads.append(d) or FakeWhisper(d, False))
    assert loads == ["auto"] and stt.device == "auto"


class BrokenSTT:
    def transcribe(self, audio):
        raise RuntimeError("bum")


def test_stt_crash_is_spoken_and_assistant_keeps_listening():
    a = make(stt=BrokenSTT())
    assert a.turn() is None
    assert a.tts.said == [STT_FAILED]
    assert a.api.states[-1][0] == "idle"


def test_run_survives_errors(monkeypatch):
    a = make()
    calls = {"n": 0}

    def step():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("bum")
        raise KeyboardInterrupt

    monkeypatch.setattr(a, "step", step)
    monkeypatch.setattr("jarvis.voice.assistant.time.sleep", lambda s: None)
    with pytest.raises(KeyboardInterrupt):
        a.run()
    assert calls["n"] == 2


# ---------- greitis: balso talpykla ----------

from jarvis.voice.tts import EdgeTTS  # noqa: E402


def test_tts_cache_skips_second_download(tmp_path):
    calls = []
    tts = EdgeTTS(cache_dir=tmp_path, fetch=lambda t: calls.append(t) or b"mp3:" + t.encode())
    assert tts.synthesize("Paleidžiu Raid.") == "mp3:Paleidžiu Reid.".encode()
    assert tts.synthesize("**Paleidžiu Raid.**") == "mp3:Paleidžiu Reid.".encode()
    assert calls == ["Paleidžiu Reid."]


def test_tts_cache_depends_on_voice_and_skips_long_text(tmp_path):
    calls = []
    fetch = lambda t: calls.append(t) or b"x"  # noqa: E731
    EdgeTTS(cache_dir=tmp_path, fetch=fetch).synthesize("Labas")
    EdgeTTS("lt-LT-OnaNeural", cache_dir=tmp_path, fetch=fetch).synthesize("Labas")
    long = "ilgas " * 60
    tts = EdgeTTS(cache_dir=tmp_path, fetch=fetch)
    tts.synthesize(long)
    tts.synthesize(long)
    assert len(calls) == 4


def test_tts_warm_stops_quietly_without_internet(tmp_path):
    def offline(t):
        raise OSError("nėra interneto")

    EdgeTTS(cache_dir=tmp_path, fetch=offline).warm(["a", "b"])


def test_whisper_beam_size_is_configurable():
    seen = {}

    class W(FakeWhisper):
        def transcribe(self, samples, **kw):
            seen.update(kw)
            return super().transcribe(samples, **kw)

    stt = WhisperSTT("m", "cpu", "int8", beam_size=1, loader=lambda m, d, c: W(d))
    stt.transcribe(loud(2)[0])
    assert seen["beam_size"] == 1


# ---------- pažadinimas vien žodžiu „Jarvis“ ----------

from jarvis.voice.assistant import split_wake  # noqa: E402
from jarvis.voice.audio import Segmenter  # noqa: E402


@pytest.mark.parametrize("text,command", [
    ("Jarvis, paleisk Raid.", "paleisk Raid."),
    ("Džarvis uždaryk Raid", "uždaryk Raid"),
    ("Hey Jarvis, kiek valandų?", "kiek valandų?"),
    ("Labas, Jarvis.", ""),
    ("Jarvis.", ""),
    ("jarvisai, koks oras?", "koks oras?"),
])
def test_split_wake_finds_name_and_command(text, command):
    assert split_wake(text) == command


@pytest.mark.parametrize("text", [
    "Paleisk Raid", "Vakar žiūrėjau filmą apie Jarvis", "Mano draugas Jarvis", "", "Pokalbis su asistentu",
])
def test_split_wake_ignores_other_speech(text):
    assert split_wake(text) is None


def test_segmenter_returns_phrase_after_silence_with_preroll():
    seg = Segmenter(silence_ms=400, preroll_frames=2)
    outs = [seg.feed(f) for f in quiet(5) + loud(6) + quiet(5)]
    phrases = [o for o in outs if o is not None]
    assert len(phrases) == 1
    assert phrases[0].size == (2 + 6 + 5) * FRAME
    assert [i for i, o in enumerate(outs) if o is not None] == [5 + 6 + 5 - 1]


def test_segmenter_drops_clicks():
    seg = Segmenter(silence_ms=400, min_speech_ms=240)
    assert all(seg.feed(f) is None for f in loud(1) + quiet(10))


class SeqSTT:
    def __init__(self, *texts):
        self.texts = list(texts)

    def transcribe(self, audio):
        return self.texts.pop(0) if self.texts else ""


def run_name(a, frames_n=60):
    hits = 0
    for _ in range(frames_n):
        hits += a.step_name()
    return hits


def test_name_mode_runs_command_said_in_one_go():
    a = make(frames=loud(5) + quiet(30), stt=SeqSTT("Jarvis, paleisk Raid."))
    assert run_name(a, 20) == 1
    assert a.api.commands == ["paleisk Raid."]
    assert [s[0] for s in a.api.states] == ["thinking", "speaking", "idle"]
    assert a.speaker.played == [(48000, 24000)]  # be signalo, iškart atsakymas


def test_name_mode_only_name_waits_for_command():
    a = make(frames=loud(5) + quiet(12) + loud(5) + quiet(30), stt=SeqSTT("Jarvis.", "kiek valandų"))
    assert run_name(a, 20) == 1
    assert a.api.commands == ["kiek valandų"]
    assert [s[0] for s in a.api.states] == ["listening", "thinking", "speaking", "idle"]


def test_name_mode_ignores_other_talk_without_touching_hud():
    a = make(frames=loud(5) + quiet(30), stt=SeqSTT("Vakar buvo šalta."))
    assert run_name(a, 30) == 0
    assert a.api.commands == [] and a.api.states == []


def test_wake_mode_setting(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_WAKE", "name")
    assert load_voice_settings(tmp_path / "nera.env").wake_mode == "name"
    monkeypatch.setenv("JARVIS_WAKE", "kazkas")
    with pytest.raises(ConfigError):
        load_voice_settings(tmp_path / "nera.env")


def test_on_gpu_reads_real_device():
    class M(FakeWhisper):
        pass

    def loader(model, device, compute):
        m = M(device, fail_on_gpu=False)
        m.model = type("C", (), {"device": "cpu"})()  # „auto“ be vaizdo plokštės
        return m

    assert WhisperSTT("m", "auto", "int8", loader=loader).on_gpu is False
    assert WhisperSTT("m", "cpu", "int8", loader=loader).on_gpu is False


def test_duplicate_command_from_phone_is_not_spoken_twice():
    api = JarvisAPI(settings(), transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"reply": "Paleidžiu Raid.", "actions": [], "duplicate": True})))
    assert api.command("paleisk raid") is None
    a = make(api=FakeAPI(reply=None), stt=SeqSTT("Jarvis, paleisk Raid."))
    run_name(a, 20)
    assert a.tts.said == [] and a.api.states[-1][0] == "idle"


# ---------- priminimai balsu ----------

def test_assistant_speaks_pending_announcements_between_commands():
    a = make()
    assert a.announce_pending() is False
    a.announcements.put("Primenu: išjungti orkaitę.")
    assert a.announce_pending() is True
    assert a.tts.said == ["Primenu: išjungti orkaitę."]
    assert [s[0] for s in a.api.states] == ["speaking", "idle"]
    assert a.wake.resets == 1


def test_api_reads_announcements_and_survives_errors():
    def handler(req: httpx.Request):
        assert req.url.params["after"] == "3"
        return httpx.Response(200, json={"last_id": 5, "items": [{"id": 4, "text": "A"}, {"id": 5, "text": "B"}]})

    assert JarvisAPI(settings(), transport=httpx.MockTransport(handler)).announcements(3) == (5, ["A", "B"])

    def boom(req):
        raise httpx.ConnectError("nėra")

    assert JarvisAPI(settings(), transport=httpx.MockTransport(boom)).announcements(3) == (3, [])


def test_hotwords_include_extra_words_from_env(monkeypatch):
    from jarvis.voice.stt import hotwords

    monkeypatch.setenv("JARVIS_STT_HOTWORDS", "Plarium Samoška")
    assert "Siurbikas" in hotwords() and "Plarium" in hotwords().split()
    assert "Jarvis" not in hotwords()  # kitaip triukšme kiltų netikri pažadinimai
    words = hotwords(["Raid: Shadow Legends", "Jarvis", "Samoška"]).split()
    assert {"Samoška", "Go3", "Raid:", "Shadow"} <= set(words) and "Žalgiris" not in words
    assert "Jarvis" not in words and words.count("Samoška") == 1  # be pasikartojimų
    assert len(hotwords(["žodis%d" % n for n in range(200)]).split()) == 60


class SlowAPI(FakeAPI):
    def __init__(self, delay, **kw):
        super().__init__(**kw)
        self.delay = delay

    def command(self, text):
        time.sleep(self.delay)
        return super().command(text)


def test_slow_answer_says_thinking_first():
    """Kol Claude galvoja, Jarvis pasako „Galvoju.“ (ar „Minutėlę.“ ir pan.) – žmogus žino, kad buvo išgirstas."""
    from jarvis.activity import THINKING_DOING

    a = make(api=SlowAPI(0.3))
    a.thinking_after_s = 0.05
    assert a.ask("koks rytoj oras") is True
    assert a.tts.said[0] in THINKING_DOING.say and a.tts.said[-1] == "Paleidžiu Raid: Shadow Legends."
    assert a.api.states[0][0] == "thinking"  # užpildas nerodomas kaip „kalbu“


class BusyAPI(SlowAPI):
    """Serveris praneša, ką daro: pirma ieško internete, tada žiūri į ekraną."""

    def __init__(self, delay, steps, **kw):
        super().__init__(delay, **kw)
        self.steps = steps
        self.started = 0.0

    def command(self, text):
        self.started = time.monotonic()
        return super().command(text)

    def activity(self):
        elapsed = time.monotonic() - self.started if self.started else 0
        seq, text = 0, ""
        for i, (after, step) in enumerate(self.steps, 1):
            if elapsed >= after:
                seq, text = i, step
        return seq, text


def test_slow_answer_says_what_jarvis_is_doing(monkeypatch):
    import jarvis.voice.assistant as va

    monkeypatch.setattr(va, "ACTIVITY_POLL_S", 0.02)
    monkeypatch.setattr(va, "ACTIVITY_GAP_S", 0.05)
    from jarvis.activity import doing_for

    a = make(api=BusyAPI(0.5, [(0.0, "Ieškau internete."), (0.2, "Žiūriu į ekraną.")]))
    a.thinking_after_s = 0.05
    a.ask("kas naujo")
    assert a.tts.said[0] in doing_for("web_search").say
    assert a.tts.said[1] in doing_for("look_at_screen").say
    assert a.tts.said[-1] == "Paleidžiu Raid: Shadow Legends."


def test_thinking_phrases_vary_and_prefer_ready_ones():
    """Ne visą laiką „Galvoju.“: kas kartą kita frazė, ir pirmiausia tos, kurios jau įgarsintos (skamba iškart)."""
    import random

    from jarvis.activity import THINKING, THINKING_DOING, Picker

    p = Picker(rng=random.Random(1))
    said = [p.pick(THINKING_DOING.say) for _ in range(6)]
    assert len(set(said)) == 6  # šešis kartus iš eilės – vis kita
    ready = {"Galvoju.", "Minutėlę."}
    p = Picker(lambda ph: ph in ready, rng=random.Random(2))
    said = [p.pick(THINKING_DOING.say) for _ in range(4)]
    assert set(said) <= ready and said[0] != said[1]
    # dar niekas neįgarsinta – pagrindinė frazė (ji įgarsinama pirmoji)
    assert Picker(lambda ph: False).pick(THINKING_DOING.say) == THINKING


def test_repeated_search_and_long_wait_say_what_jarvis_does(monkeypatch):
    """Antra paieška – „Tikrinu dar vieną šaltinį.“, ilgai užtrukus – „Dar ieškau.“, o ne „Vis dar galvoju.“"""
    import jarvis.voice.assistant as va
    from jarvis.activity import doing_for

    monkeypatch.setattr(va, "ACTIVITY_POLL_S", 0.02)
    monkeypatch.setattr(va, "ACTIVITY_GAP_S", 0.05)
    monkeypatch.setattr(va, "ACTIVITY_REPEAT_GAP_S", 0.1)
    monkeypatch.setattr(va, "STILL_THINKING_AFTER_S", 0.25)
    search = doing_for("web_search")

    class Again(BusyAPI):
        def activity(self):
            elapsed = time.monotonic() - self.started if self.started else 0
            return (2, "Ieškau internete.") if elapsed >= 0.15 else (1, "Ieškau internete.")

    a = make(api=Again(0.6, []))
    a.thinking_after_s = 0.05
    a.ask("kas naujo")
    fillers = a.tts.said[:-1]
    assert fillers[0] in search.say and fillers[1] in search.again and fillers[2] in search.still
    assert len(set(fillers)) == len(fillers)


def test_server_activity_reports_what_jarvis_does(vclient):
    """/activity: ir „ar užimtas“ (prižiūrėtojui), ir ką daro (balso klientui) – anksčiau du maršrutai
    tuo pačiu adresu, o antrasis niekada nesuveikdavo, todėl Jarvis sakydavo tik „Galvoju.“"""
    data = vclient.get("/activity", headers=AUTH).json()
    assert {"busy", "idle_s", "seq", "text"} <= set(data)
    assert "phrases" not in data  # tik galvoja


def test_server_activity_sends_phrase_variants_for_phone(tmp_path, apps, log):
    """Telefonas frazių sąrašų neturi: /activity kartu atsiunčia dabartinio veiksmo variantus."""
    from jarvis.activity import doing_of, phrase_for

    launcher = Recorder().launcher(apps)
    brain = Brain(FakeClaude([resp("end_turn", text("Taip."))]), "m", launcher, log)
    brain.activity = None
    c = TestClient(create_app(make_settings(tmp_path), brain=brain, log=log, launcher=launcher,
                              voice=VoiceService(FakeSTT(""), FakeTTS())))
    brain.activity(phrase_for("web_search"))
    data = c.get("/activity", headers=AUTH).json()
    search = doing_of(data["text"])
    assert data["phrases"] == {"say": list(search.say), "again": list(search.again), "still": list(search.still)}


def test_activity_counts_repeats_and_warms_all_variants():
    from jarvis.activity import THINKING, Activity, all_phrases, doing_of, phrase_for

    act = Activity()
    act.set(phrase_for("web_search"))
    first = act.snapshot()["seq"]
    act.set(phrase_for("WebSearch"))  # antra paieška – tas pats tekstas, bet naujas veiksmas
    assert act.snapshot() == {"seq": first + 1, "text": "Ieškau internete."}
    act.reset()
    act.reset()
    assert act.snapshot() == {"seq": first + 2, "text": ""}
    phrases = all_phrases()
    assert phrases[0] == THINKING and "Ieškau internete." in phrases[:10]
    assert "Tikrinu dar vieną šaltinį." in phrases and len(phrases) == len(set(phrases))
    assert doing_of("Ieškau internete.").again and doing_of("Kažkas naujo.").say == ("Kažkas naujo.",)
    assert phrase_for("mcp__jarvis__computer") == "Valdau kompiuterį."


def test_unfinished_sentence_waits_for_the_rest():
    from jarvis.voice.assistant import unfinished

    assert unfinished("paleisk naujausią Samoškos video ir")
    assert unfinished("atidaryk tą, kur ee")
    assert unfinished("surask man,")
    assert not unfinished("paleisk Raid")
    assert not unfinished("koks rytoj oras?")


def test_fast_answer_has_no_filler():
    a = make()
    a.ask("paleisk raid")
    assert a.tts.said == ["Paleidžiu Raid: Shadow Legends."]


def test_long_answer_starts_speaking_after_first_sentence():
    from jarvis.voice.assistant import split_sentences

    text = ("Rytoj Vilniuje bus šalta ir snigs. Naktį iki minus šešių laipsnių, dieną apie minus du, "
            "vakare vėjas sustiprės.")
    first, rest = split_sentences(text)
    assert first == "Rytoj Vilniuje bus šalta ir snigs." and rest.startswith("Naktį")
    assert split_sentences("Paleidžiu Raid. Sėkmės.") == ["Paleidžiu Raid. Sėkmės."]
    long = ("Žalgiris šį sezoną laimėjo aštuonerias rungtynes. Makabi žaidžia nepastoviai. "
            "Vis dėlto aš statyčiau už Žalgirį, ypač namuose.")
    # pirmas sakinys – atskirai (greita pradžia), likusieji – viena užklausa, o ne po vieną kiekvienam
    assert split_sentences(long) == ["Žalgiris šį sezoną laimėjo aštuonerias rungtynes.",
                                     "Makabi žaidžia nepastoviai. Vis dėlto aš statyčiau už Žalgirį, ypač namuose."]
    many = " ".join(f"Tai yra ilgas {n}-as sakinys apie krepšinio rungtynes ir jų rezultatus." for n in range(12))
    parts = split_sentences(many)
    assert 2 < len(parts) < 6 and all(len(p) < 400 for p in parts)
    a = make(api=FakeAPI(reply=text))
    a.ask("koks oras")
    assert a.tts.said == [first, rest] and len(a.speaker.played) == 2
    assert [s[0] for s in a.api.states] == ["speaking", "speaking"]


def test_voice_client_command_does_not_show_speaking_early(vclient):
    """Kompiuterio balso klientas „kalbu“ praneša pats, kai garsas tikrai prasideda."""
    vclient.post("/command", json={"text": "paleisk raid"}, headers={**AUTH, "X-Jarvis-Source": "voice"})
    assert vclient.get("/state", headers=AUTH).json()["state"] != "speaking"
    vclient.post("/command", json={"text": "uždaryk raid"}, headers=AUTH)
    assert vclient.get("/state", headers=AUTH).json()["state"] == "speaking"


def test_loud_short_phrase_is_levelled_and_thinking_is_quieter():
    """„Galvoju.“ Gemini kartais įgarsina beveik dvigubai garsiau – įrašai suvienodinami."""
    from jarvis.voice.assistant import TARGET_RMS, THINKING_GAIN, level

    t = np.arange(24000) / 24000
    loud = (0.7 * np.sin(2 * np.pi * 200 * t) * 32767).astype(np.int16)
    quiet = (0.1 * np.sin(2 * np.pi * 200 * t) * 32767).astype(np.int16)

    def rms(a):
        x = a.astype(np.float32) / 32768
        return float(np.sqrt(np.mean(x ** 2)))

    assert abs(rms(level(loud)) - TARGET_RMS) < 0.01 and abs(rms(level(quiet)) - TARGET_RMS) < 0.01
    assert abs(rms(level(loud, THINKING_GAIN)) - TARGET_RMS * THINKING_GAIN) < 0.01
    assert np.abs(level(loud).astype(np.int32)).max() < 0.95 * 32768
    assert level(np.zeros(100, dtype=np.int16)).max() == 0


def test_whisper_drifting_into_icelandic_is_retried_in_lithuanian():
    from jarvis.voice.stt import WhisperSTT, foreign_letters

    class Seg:
        def __init__(self, text):
            self.text, self.no_speech_prob = text, 0.0

    class W:
        def __init__(self):
            self.prompts = []

        def transcribe(self, samples, **kw):
            self.prompts.append(kw["initial_prompt"])
            if len(self.prompts) % 2:
                return [Seg("Kokia sem atögi er að kompjútoru að práva.")], None
            return [Seg("Kokia programa atidaryta kompiuteryje dešinėje?")], None

    w = W()
    stt = WhisperSTT("m", "cpu", "int8", loader=lambda m, d, c: w)
    assert stt.transcribe(np.ones(16000, dtype=np.int16)) == "Kokia programa atidaryta kompiuteryje dešinėje?"
    assert len(w.prompts) == 2
    assert foreign_letters("Įjunk televizorių ir YouTube") == 0


def test_shouted_first_syllable_is_tamed():
    """„GAL-voju“: pirmas skiemuo šūktelėtas – po suvienodinimo jis nebegarsesnis už likusią frazę daugiau nei ~1,3 karto."""
    from jarvis.voice.assistant import THINKING_GAIN, level

    rate = 24000
    t = np.arange(rate) / rate
    env = np.where(t < 0.2, 0.6, 0.3)  # pradžia dvigubai garsesnė
    phrase = (env * np.sin(2 * np.pi * 200 * t) * 32767).astype(np.int16)
    y = level(phrase, THINKING_GAIN).astype(np.float32) / 32768

    def rms(a):
        return float(np.sqrt(np.mean(a ** 2)))

    head, tail = rms(y[1000:4000]), rms(y[8000:20000])
    assert head / tail < 1.4
    # ramios kalbos (be šūksnio) kompresorius nekeičia
    calm = (0.3 * np.sin(2 * np.pi * 200 * t) * 32767).astype(np.int16)
    out = level(calm).astype(np.float32) / 32768
    assert abs(rms(out[8000:20000]) - rms(out[2000:6000])) < 0.005


def test_segmenter_learns_constant_background_noise():
    """Įsijungęs televizorius: pirma frazė nukertama ties riba, bet tada triukšmo lygis pakeliamas, ir
    tolesnis triukšmas nebelaikomas kalba, o garsesnis balsas – laikomas."""
    t = np.arange(FRAME) / 16000
    tv = [(800 * np.sin(2 * np.pi * 300 * t)).astype(np.int16) for _ in range(400)]
    seg = Segmenter(silence_ms=400, max_s=3.0)
    outs = [seg.feed(f) for f in tv]
    assert sum(o is not None for o in outs) == 1  # tik pirmoji „frazė“, toliau – tyla
    assert seg.noise >= 500  # sinusas 800 -> RMS ~565
    voice = [(6000 * np.sin(2 * np.pi * 200 * t)).astype(np.int16) for _ in range(20)]
    outs = [seg.feed(f) for f in voice + tv[:30]]
    assert sum(o is not None for o in outs) == 1


# ---------- „Jarvis, …“ ilgoje frazėje: HUD rodo „klausausi“ dar žmogui kalbant ----------

def test_name_mode_shows_listening_while_command_is_spoken():
    a = make(frames=loud(25) + quiet(30), stt=SeqSTT("Jarvis, kokios", "Jarvis, kokios tavo galimybės?"))
    for _ in range(25):  # žmogus dar kalba
        a.step_name()
    seen = [s[0] for s in a.api.states]
    assert seen == ["listening"]
    assert run_name(a, 30) == 1
    assert a.api.commands == ["kokios tavo galimybės?"]
    assert [s[0] for s in a.api.states][:2] == ["listening", "thinking"]
    assert a.api.states[-1][0] == "idle"


def test_name_mode_long_other_talk_leaves_hud_alone():
    a = make(frames=loud(25) + quiet(30), stt=SeqSTT("Vakar buvo", "Vakar buvo labai šalta diena."))
    assert run_name(a, 55) == 0
    assert a.api.commands == [] and a.api.states == []


def test_name_mode_early_guess_wrong_returns_to_idle():
    a = make(frames=loud(25) + quiet(30), stt=SeqSTT("Jarvis", "Džiaugiuosi, kad šilta."))
    assert run_name(a, 55) == 0
    assert [s[0] for s in a.api.states] == ["listening", "thinking", "idle"]


class StartOwner:
    """Frazės pradžia – savininkas, visa frazė (per muziką, iš toliau) – žemiau ribos."""

    def __init__(self, *answers):
        self.answers = list(answers)

    def is_owner(self, audio):
        return self.answers.pop(0) if self.answers else False

    def near_owner(self):
        return False


def test_name_mode_trusts_owner_check_of_phrase_start():
    a = make(frames=loud(25) + quiet(30), stt=SeqSTT("Jarvis, sustabdyk", "Jarvis, sustabdyk YouTube."))
    a.verifier = StartOwner(True)  # pradžia praėjo, visa frazė – nebe
    assert run_name(a, 55) == 1
    assert a.api.commands == ["sustabdyk YouTube."]


def test_speak_levels_for_phone(tmp_path, apps, log):
    """Telefonas groja MP3 tiesiai: serveris suvienodina garsumą, „Minutėlę.“ – tyliau už atsakymą."""
    pytest.importorskip("miniaudio")
    pytest.importorskip("lameenc")
    import miniaudio

    from jarvis.voice.fx import encode_mp3
    from jarvis.voice.tts import EdgeTTS

    t = np.arange(24000) / 24000
    loud = encode_mp3((np.sin(2 * np.pi * 200 * t) * 20000).astype(np.int16), 24000)
    tts = EdgeTTS(cache_dir=None, fetch=lambda _t: loud, fx=False)
    launcher = Recorder().launcher(apps)
    brain = Brain(FakeClaude([resp("end_turn", text("Taip."))]), "m", launcher, log)
    c = TestClient(create_app(make_settings(tmp_path), brain=brain, log=log, launcher=launcher,
                              voice=VoiceService(FakeSTT(""), tts)))

    def rms(mp3: bytes) -> float:
        d = miniaudio.decode(mp3, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1)
        x = np.frombuffer(d.samples, dtype=np.int16).astype(np.float64) / 32768
        return float(np.sqrt(np.mean(x[np.abs(x) > 0.01] ** 2)))

    assert c.post("/speak", json={"text": "Labas."}, headers=AUTH).content == loud  # senas telefonas – kaip buvo
    reply = rms(c.post("/speak", json={"text": "Labas.", "level": "reply"}, headers=AUTH).content)
    thinking = rms(c.post("/speak", json={"text": "Minutėlę.", "level": "thinking"}, headers=AUTH).content)
    assert reply == pytest.approx(0.08, rel=0.15)
    assert thinking == pytest.approx(reply / 2, rel=0.15)
