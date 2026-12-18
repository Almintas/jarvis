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
    assert body["model"] == "gemini-3.8-flash-tts"
    assert body["generation_config"]["speech_config"] == [{"voice": "voice_abc", "language": "lt-LT"}]
    part = body["input"][0]["content"][0]
    style = part["annotations"][0]["style"]
    assert part["text"] == "Laba diena, pone." and "butler" in style and "native Lithuanian" in style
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
    now[0] = 5 * 60.0
    tts.synthesize("Labas")
    assert len(calls) == 1
    now[0] = 11 * 60.0
    tts.synthesize("Labas")
    assert len(calls) == 2  # mokamame plane 429 – trumpam; netrukus bandoma vėl


def test_daily_limit_switches_to_same_voice_on_spare_model(tmp_path):
    """Logai: „limit: 100 requests per day … retry in 12h41m54s“ – balsas neturi virsti Edge balsu."""
    from jarvis.voice.gemini_tts import retry_after_s

    asked = []

    def handler(request):
        model = request.read().decode()
        asked.append("lite" if "flash-lite" in model else "flash")
        if "flash-lite" in model:
            return httpx.Response(200, json={"outputs": [{"type": "audio", "data": "UklGRg==", "mime_type": "audio/wav"}]})
        return httpx.Response(429, json={"error": {"message": "Rate limit exceeded for model gemini-3.8-flash-tts "
                                                              "(limit: 100 requests per day on Tier 1). Please retry "
                                                              "in 12h41m54s or upgrade your tier."}})

    edge = EdgeTTS(cache_dir=None, fetch=lambda t, v=None: b"edge")
    spare = GeminiTTS("k", model="lite", cache_dir=tmp_path, fallback=edge, http=client(handler),
                      apply_fx=lambda d: d, fx=True)
    tts = GeminiTTS("k", cache_dir=tmp_path, fallback=spare, http=client(handler), apply_fx=lambda d: d, fx=True)
    now = [0.0]
    tts.clock = lambda: now[0]
    assert tts.synthesize("Labas") != b"edge"
    assert asked == ["flash", "lite"]
    now[0] = 3 * 3600.0  # po 3 val. pagrindinis modelis vis dar ilsisi (Gemini sakė 12 val.)
    tts.synthesize("Kitas sakinys")
    assert asked == ["flash", "lite", "lite"]
    assert retry_after_s(Exception("Please retry in 12h41m54s")) == 12 * 3600 + 41 * 60 + 54
    assert retry_after_s(Exception("Please retry in 32s")) == 32
    assert retry_after_s(Exception("quota")) == 0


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
    # baigus dienos limitą – tas pats balsas per kitą Gemini modelį, tik tada Edge
    assert isinstance(tts, GeminiTTS) and isinstance(tts.fallback, GeminiTTS)
    chain, t = [], tts
    while isinstance(t, GeminiTTS):
        assert t.gemini_voice == "voice_mine"
        chain.append(t.model)
        t = t.fallback
    assert chain == ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "gemini-3.1-flash-tts-preview",
                     "gemini-2.5-pro-preview-tts"]
    assert t.voice == "lt-LT-LeonasNeural"
    monkeypatch.setenv("JARVIS_VOICE", "leonas")
    assert not isinstance(make_tts(load_voice_settings(tmp_path / "nera.env")), GeminiTTS)


def test_new_fx_is_not_boxy_comb_and_keeps_low_rumble_out():
    rate = 24000
    t = np.arange(rate) / rate
    rumble = (10000 * np.sin(2 * np.pi * 30 * t)).astype(np.int16)  # 30 Hz ūžesys
    y = jarvis_fx(rumble, rate).astype(np.float32)
    assert np.abs(y[: rate]).mean() < 0.5 * np.abs(rumble).mean()


