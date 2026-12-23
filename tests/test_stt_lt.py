"""Lietuviškas Whisper (models/whisper-lt): be užuominų ir laiko žymų, jo rašyba sutvarkoma. Frazės – iš tikro
palyginimo laptope (tools/stt_bench.py)."""

import sys
from types import SimpleNamespace

import numpy as np
import pytest

from jarvis.voice import stt as S
from jarvis.voice.assistant import split_wake

AUDIO = np.ones(16000, dtype=np.int16)


class Model:
    def __init__(self, name, text):
        self.name, self.text, self.calls = name, text, []

    def transcribe(self, samples, **kw):
        self.calls.append(kw)
        info = SimpleNamespace(all_language_probs=[("en", 0.9), ("lt", 0.1)])
        return [SimpleNamespace(text=self.text, no_speech_prob=0.0)], info


def make(texts, model=None):
    made = []

    def loader(name, device, compute):
        made.append(Model(name, texts.get(name, "hello there")))
        return made[-1]

    return S.WhisperSTT(str(model or S.LT_MODEL_DIR), "cpu", "int8", loader=loader), made


@pytest.mark.parametrize("heard, command", [
    ("jarvis paleisk vėl muziką", "paleisk vėl muziką"),
    ("javis sustabdyk muziką", "sustabdyk muziką"),
    ("jaris paleisk pirmą vaizdo įrašą", "paleisk pirmą vaizdo įrašą"),
    ("javius paskambink mamai", "paskambink mamai"),
    ("hey javis koks bus oras rytoj", "koks bus oras rytoj"),
    ("jarvis uždaryk jautube kur groja muzika", "uždaryk YouTube kur groja muzika"),
    ("jarius įjungo trys per televizorių", "įjunk Go3 per televizorių"),
    ("jarvis atidaryk raidę", "atidaryk Raid"),
    ("jei jarvis koks bus oras", "koks bus oras"),
    ("jarvis", ""),
])
def test_observed_spellings(heard, command):
    assert split_wake(S.tidy_lt(heard)) == command


@pytest.mark.parametrize("heard, command", [  # vardas iškraipytas, bet pagal garsą – „Jarvis“
    ("ją vis paleisk siurblį robotą", "paleisk siurblį robotą"),
    ("jie vis įjungs televizorių", "įjungs televizorių"),
    ("jie ir vis per televizorių pakeis dainą", "per televizorių pakeis dainą"),
    ("jav per televizorių pakeis dainą", "per televizorių pakeis dainą"),
    ("į avis sustabdyk ir grąžink siurblį į bazę", "sustabdyk ir grąžink siurblį į bazę"),
    ("gelbės paleisk vėl muziką", "paleisk vėl muziką"),
    ("servis išjungs kompiuterį", "išjungs kompiuterį"),
    ("hey jie vis koks oras", "koks oras"),
    ("jei jie vis koks oras", "koks oras"),
    ("sustabdyk muziką", "sustabdyk muziką"),
])
def test_name_heard_by_sound(heard, command):
    assert split_wake(S.tidy_lt(heard, named=True)) == command


@pytest.mark.parametrize("text", ["jei jie vis vėluoja pradėkim", "ją vis matau mieste", "jie vis dar namuose", "ne aš sakiau įjungti kitą dainą", "ją matei vakar", "jau vakaras", "jav prezidentas",
                                  "paleisk raidę a", "parašyk man raides"])
def test_ordinary_speech_is_not_a_wake(text):
    tidy = S.tidy_lt(text)
    assert split_wake(tidy) is None and tidy.lower() == text


def test_lithuanian_model_gets_no_hints_or_timestamps():
    stt, made = make({str(S.LT_MODEL_DIR): "jarvis atidaryk jautube"})
    assert stt.transcribe(AUDIO) == "Jarvis, atidaryk YouTube"
    assert stt.transcribe_unprompted(AUDIO) == "Jarvis, atidaryk YouTube"
    for call in made[0].calls:
        assert call["without_timestamps"] is True
        assert "initial_prompt" not in call and "hotwords" not in call
    assert len(made) == 1  # vertimo modelis be reikalo neįkeliamas


@pytest.mark.parametrize("prob, named", [(0.02, True), (0.002, False)])
def test_sound_decides_whether_the_name_was_said(monkeypatch, prob, named):
    stt, made = make({str(S.LT_MODEL_DIR): "jie vis paleisk muziką"})
    model = made[0]
    model.hf_tokenizer = None
    aligned = []

    def align(encoded, sot, tokens, frames):
        aligned.append((encoded, tokens))
        return [SimpleNamespace(text_token_probs=[prob] * 3)]

    model.model = SimpleNamespace(align=align)
    model.encode = lambda features: "garsas"
    stt._remember_encoding(model)
    plain = model.transcribe
    model.transcribe = lambda samples, **kw: (model.encode(None), plain(samples, **kw))[1]
    tokenizer = SimpleNamespace(Tokenizer=lambda *a, **k: SimpleNamespace(encode=lambda t: [1, 2, 3], sot_sequence=[0]))
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(tokenizer=tokenizer))
    monkeypatch.setitem(sys.modules, "faster_whisper.tokenizer", tokenizer)
    assert (split_wake(stt.transcribe(AUDIO)) == "paleisk muziką") is named
    assert aligned == [("garsas", [[1, 2, 3]])]


def test_live_translation_uses_the_multilingual_model():
    stt, made = make({str(S.LT_MODEL_DIR): "labas"})
    assert stt.transcribe_between(AUDIO, ("lt", "en")) == ("hello there", "en")
    assert [m.name for m in made] == [str(S.LT_MODEL_DIR), S.BASE_MODEL]
    stt._base_timer.cancel()
    stt._drop_base()
    assert stt._base is None


def test_other_models_keep_hints():
    stt, made = make({"small": "Jarvis, paleisk Raid."}, "small")
    assert stt.transcribe(AUDIO) == "Jarvis, paleisk Raid."
    assert made[0].calls[-1]["initial_prompt"] == S.PROMPT


def test_model_choice(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "LT_MODEL_DIR", tmp_path)
    assert S.resolve_model("auto") == S.BASE_MODEL
    (tmp_path / "model.bin").write_bytes(b"x")
    assert S.resolve_model("auto") == S.BASE_MODEL  # nebaigta kopijuoti
    for name in ("config.json", "tokenizer.json"):
        (tmp_path / name).write_text("{}")
    assert S.resolve_model("auto") == str(tmp_path)
    assert S.resolve_model("medium") == "medium"
