"""Srautinis Gemini įgarsinimas: atsakymas pradedamas groti, kol Gemini dar baigia jį įgarsinti."""

from __future__ import annotations

import base64
import json

import httpx
import numpy as np

from jarvis.voice.assistant import VoiceAssistant
from jarvis.voice.audio import Endpointer
from jarvis.voice.fx import LiveFx, jarvis_fx
from jarvis.voice.gemini_tts import GeminiError, GeminiTTS

from .test_voice import FakeAPI, FakeMic, FakeSTT, FakeWake

RATE = 24000


def sse(chunks: list[bytes]) -> bytes:
    lines = []
    for raw in chunks:
        delta = {"index": 0, "delta": {"mime_type": "audio/l16", "data": base64.b64encode(raw).decode()}}
        lines += ["event: step.delta", f"data: {json.dumps(delta)}", ""]
    lines += ["data: [DONE]", ""]
    return "\n".join(lines).encode()


def voice(n: int) -> np.ndarray:
    t = np.arange(n) / RATE
    return (np.sin(2 * np.pi * 180 * t) * 6000).astype(np.int16)


def test_gemini_stream_yields_pcm_chunks_and_caches_result(tmp_path):
    pcm = voice(RATE)  # 1 s
    raw = pcm.tobytes()
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        # gabalas baigiasi per pusę mėginio – turi būti sujungtas teisingai
        return httpx.Response(200, content=sse([raw[:1001], raw[1001:30001], raw[30001:]]))

    tts = GeminiTTS("k", "Charon", cache_dir=tmp_path, fx=False, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert tts.can_stream("Žalgiris dabar devintas.")
    chunks = list(tts.stream("Žalgiris dabar devintas."))
    assert all(c.dtype == np.int16 for c in chunks)
    assert np.array_equal(np.concatenate(chunks), pcm)
    assert seen["url"].endswith("/interactions?alt=sse") and seen["body"]["stream"] is True
    assert seen["body"]["generation_config"]["speech_config"] == [{"voice": "Charon", "language": "lt-LT"}]
    # įrašas liko talpykloje: kitą kartą srauto nebereikia
    assert tts.cached("Žalgiris dabar devintas.") is not None
    assert not tts.can_stream("Žalgiris dabar devintas.")


def test_gemini_stream_error_raises_before_audio(tmp_path):
    def handler(request):
        return httpx.Response(429, json={"error": {"message": "quota"}})

    tts = GeminiTTS("k", "Charon", cache_dir=tmp_path, http=httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        list(tts.stream("Labas."))
    except GeminiError as exc:
        assert "429" in str(exc)
    else:
        raise AssertionError("turėjo būti klaida")


def test_streaming_is_not_used_for_translations_or_legacy_models(tmp_path):
    tts = GeminiTTS("k", "Charon", cache_dir=tmp_path)
    assert not tts.can_stream("Hello.", "en")
    assert not GeminiTTS("k", "Charon", model="pro", cache_dir=tmp_path).can_stream("Labas.")


def test_live_fx_matches_whole_clip_effect():
    pcm = voice(RATE * 3) // 2
    whole = jarvis_fx(pcm, RATE).astype(np.float64)
    live = LiveFx(RATE)
    out = [live.feed(pcm[i:i + 480]) for i in range(0, len(pcm), 480)]
    out.append(live.finish())
    streamed = np.concatenate(out).astype(np.float64)
    assert len(streamed) == len(whole)
    diff = np.sqrt(np.mean((streamed - whole) ** 2))
    assert diff < 0.02 * np.sqrt(np.mean(whole ** 2))


class StreamTTS:
    def __init__(self, fail=False, fx=False):
        self.fail, self.fx = fail, fx
        self.streamed: list[str] = []
        self.said: list[str] = []

    def can_stream(self, text, lang=None):
        return True

    def stream(self, text):
        if self.fail:
            raise GeminiError("Gemini 429: quota")
        self.streamed.append(text)
        for _ in range(10):
            yield voice(2400)  # 10 × 0,1 s

    def synthesize(self, text):
        self.said.append(text)
        return b"mp3"


class StreamSpeaker:
    def __init__(self):
        self.streams: list[int] = []
        self.played: list[int] = []

    def play_stream(self, chunks, rate):
        assert rate == RATE
        self.streams.append(sum(len(c) for c in chunks))

    def play_pcm(self, samples, rate):
        self.played.append(len(samples))


def make(tts, speaker):
    return VoiceAssistant(FakeAPI(), FakeMic([]), FakeWake(), FakeSTT(), tts, speaker, Endpointer(silence_ms=400),
                          decode=lambda data: (np.zeros(4800, dtype=np.int16), RATE))


def test_reply_is_played_while_it_is_still_being_voiced():
    tts, speaker = StreamTTS(), StreamSpeaker()
    va = make(tts, speaker)
    va.say("Žalgiris dabar devintas.")
    assert tts.streamed == ["Žalgiris dabar devintas."] and not tts.said
    assert speaker.streams == [24000] and not speaker.played
    state, text, ms = va.api.states[-1]
    assert state == "speaking" and text == "Žalgiris dabar devintas." and ms > 0


def test_stream_with_jarvis_effect_keeps_echo_tail():
    tts, speaker = StreamTTS(fx=True), StreamSpeaker()
    make(tts, speaker).say("Žalgiris dabar devintas.")
    assert speaker.streams[0] > 24000  # + aido uodega


def test_stream_failure_falls_back_to_normal_voice():
    tts, speaker = StreamTTS(fail=True), StreamSpeaker()
    make(tts, speaker).say("Žalgiris dabar devintas.")
    assert tts.said == ["Žalgiris dabar devintas."] and speaker.played == [4800] and not speaker.streams


def test_speaker_without_stream_support_still_plays_everything():
    class OldSpeaker:
        def __init__(self):
            self.played = []

        def play_pcm(self, samples, rate):
            self.played.append(len(samples))

    speaker = OldSpeaker()
    make(StreamTTS(), speaker).say("Žalgiris dabar devintas.")
    assert speaker.played == [24000]