def test_pro_model_uses_generate_content_with_lithuanian(tmp_path):
    seen = {}
    pcm = (np.ones(2400) * 500).astype(np.int16).tobytes()

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"inlineData": {
            "mimeType": "audio/L16;codec=pcm;rate=24000", "data": base64.b64encode(pcm).decode()}}]}}]})

    tts = GeminiTTS("k", "Charon", model="pro", cache_dir=None, fx=True, apply_fx=lambda d: d[:4],
                    http=client(handler))
    assert tts.synthesize("Labas vakaras, pone.") == b"RIFF"
    assert seen["url"].endswith("/models/gemini-2.5-pro-preview-tts:generateContent")
    speech = seen["body"]["generationConfig"]["speechConfig"]
    assert speech["languageCode"] == "lt-LT" and speech["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Charon"
    prompt = seen["body"]["contents"][0]["parts"][0]["text"]
    assert prompt.endswith("\nLabas vakaras, pone.") and "native Lithuanian" in prompt


def test_model_aliases_and_english_preset_keeps_british_style():
    from jarvis.voice.gemini_tts import resolve_model

    assert resolve_model("") == "gemini-3.8-flash-tts" and resolve_model("Lite") == "gemini-3.8-flash-lite-tts"
    assert resolve_model("gemini-9-tts") == "gemini-9-tts"
    en = GeminiTTS("k", lang="en", cache_dir=None, apply_fx=lambda d: d)
    assert "Lithuanian" not in en.style and not en.respell


def test_pronunciation_dictionary_respells_words_before_tts(tmp_path):
    from jarvis.voice.pronunciation import Pronunciation

    path = tmp_path / "tarimas.json"
    p = Pronunciation(path, defaults={"Raid": "Reid", "Wi-Fi": "vaifai"})
    assert p.apply("Paleidžiu Raid. Raid'ą, raidė, Wi-Fi.") == "Paleidžiu Reid. Reid'ą, raidė, vaifai."
    path.write_text(json.dumps({"Siurbikas": "Siurbìkas", "Raid": "Reidas"}), encoding="utf-8")
    assert p.apply("Siurbikas ir Raid") == "Siurbìkas ir Reidas"


def test_gemini_speaks_respelled_text_but_translations_are_untouched(tmp_path, monkeypatch):
    import jarvis.voice.pronunciation as pr

    monkeypatch.setattr(pr, "_default", pr.Pronunciation(None, defaults={"Raid": "Reid"}))
    spoken = []

    def handler(request):
        spoken.append(json.loads(request.content)["input"][0]["content"][0]["text"])
        return httpx.Response(200, json=interaction_response(wav_bytes()))

    edge = EdgeTTS(cache_dir=None, fetch=lambda t, v=None: t.encode())
    tts = GeminiTTS("k", cache_dir=None, fallback=edge, http=client(handler), fx=True, apply_fx=lambda d: d)
    tts.synthesize("Paleidžiu **Raid**.")
    assert spoken == ["Paleidžiu Reid."]
    assert tts.synthesize("Launching Raid", "en") == b"Launching Raid"


def test_phone_gets_same_gemini_voice_from_pc(tmp_path):
    from fastapi.testclient import TestClient

    from jarvis.server import create_app
    from jarvis.voice.service import VoiceService

    from .test_jarvis import TOKEN, make_settings

    tts = GeminiTTS("k" * 39, "Charon", "flash", "lt", fallback=EdgeTTS("lt-LT-LeonasNeural", "-5%", "-4Hz"),
                    cache_dir=None, fx=True, apply_fx=lambda audio: audio)
    c = TestClient(create_app(make_settings(tmp_path), voice=VoiceService(None, tts)))
    assert c.get("/voice/phone").status_code == 401
    data = c.get("/voice/phone", headers={"Authorization": f"Bearer {TOKEN}"}).json()
    assert data["engine"] == "gemini" and data["key"] == "k" * 39 and data["voice"] == "Charon"
    assert data["model"] == "gemini-3.8-flash-tts" and data["fx"] is True
    assert data["style"].startswith("Speak fluent, native Lithuanian") and data["id"] == tts.voice_id

    edge = TestClient(create_app(make_settings(tmp_path / "e"),
                                 voice=VoiceService(None, EdgeTTS("lt-LT-LeonasNeural", "-5%", "-4Hz"))))
    assert edge.get("/voice/phone", headers={"Authorization": f"Bearer {TOKEN}"}).json() == {"engine": "edge"}


def test_warm_skips_cached_and_paces_new_phrases(tmp_path):
    made, pauses = [], []
    edge = EdgeTTS(cache_dir=tmp_path, fetch=lambda t, v=None: made.append(t) or b"mp3", apply_fx=lambda d: d)
    assert edge.warm(["Įjungiu televizorių.", "Įjungiu televizorių.", "Siurbikas grįžta į bazę."],
                     pause_s=8, sleep=pauses.append) == 2
    assert edge.warm(["Įjungiu televizorių."], pause_s=8, sleep=pauses.append) == 0  # jau įgarsinta
    assert len(made) == 2 and pauses == [8, 8]


def test_frequent_replies_from_action_log(tmp_path):
    from jarvis.voice.tts import frequent_replies

    log = tmp_path / "actions.jsonl"
    rows = [{"event": "reply", "reply": "Įjungiu televizorių."}] * 3 + [{"event": "reply", "reply": "Vienkartinis."},
            {"event": "command", "text": "x"}]
    log.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\nsugadinta eilutė\n",
                   encoding="utf-8")
    assert frequent_replies(log) == ["Įjungiu televizorių."]
    assert frequent_replies(tmp_path / "nera.jsonl") == []


