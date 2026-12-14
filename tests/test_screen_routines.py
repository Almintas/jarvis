from __future__ import annotations

import base64
import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from jarvis.brain import Brain, result_content, run_tool
from jarvis.daily import Daily
from jarvis.quick import QuickCommands
from jarvis.server import create_app
from jarvis.tools.base import Toolbox, ToolError, ToolText, tool
from jarvis.tools.routines import Routines, load_routines, phrase_variants
from jarvis.tools.screen import ScreenReader, to_jpeg
from jarvis.weather import Weather

from .test_jarvis import ROOT, TOKEN, FakeClaude, Recorder, make_settings, resp, text

TZ = timezone(timedelta(hours=2))


class Clock:
    def __init__(self, value: datetime):
        self.value = value

    def __call__(self) -> datetime:
        return self.value


# ---------- ekrano matymas ----------

def test_screen_reader_sends_small_jpeg():
    reader = ScreenReader(grab=lambda: Image.new("RGB", (3200, 1800), "white"))
    out = reader.look()
    assert isinstance(out, ToolText) and "3200x1800" in out
    img = Image.open(io.BytesIO(out.image))
    assert img.format == "JPEG" and max(img.size) == 1600


def test_small_screen_is_not_enlarged():
    img = Image.open(io.BytesIO(to_jpeg(Image.new("RGBA", (800, 600)))))
    assert img.size == (800, 600)


def test_screen_image_goes_to_claude_api(apps, log):
    reader = ScreenReader(grab=lambda: Image.new("RGB", (100, 50), "red"))
    tb = Toolbox(Recorder().launcher(apps), [reader.tool()])
    use = type("U", (), {"type": "tool_use", "id": "tu_1", "name": "look_at_screen", "input": {}})()
    claude = FakeClaude([resp("tool_use", use), resp("end_turn", text("Ekrane klaida: trūksta failo."))])
    reply = Brain(claude, "m", tb.launcher, log, tb).handle("padėk su šia klaida")
    assert reply.text == "Ekrane klaida: trūksta failo."
    content = claude.calls[1]["messages"][-1]["content"][0]["content"]
    assert content[0]["type"] == "text" and content[1]["type"] == "image"
    assert content[1]["source"]["media_type"] == "image/jpeg"
    assert base64.b64decode(content[1]["source"]["data"])[:2] == b"\xff\xd8"
    assert "image" not in json.dumps(reply.actions)  # vaizdas nerašomas į žurnalą


def test_plain_text_result_stays_text():
    assert result_content("Gerai.") == "Gerai."


def test_screen_tool_is_available_and_safe_on_other_systems(apps, monkeypatch):
    from jarvis.tools import screen

    monkeypatch.setattr(screen.sys, "platform", "linux")
    result, is_error, entry = run_tool(Toolbox(Recorder().launcher(apps), [ScreenReader().tool()]), "look_at_screen", {})
    assert is_error and "Windows" in result and entry["ok"] is False


# ---------- rutinos ----------

def fake_toolbox(apps, calls, fail=()):
    def make(name):
        def run(a):
            if name in fail:
                raise ToolError("nepavyko")
            calls.append((name, a))
            return "ok"
        return tool(name, name, {}, run)

    names = ["open_website", "youtube_play", "spotify_search", "media_control", "notifications", "close_terminals"]
    rec = Recorder()
    tb = Toolbox(rec.launcher(apps), [make(n) for n in names])
    return tb, rec


def write_routines(tmp_path, routines):
    path = tmp_path / "routines.json"
    path.write_text(json.dumps({"routines": routines}), encoding="utf-8")
    return path


def test_default_routines_config_is_valid(apps):
    routines = load_routines(ROOT / "config" / "routines.json")
    assert {"darbas", "poilsis", "mokslai"} <= set(routines)
    calls = []
    tb, _ = fake_toolbox(apps, calls)
    Routines(tb, routines).check()


