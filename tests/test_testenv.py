"""Testinė aplinka: tikras Jarvio televizoriaus kodas prieš netikrą LG televizorių per tikrą WebSocket ryšį."""

from __future__ import annotations

import time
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
                     search=lambda q, pl: [("AAAAAAAAAAA", ""), ("BBBBBBBBBBB", "")], playlist_items=lambda p: [],
                     title_of=lambda v, p: "")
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


def test_real_mode_sees_and_controls_tv(tmp_path):
    """Tikro televizoriaus režimas: tas pats kodas, tik vietoj LG – netikras per tikrą WebSocket ryšį."""
    from types import SimpleNamespace

    from jarvis.tv import WebSocketLink

    port = _free_port()
    fake = te.FakeTv(port, [], [], [])
    server = te.serve_tv(fake, port)
    try:
        settings = SimpleNamespace(tv_ip="127.0.0.1", tv_mac="AA:BB:CC:00:11:22", tv_key="", tv_kind="webos",
                                   tv_youtube_accounts="", tv_go3_profiles="", tv_go3_channels="")
        real = te.RealTv(settings, tmp_path, port_open=lambda ip, p: fake.online,
                         link=lambda ip: WebSocketLink(ip if "://" in ip else f"ws://127.0.0.1:{port}"))
        bench = te.TestBench(real, tmp_path, tv=real.tv)
        assert bench.command("atidaryk Netflix televizoriuje")["reply"] == "Atidarau Netflix televizoriuje."
        assert fake.app == "netflix"
        real.refresh()
        snap = real.snapshot()
        assert snap["real"] and snap["power"] and snap["app_title"] == "Netflix" and snap["volume"] == 12
        assert any(e["text"].startswith("Paleisti programėlę") for e in snap["events"])
        real.press("VOLUMEUP")
        assert fake.volume == 13
        assert "nuotraukos nedavė" in real.capture()  # netikras televizorius ekrano nuotraukos neduoda
    finally:
        server.shutdown()


def test_real_mode_wake_reports_when_tv_does_not_wake(tmp_path, monkeypatch):
    from types import SimpleNamespace

    settings = SimpleNamespace(tv_ip="192.168.1.7", tv_mac="AA:BB:CC:00:11:22", tv_key="", tv_kind="webos",
                               tv_youtube_accounts="", tv_go3_profiles="", tv_go3_channels="")
    real = te.RealTv(settings, tmp_path, port_open=lambda ip, p: False)
    sent = []
    real.send_wake = lambda mac, ip="": sent.append((mac, ip))
    real.WAKE_WATCH_S = 0.1
    done = []
    monkeypatch.setattr(real, "_watch_wake", lambda mac, watch=real._watch_wake: done.append(watch(mac)))
    assert real.tv.run("on") == "Įjungiu televizorių."
    deadline = time.monotonic() + 10
    while not done and time.monotonic() < deadline:  # stebėjimas vyksta atskiroje gijoje
        time.sleep(0.02)
    assert sent == [("AA:BB:CC:00:11:22", "192.168.1.7")]
    texts = [e["text"] for e in real.events]
    assert texts[0].startswith("Wake-on-LAN: MAC AA:BB:CC:00:11:22, į 255.255.255.255, 192.168.1.255 ir tiesiai 192.168.1.7")
    assert "neatsibudo" in texts[-1]


def test_tv_is_default_and_answers_join_the_request(bench):
    """Ekrano nuotraukos atvejis: „įjunk youtube“, „televizoriuje“, „kalėdinių dainų playlista“ – be klausimų ratu."""
    out = bench.command("įjunk youtube")
    assert out["ok"] and out["how"].startswith("greita komanda: youtube") and bench.fake.app == te.YOUTUBE
    out = bench.command("kalėdinių dainų playlista")
    assert out["ok"] and "youtube_playlist" in out["how"]
    # atsakymas į Jarvio klausimą sujungiamas su ankstesniu prašymu
    bench.chat.append({"text": "paleisk kalėdinių dainų dainas", "reply": "Kompiuteryje ar televizoriuje?",
                       "at": te.time.time()})
    assert bench._quick("televizoriuje") == ("lg_tv", {"action": "youtube", "value": "kalėdinių dainų dainas",
                                                       "amount": 0})


def test_claude_gets_tv_only_note_and_recent_conversation(bench):
    bench.command("televizorius garsiau")
    ctx = bench.context()
    assert "valdai tik televizorių" in ctx and "Vartotojas: televizorius garsiau" in ctx


def test_youtube_screen_reports_video_and_title(tmp_path):
    from jarvis.yt_screen import YouTubeScreen

    notes = []
    yt = YouTubeScreen(tmp_path / "yt.json", "192.168.1.7", note=lambda *a, **k: notes.append(a),
                       title_of=lambda v: "Mariah Carey - All I Want For Christmas Is You")
    yt._set(video="aAkMkVFwAoo", state="Playing", time=12.0, duration=241.0)
    snap = yt.snapshot()
    assert snap["video"] == "aAkMkVFwAoo" and snap["title"].startswith("Mariah") and snap["state"] == "Playing"
    assert notes[-1][1] == "YouTube rodo: Mariah Carey - All I Want For Christmas Is You"
    yt._set(state="Paused", time=30.0, duration=241.0)  # ta pati daina – pavadinimas nebeieškomas
    assert yt.snapshot()["title"].startswith("Mariah") and len(notes) == 1
    yt.pair_code("1234 5678 9012")
    assert yt._code == "123456789012"
