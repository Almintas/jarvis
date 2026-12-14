from __future__ import annotations

import numpy as np
import pytest

from jarvis.config import ConfigError
from jarvis.voice.fx import TAIL_S, jarvis_fx
from jarvis.voice.settings import load_voice_settings
from jarvis.voice.tts import EdgeTTS
from jarvis.voices import PRESETS, reply_language


def tone(rate=24000, seconds=0.5, amp=8000):
    t = np.arange(int(rate * seconds)) / rate
    return (amp * np.sin(2 * np.pi * 200 * t)).astype(np.int16)


def test_fx_adds_echo_tail_and_never_clips():
    x = tone(amp=32000)
    y = jarvis_fx(x, 24000)
    assert y.dtype == np.int16 and len(y) == len(x) + int(24000 * TAIL_S)
    assert np.abs(y[len(x):]).max() > 0  # girdisi aido uodega
    assert np.abs(y.astype(np.int32)).max() <= 32767 * 0.9


def test_fx_keeps_silence_silent():
    assert not jarvis_fx(np.zeros(2400, dtype=np.int16), 24000).any()


def test_tts_applies_fx_and_caches_processed_audio(tmp_path):
    calls = []
    tts = EdgeTTS(cache_dir=tmp_path, fetch=lambda t: calls.append(t) or b"raw", fx=True,
                  apply_fx=lambda d: d + b"+fx")
    assert tts.synthesize("Labas") == b"raw+fx"
    assert tts.synthesize("Labas") == b"raw+fx" and calls == ["Labas"]
    plain = EdgeTTS(cache_dir=tmp_path, fetch=lambda t: b"raw", fx=False, apply_fx=lambda d: d + b"+fx")
    assert plain.synthesize("Labas") == b"raw"  # kitas talpyklos raktas


def test_tts_fx_failure_falls_back_to_plain_voice(tmp_path):
    def boom(d):
        raise RuntimeError("nėra lameenc")

    assert EdgeTTS(cache_dir=None, fetch=lambda t: b"raw", fx=True, apply_fx=boom).synthesize("x") == b"raw"


@pytest.mark.parametrize("key,edge,lang", [("leonas", "lt-LT-LeonasNeural", "lt"),
                                           ("ryan", "en-GB-RyanNeural", "en"),
                                           ("thomas", "en-GB-ThomasNeural", "en")])
def test_voice_presets(monkeypatch, tmp_path, key, edge, lang):
    monkeypatch.setenv("JARVIS_VOICE", key)
    monkeypatch.setenv("JARVIS_TTS_VOICE", "kitas-balsas")  # paruoštas balsas svarbesnis
    vs = load_voice_settings(tmp_path / "nera.env")
    assert vs.tts_voice == edge and vs.tts_fx is True
    assert reply_language() == lang


def test_without_preset_old_settings_still_work(monkeypatch, tmp_path):
    monkeypatch.delenv("JARVIS_VOICE", raising=False)
    monkeypatch.setenv("JARVIS_TTS_VOICE", "lt-LT-OnaNeural")
    monkeypatch.setenv("JARVIS_VOICE_FX", "none")
    vs = load_voice_settings(tmp_path / "nera.env")
    assert vs.tts_voice == "lt-LT-OnaNeural" and vs.tts_fx is False
    assert reply_language() == "lt"


def test_bad_voice_settings_are_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_VOICE", "paul")
    with pytest.raises(ConfigError):
        load_voice_settings(tmp_path / "nera.env")
    monkeypatch.setenv("JARVIS_VOICE", "ryan")
    monkeypatch.setenv("JARVIS_VOICE_FX", "robot")
    with pytest.raises(ConfigError):
        load_voice_settings(tmp_path / "nera.env")


def test_english_voice_makes_claude_answer_in_english(monkeypatch):
    from jarvis.brain import system_prompt

    monkeypatch.setenv("JARVIS_VOICE", "ryan")
    assert "britų anglų kalba" in system_prompt()
    monkeypatch.setenv("JARVIS_VOICE", "leonas")
    assert "britų anglų kalba" not in system_prompt()


def test_presets_have_free_edge_fallback():
    assert all(v.edge.endswith("Neural") for v in PRESETS.values())
    assert {v.key for v in PRESETS.values() if v.engine == "gemini"} == {"jarvis", "jarvis-en"}


def test_voice_id_changes_with_voice_and_fx():
    a = EdgeTTS(cache_dir=None, fx=True, apply_fx=lambda d: d)
    b = EdgeTTS(cache_dir=None, fx=False, apply_fx=lambda d: d)
    c = EdgeTTS("en-GB-RyanNeural", cache_dir=None, fx=True, apply_fx=lambda d: d)
    assert len({a.voice_id, b.voice_id, c.voice_id}) == 3
    assert "fx=True" in a.voice_id and a.voice_id.isascii()


def test_fx_is_off_when_encoder_missing(monkeypatch):
    import jarvis.voice.fx as fx

    monkeypatch.setattr(fx, "fx_available", lambda: False)
    tts = EdgeTTS(cache_dir=None, fx=True)
    assert tts.fx is False and "fx=False" in tts.voice_id


def test_effect_version_is_part_of_voice_id_and_cache(tmp_path, monkeypatch):
    import jarvis.voice.tts as tts_mod

    old = EdgeTTS(cache_dir=tmp_path, fetch=lambda t: b"old", fx=True, apply_fx=lambda d: d)
    old.synthesize("Labas")
    old_id = old.voice_id
    monkeypatch.setattr(tts_mod, "FX_VERSION", tts_mod.FX_VERSION + 1)
    new = EdgeTTS(cache_dir=tmp_path, fetch=lambda t: b"new", fx=True, apply_fx=lambda d: d)
    assert new.voice_id != old_id  # telefonas išmes senus įrašus
    assert new.synthesize("Labas") == b"new"  # senas efektas iš talpyklos nebegrojamas
