from __future__ import annotations

import base64
import io
import json
import wave

import httpx
import numpy as np
import pytest

from jarvis.config import ConfigError
from jarvis.voice.fx import jarvis_fx
from jarvis.voice.gemini_tts import GeminiTTS, design_voice, find_audio, saved_voice, save_voice, to_wav
from jarvis.voice.settings import load_voice_settings
from jarvis.voice.tts import EdgeTTS, make_tts


def wav_bytes(n=2400, rate=24000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.ones(n) * 1000).astype(np.int16).tobytes())
    return buf.getvalue()


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def interaction_response(audio: bytes):
    return {"id": "x", "steps": [
        {"type": "user_input"},
        {"type": "model_output", "content": [{"type": "audio", "mime_type": "audio/wav",
                                              "data": base64.b64encode(audio).decode()}]},
    ]}


def test_gemini_request_has_voice_style_and_key(tmp_path):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers["x-goog-api-key"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=interaction_response(wav_bytes()))

    tts = GeminiTTS("AIza-test", "voice_abc", cache_dir=tmp_path, fx=True, apply_fx=lambda d: b"fx:" + d[:4],
                    http=client(handler))
    assert tts.synthesize("Laba diena, pone.") == b"fx:RIFF"
    body = seen["body"]
    assert seen["url"].endswith("/v1beta/interactions") and seen["key"] == "AIza-test"
    assert body["generation_config"]["speech_config"] == [{"voice": "voice_abc"}]
    part = body["input"][0]["content"][0]
    assert part["text"] == "Laba diena, pone." and "butler" in part["annotations"][0]["style"]
    # antrą kartą – iš talpyklos, be užklausos
    seen.clear()
    assert tts.synthesize("Laba diena, pone.") == b"fx:RIFF" and not seen
    assert "gemini" in tts.voice_id and "voice_abc" in tts.voice_id and tts.voice_id.isascii()


def test_gemini_failure_falls_back_to_edge_and_is_not_cached(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(500, json={"error": {"message": "internal"}})

    edge = EdgeTTS(cache_dir=None, fetch=lambda t, v=None: b"edge")
    tts = GeminiTTS("k", cache_dir=tmp_path, fallback=edge, http=client(handler), apply_fx=lambda d: d)
    assert tts.synthesize("Labas") == b"edge"
    assert tts.synthesize("Labas") == b"edge" and len(calls) == 2  # klaidingas atsakymas neįsimintas


def test_daily_limit_pauses_gemini_instead_of_asking_every_time(tmp_path):
    calls, now = [], [0.0]

    def handler(request):
        calls.append(1)
        return httpx.Response(429, json={"error": {"message": "Resource has been exhausted (e.g. check quota)."}})

    edge = EdgeTTS(cache_dir=None, fetch=lambda t, v=None: b"edge")
    tts = GeminiTTS("k", cache_dir=tmp_path, fallback=edge, http=client(handler), apply_fx=lambda d: d)
    tts.clock = lambda: now[0]
    assert tts.synthesize("Labas") == b"edge"
    assert tts.synthesize("Kitas sakinys") == b"edge" and len(calls) == 1  # Gemini nebeklausiamas
    now[0] = 4 * 3600.0
    tts.synthesize("Labas")
    assert len(calls) == 2  # po kelių valandų bandoma vėl


def test_translation_uses_edge_voice_of_that_language():
    edge = EdgeTTS(cache_dir=None, fetch=lambda t, v=None: f"edge:{v}".encode())
    tts = GeminiTTS("k", cache_dir=None, fallback=edge, http=client(lambda r: httpx.Response(500)),
                    apply_fx=lambda d: d)
    assert tts.synthesize("Hallo", "de").startswith(b"edge:de-DE-")


def test_find_audio_handles_raw_pcm_and_nested_shapes():
    pcm = (np.arange(100) * 10).astype(np.int16).tobytes()
    data, mime = find_audio({"candidates": [{"content": {"parts": [{"inlineData": {
        "mimeType": "audio/L16;codec=pcm;rate=24000", "data": base64.b64encode(pcm).decode()}}]}}]})
    wav = to_wav(data, mime)
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getframerate() == 24000 and w.readframes(100) == pcm
    assert find_audio({"steps": [{"type": "text", "text": "x"}]}) is None


def test_design_voice_returns_id_and_preview(tmp_path):
    def handler(request):
        body = json.loads(request.content)
        assert request.url.path.endswith("/v1beta/voices") and body["store"] is True
        assert body["voice"]["language_code"] == "en-GB" and "butler" in body["voice"]["prompted"]["input"]
        return httpx.Response(200, json={"id": "voice_123", "sample_audio": {
            "mime_type": "audio/wav", "data": base64.b64encode(wav_bytes()).decode()}})

    voice_id, preview = design_voice("k", "A calm British butler.", "Jarvis", http=client(handler))
    assert voice_id == "voice_123" and preview[:4] == b"RIFF"
    assert saved_voice(tmp_path) == ""
    save_voice(tmp_path, voice_id)
    assert saved_voice(tmp_path) == "voice_123"


def test_jarvis_voice_needs_key_and_picks_saved_voice(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_VOICE", "jarvis")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_GEMINI_KEY", raising=False)
    monkeypatch.delenv("JARVIS_GEMINI_VOICE", raising=False)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    with pytest.raises(ConfigError):
        load_voice_settings(tmp_path / "nera.env")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test")
    vs = load_voice_settings(tmp_path / "nera.env")
    assert vs.tts_engine == "gemini" and vs.gemini_voice == "Charon" and vs.tts_lang == "lt"
    save_voice(tmp_path, "voice_mine")
    vs = load_voice_settings(tmp_path / "nera.env")
    assert vs.gemini_voice == "voice_mine"
    tts = make_tts(vs)
    assert isinstance(tts, GeminiTTS) and tts.fallback.voice == "lt-LT-LeonasNeural"
    monkeypatch.setenv("JARVIS_VOICE", "leonas")
    assert not isinstance(make_tts(load_voice_settings(tmp_path / "nera.env")), GeminiTTS)


def test_new_fx_is_not_boxy_comb_and_keeps_low_rumble_out():
    rate = 24000
    t = np.arange(rate) / rate
    rumble = (10000 * np.sin(2 * np.pi * 30 * t)).astype(np.int16)  # 30 Hz ūžesys
    y = jarvis_fx(rumble, rate).astype(np.float32)
    assert np.abs(y[: rate]).mean() < 0.5 * np.abs(rumble).mean()
