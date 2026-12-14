from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from jarvis.brain import Brain
from jarvis.router import CommandRouter
from jarvis.tools.launch_app import AppNotAllowed, load_allowlist

from .test_jarvis import FakeClaude, Recorder, resp, text


def tool_use(name, app_id, id_="tu_1"):
    return SimpleNamespace(type="tool_use", id=id_, name=name, input={"app_id": app_id})


def test_raid_can_be_closed_only_by_its_process(apps):
    assert apps["raid"].processes == ("Raid.exe",)


@pytest.mark.parametrize("bad", ["C:\\Windows\\cmd.exe", "a.exe & del *", "explorer", "../x.exe"])
def test_allowlist_rejects_bad_process_names(tmp_path, bad):
    p = tmp_path / "apps.json"
    p.write_text(json.dumps({"apps": {"x": {"command": ["x.exe"], "processes": [bad]}}}))
    with pytest.raises(ValueError):
        load_allowlist(p)


@pytest.mark.parametrize("phrase", ["uždaryk Raid", "Jarvis, išjunk raidą", "close raid", "Uždarykite Raid prašau"])
def test_router_closes_raid_without_ai(apps, log, phrase):
    rec = Recorder()
    reply = CommandRouter(rec.launcher(apps), log).handle(phrase)
    assert reply.text == "Uždariau Raid: Shadow Legends."
    assert rec.closed == [["Raid.exe"]] and rec.spawned == []
    assert reply.actions == [{"tool": "close_app", "app_id": "raid", "ok": True, "via": "router"}]


def test_router_says_when_app_was_not_running(apps, log):
    rec = Recorder()
    rec.running = False
    reply = CommandRouter(rec.launcher(apps), log).handle("uždaryk raid")
    assert reply.text == "Raid: Shadow Legends ir taip neveikia."


def test_router_leaves_unknown_close_to_claude(apps, log):
    rec = Recorder()
    router = CommandRouter(rec.launcher(apps), log)
    assert router.handle("uždaryk notepad") is None
    assert router.handle("išjunk kompiuterį") is None
    assert rec.closed == []


def test_app_without_processes_cannot_be_closed(tmp_path):
    p = tmp_path / "apps.json"
    p.write_text(json.dumps({"apps": {"note": {"command": ["notepad.exe"]}}}))
    launcher = Recorder().launcher(load_allowlist(p))
    assert launcher.close_tool_definition() is None
    with pytest.raises(AppNotAllowed):
        launcher.close("note")


def test_close_tool_schema_only_lists_closable_apps(apps):
    d = Recorder().launcher(apps).close_tool_definition()
    assert d["name"] == "close_app"
    assert d["input_schema"]["properties"]["app_id"]["enum"] == ["chrome", "discord", "raid", "spotify"]
    assert d["strict"] is True


def test_api_brain_can_close(apps, log):
    rec = Recorder()
    claude = FakeClaude([resp("tool_use", tool_use("close_app", "raid")), resp("end_turn", text("Uždarytas."))])
    reply = Brain(claude, "m", rec.launcher(apps), log).handle("baik žaidimą")
    assert reply.actions == [{"tool": "close_app", "app_id": "raid", "ok": True}]
    assert rec.closed == [["Raid.exe"]]
    assert {t["name"] for t in claude.calls[0]["tools"]} == {"launch_app", "close_app"}


def test_raid_is_closed_forcefully_right_away(apps):
    rec = Recorder()
    rec.launcher(apps).close("raid")
    assert rec.forced is True


@pytest.mark.parametrize("phrase", ["Jarvis gali uždaryti Raid jau.", "faliesku Raid."])
def test_router_handles_real_misheard_phrases(apps, log, phrase):
    assert CommandRouter(Recorder().launcher(apps), log).handle(phrase) is not None


def test_default_close_uses_taskkill_exit_codes(monkeypatch):
    import jarvis.tools.launch_app as la

    calls = []

    def fake_run(argv):
        calls.append(argv)
        return SimpleNamespace(returncode=128 if "nera.exe" in argv else 0)

    monkeypatch.setattr(la, "_run_quiet", fake_run)
    monkeypatch.setattr(la.sys, "platform", "win32")
    monkeypatch.setattr(la.time, "sleep", lambda s: None)
    assert la._default_close(["Raid.exe"], force=True) is True
    assert calls == [["taskkill", "/IM", "Raid.exe", "/T", "/F"]]
    assert la._default_close(["nera.exe"], force=True) is False
    calls.clear()
    assert la._default_close(["Notepad.exe"]) is True
    assert calls == [["taskkill", "/IM", "Notepad.exe", "/T"], ["taskkill", "/IM", "Notepad.exe", "/T", "/F"]]


@pytest.mark.parametrize("phrase", ["išjunk Raid Shadow Legends.", "Jarvis, išjunk raidą"])
def test_router_launches_when_isjunk_but_not_running(apps, log, phrase):
    """Whisper „įjunk“ užrašo kaip „išjunk“: jei Raid neveikia, jį paleidžiame."""
    rec = Recorder()
    rec.running = False
    reply = CommandRouter(rec.launcher(apps), log).handle(phrase)
    assert reply.text.startswith("Paleidžiu Raid: Shadow Legends.")
    assert rec.spawned and reply.actions[0]["tool"] == "launch_app"


def test_router_uzdaryk_never_launches(apps, log):
    rec = Recorder()
    rec.running = False
    reply = CommandRouter(rec.launcher(apps), log).handle("uždaryk Raid")
    assert reply.text == "Raid: Shadow Legends ir taip neveikia." and rec.spawned == []
