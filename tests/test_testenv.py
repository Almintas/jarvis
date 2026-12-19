"""Testinė aplinka: tikras Jarvio televizoriaus kodas prieš netikrą LG televizorių per tikrą WebSocket ryšį."""

from __future__ import annotations

import socket

import pytest

from jarvis import testenv as te
from jarvis import tv as tvmod


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def bench(tmp_path, monkeypatch):
    for name in ("PICKER_WAIT", "PROFILE_SETTLE", "GO3_WAIT", "GO3_HOME_WAIT", "BOOT_SETTLE"):
        monkeypatch.setattr(tvmod, name, 0.05)
    monkeypatch.setattr(te, "BOOT_S", 0.2)
    port = _free_port()
    fake = te.FakeTv(port, ["Almintas", "Ingrida"], ["Almintas", "Ingrida", "Vaikai"], ["LRT", "LRT Plius", "TV3", "LNK"])
    server = te.serve_tv(fake, port)
    b = te.TestBench(fake, tmp_path, find_video=lambda q: "AAAAAAAAAAA",
                     search=lambda q, pl: [("AAAAAAAAAAA", ""), ("BBBBBBBBBBB", "")], playlist_items=lambda p: [])
    yield b
    server.shutdown()


def test_volume_and_status(bench):
    assert bench.command("televizoriaus garsas 20")["reply"] == "Televizoriaus garsas 20."
    assert bench.fake.volume == 20
    bench.command("atidaryk Netflix televizoriuje")
    assert bench.tv.run("status") == "Televizorius įjungtas, rodoma Netflix, garsas 20."


def test_youtube_picks_account_then_plays(bench):
    out = bench.command("paleisk YouTube televizoriuje Imagine Dragons")
    assert out["ok"] and out["how"].startswith("greita komanda: youtube")
    assert bench.fake.app == te.YOUTUBE
    assert bench.fake.yt["screen"] == "watch" and bench.fake.yt["video"] == "AAAAAAAAAAA"
    assert bench.fake.yt["account"] == 1  # „Kas žiūri?“ lange pasirinkta pirma paskyra
    assert bench.tv.run("status").startswith("Televizorius įjungtas, rodoma YouTube: Imagine Dragons")
    bench.command("kita daina")
    assert bench.fake.yt["video"] == "BBBBBBBBBBB"


def test_pick_account(bench):
    bench.command("pasirink Ingridos paskyrą")
    assert bench.fake.yt == {"screen": "home", "video": "", "list": "", "account": 2}


def test_go3_channel_by_name(bench):
    assert bench.command("Go3 įjunk LNK")["reply"] == "Go3 perjungiu į LNK."
    assert bench.fake.app == te.GO3 and bench.fake.go3["screen"] == "live" and bench.fake.go3["channel"] == 4
    bench.command("Go3 kitas kanalas")
    assert bench.fake.go3["channel"] == 5


def test_off_then_command_wakes_tv(bench):
    bench.command("išjunk televizorių")
    assert not bench.fake.power
    bench.command("televizorius garsiau")
    assert bench.fake.power and bench.fake.volume == 15


def test_unknown_without_claude(bench):
    bench.brain = lambda: None
    bench.brain_error = "Claude nepasiekiamas"
    out = bench.command("kas dabar rodoma", mode="claude")
    assert not out["ok"] and out["reply"] == "Claude nepasiekiamas"


def test_quick_only_mode_does_not_ask_claude(bench):
    out = bench.command("papasakok anekdotą", mode="quick")
    assert not out["ok"] and "neatpažinta" in out["reply"]


def test_lost_link_when_youtube_shows_picker(bench):
    """Kaip tikras televizorius: paleidus YouTube iš naujo, nuoroda į video pasimeta „Kas žiūri?“ lange."""
    bench.fake.request("ssap://system.launcher/launch", {"id": te.YOUTUBE, "params": {"contentTarget": "v=XXXXXXXXXXX"}})
    assert bench.fake.yt["screen"] == "picker"
    assert any("pasimetė" in e["text"] for e in bench.fake.events)