def test_phrase_from_spare_model_is_reused_without_new_request(tmp_path):
    """Kai „Įjungiu televizorių.“ jau įgarsinta lite modeliu, flash jos nebeįgarsina iš naujo (ir atvirkščiai)."""
    asked = []

    def handler(request):
        asked.append(1)
        return httpx.Response(200, json={"outputs": [{"type": "audio", "data": "UklGRg==", "mime_type": "audio/wav"}]})

    lite = GeminiTTS("k", model="lite", cache_dir=tmp_path, http=client(handler), apply_fx=lambda d: d, fx=True)
    flash = GeminiTTS("k", cache_dir=tmp_path, http=client(handler), apply_fx=lambda d: d, fx=True)
    lite.synthesize("Įjungiu televizorių.")
    assert flash.synthesize("Įjungiu televizorių.") and len(asked) == 1
    assert flash.cached("Įjungiu televizorių.") is not None and flash.cached("Kita frazė.") is None


def test_warm_respects_limit_and_stops_when_gemini_is_paused(tmp_path):
    made = []
    edge = EdgeTTS(cache_dir=tmp_path, fetch=lambda t, v=None: made.append(t) or b"mp3", apply_fx=lambda d: d)
    assert edge.warm([f"Frazė {n}." for n in range(10)], limit=3) == 3 and len(made) == 3
    assert edge.warm([f"Frazė {n}." for n in range(10)], limit=3) == 3 and len(made) == 6  # kitą kartą – kitos

    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, json={"error": {"message": "quota, retry in 12h"}})

    fallback = EdgeTTS(cache_dir=None, fetch=lambda t, v=None: b"edge")
    tts = GeminiTTS("k", cache_dir=tmp_path / "g", fallback=fallback, http=client(handler), apply_fx=lambda d: d)
    assert tts.warm(["Pirma.", "Antra.", "Trečia."]) == 1  # po pirmo 429 ruošimas sustoja
    assert len(calls) == 1 and tts.paused


def test_daily_limit_pause_survives_restart(tmp_path):
    """Logai: po kiekvieno atnaujinimo (perkrovimo) pirmas atsakymas vėl laukdavo Gemini 429."""
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, json={"error": {"message": "limit: 100 requests per day. Please retry in 5h"}})

    edge = EdgeTTS(cache_dir=None, fetch=lambda t, v=None: b"edge")
    first = GeminiTTS("k", cache_dir=tmp_path, fallback=edge, http=client(handler), apply_fx=lambda d: d)
    assert first.synthesize("Labas") == b"edge" and len(calls) == 1
    again = GeminiTTS("k", cache_dir=tmp_path, fallback=edge, http=client(handler), apply_fx=lambda d: d)
    assert again.paused and again.synthesize("Kitas") == b"edge" and len(calls) == 1
    lite = GeminiTTS("k", model="lite", cache_dir=tmp_path, fallback=edge, http=client(handler), apply_fx=lambda d: d)
    assert not lite.paused  # kitas modelis turi savo limitą
    again.wall = lambda: 10 ** 12  # po 5 val.
    assert not again.paused


def test_warm_rerecords_phrase_made_by_spare_model(tmp_path):
    """„Galvoju.“ įgarsintas lite modeliu (kol flash ilsėjosi) skamba kitaip – warm perįgarsina jį flash."""
    asked = []

    def handler(request):
        asked.append(json.loads(request.content)["model"])
        return httpx.Response(200, json={"outputs": [{"type": "audio", "data": "UklGRg==", "mime_type": "audio/wav"}]})

    lite = GeminiTTS("k", model="lite", cache_dir=tmp_path, http=client(handler), apply_fx=lambda d: d, fx=True)
    flash = GeminiTTS("k", cache_dir=tmp_path, http=client(handler), apply_fx=lambda d: d, fx=True)
    lite.synthesize("Galvoju.")
    assert flash.cached("Galvoju.") is not None and flash.own_cached("Galvoju.") is None
    assert flash.warm(["Galvoju."]) == 1 and asked[-1] == "gemini-3.8-flash-tts"
    assert flash.own_cached("Galvoju.") is not None
    assert flash.warm(["Galvoju."]) == 0  # antrą kartą nebereikia