def test_routine_runs_all_steps_in_order(tmp_path, apps):
    path = write_routines(tmp_path, {"darbas": {"name": "Darbo režimas", "phrases": ["darbo režimas"], "steps": [
        {"close": "raid"}, {"launch": "chrome"}, {"website": "gmail"}, {"wait": 60}, {"youtube": "lofi"},
        {"volume": 25}, {"say": "Sėkmingo darbo."}]}})
    calls, slept = [], []
    tb, rec = fake_toolbox(apps, calls)
    r = Routines(tb, load_routines(path), sleep=slept.append)
    out = r.run("darbas")
    assert rec.closed and rec.spawned  # Raid uždarytas, Chrome paleistas per leidžiamų programų sąrašą
    assert [c[0] for c in calls] == ["open_website", "youtube_play", "media_control"]
    assert calls[2][1] == {"action": "set_volume", "amount": 25}
    assert slept == [10]  # ilgiausiai 10 s
    assert out.startswith("Darbo režimas įjungtas: uždariau Raid: Shadow Legends, paleidžiu Chrome")
    assert out.endswith("Sėkmingo darbo.")


def test_failed_step_does_not_stop_routine(tmp_path, apps):
    path = write_routines(tmp_path, {"r": {"name": "Vakaras", "steps": [{"website": "gmail"}, {"volume": 10}]}})
    calls = []
    tb, _ = fake_toolbox(apps, calls, fail={"open_website"})
    out = Routines(tb, load_routines(path)).run("r")
    assert calls == [("media_control", {"action": "set_volume", "amount": 10})]
    assert "Nepavyko: atidariau gmail" in out


def test_bad_routines_are_rejected(tmp_path, apps):
    with pytest.raises(ValueError, match="neteisingas žingsnis"):
        load_routines(write_routines(tmp_path, {"r": {"steps": [{"rm": "-rf"}]}}))
    tb, _ = fake_toolbox(apps, [])
    with pytest.raises(ValueError, match="nėra apps.json"):
        Routines(tb, load_routines(write_routines(tmp_path, {"r": {"steps": [{"launch": "cmd"}]}}))).check()


def test_routine_phrases_in_many_forms(apps):
    assert {"darbo rezimas", "darbo rezima", "ijunk darbo rezima", "pradek darbo rezima"} <= phrase_variants("Darbo režimas")
    tb, _ = fake_toolbox(apps, [])
    r = Routines(tb, load_routines(ROOT / "config" / "routines.json"))
    q = QuickCommands({}, [r])
    for said in ("Jarvis, darbo režimas", "įjunk darbo režimą", "pradėk darbo režimą", "laikas dirbti",
                 "Jarvis, mokymosi režimas", "dirbam"):
        assert q.match(said) == ("run_routine", {"routine": r.phrases[_n(said)]}), said
    assert q.match("įjunk poilsio režimą") == ("run_routine", {"routine": "poilsis"})
    assert q.match("pauzė") == ("media_control", {"action": "pause", "amount": 0})
    for said in ("labanakt", "Jarvis, labanakt", "einu miegoti"):
        assert q.match(said) == ("run_routine", {"routine": "naktis"}), said
    assert q.match("kokios rutinos") == ("run_routine", {"routine": "list"})


def _n(said):
    from jarvis.quick import FILLER, normalize

    return " ".join(w for w in normalize(said).split() if w not in FILLER)


# ---------- serveris ----------

class ContextBrain:
    def __init__(self):
        self.seen = []

    def handle(self, text):
        from jarvis.brain import Reply

        self.seen.append(self.context())
        return Reply("Atsakymas.")


def test_server_routines_and_screen_tool(tmp_path, apps, monkeypatch):
    from jarvis.tools.chrome import ChromeControl

    opened = []
    monkeypatch.setattr(ChromeControl, "open", lambda self, url: opened.append(url))
    monkeypatch.setattr(ChromeControl, "youtube_play", lambda self, q: opened.append(q) or "Leidžiu.")
    clock = Clock(datetime(2026, 12, 14, 18, 0, tzinfo=TZ))
    rec = Recorder()
    d = Daily(tmp_path / "data", weather=Weather("Vilnius", fetch=lambda *a, **k: {}), now=clock)
    brain = ContextBrain()
    app = create_app(make_settings(tmp_path), brain=brain, launcher=rec.launcher(apps), daily=d)
    c = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})

    r = c.post("/command", json={"text": "Jarvis, įjunk darbo režimą"}).json()
    assert r["actions"][0]["tool"] == "run_routine" and r["reply"].startswith("Darbo režimas įjungtas")
    assert rec.closed  # Raid uždarytas
    assert opened == ["https://mail.google.com/", "lofi hip hop radio beats to study"]

    names = {t.name for t in app.state.toolbox.extra.values()}
    assert {"look_at_screen", "run_routine"} <= names
