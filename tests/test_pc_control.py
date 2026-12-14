"""Spotify, Discord, ekrano nuotrauka, kompiuterio maitinimas ir žaidimų režimas (su netikru Windows valdymu)."""

from __future__ import annotations

import json

import pytest

from jarvis.quick import QuickCommands
from jarvis.router import CommandRouter
from jarvis.tools import build_toolbox
from jarvis.tools.apps_control import DiscordControl, SpotifyControl
from jarvis.tools.base import ToolError
from jarvis.tools.desktop import Window
from jarvis.tools.game_mode import GameMode, GameModeConfig, load_game_mode
from jarvis.tools.system import CONFIRM_WINDOW_S, SystemControl

from .test_control import NOTEPAD, FakeDesktop, manager
from .test_jarvis import ROOT, Recorder

DISCORD = Window(10, "#bendras - Discord", 700, "Discord.exe")
RAID = Window(11, "Raid: Shadow Legends", 800, "Raid.exe")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def system(desktop=None):
    calls, notes, clock = [], [], Clock()
    s = SystemControl(desktop or FakeDesktop(), power=calls.append, set_notifications=notes.append, clock=clock)
    return s, calls, notes, clock


@pytest.fixture
def sites():
    from jarvis.tools.chrome import load_sites

    return load_sites(ROOT / "config" / "sites.json")


# ---------- kompiuteris ----------

def test_screenshot_uses_win_printscreen():
    d = FakeDesktop()
    s, _, _, _ = system(d)
    assert "Ekrano nuotrauka" in s.screenshot()
    assert d.keys == [("win", "printscreen")]


def test_lock_and_sleep_run_immediately():
    s, calls, _, _ = system()
    s.power("lock")
    s.power("sleep")
    assert calls == ["lock", "sleep"]


def test_shutdown_asks_first_and_runs_only_after_confirmation():
    s, calls, _, _ = system()
    assert s.power("shutdown") == "Ar tikrai išjungti kompiuterį? Pasakyk „taip“."
    assert calls == []
    assert "išsijungs po 30 sekundžių" in s.power("confirm")
    assert calls == ["shutdown"]
    with pytest.raises(ToolError):  # antrą kartą patvirtinti nebėra ko
        s.power("confirm")


def test_confirmation_expires():
    s, calls, _, clock = system()
    s.power("restart")
    clock.now += CONFIRM_WINDOW_S + 1
    with pytest.raises(ToolError):
        s.power("confirm")
    assert calls == []


def test_confirm_without_question_does_nothing():
    s, calls, _, _ = system()
    with pytest.raises(ToolError):
        s.power("confirm")
    assert calls == []


def test_cancel_clears_pending_and_aborts_shutdown():
    s, calls, _, _ = system()
    s.power("shutdown")
    s.power("cancel")
    with pytest.raises(ToolError):
        s.power("confirm")
    assert calls == ["cancel"]


# ---------- Spotify ir Discord ----------

def test_spotify_search_opens_spotify_uri():
    opened = []
    sp = SpotifyControl(open_uri=opened.append)
    assert sp.search("Imagine  Dragons") == "Spotify ieškau „Imagine Dragons“."
    assert opened == ["spotify:search:Imagine%20Dragons"]
    with pytest.raises(ToolError):
        sp.search(" ")


def test_spotify_not_installed():
    def fail(_uri):
        raise OSError("no handler")

    with pytest.raises(ToolError, match="Spotify"):
        SpotifyControl(open_uri=fail).search("Queen")


def test_discord_mute_focuses_discord_and_returns_to_game():
    d = FakeDesktop([RAID, DISCORD])
    assert DiscordControl(d).act("mute") == "Discord mikrofoną perjungiau."
    assert d.focused == [DISCORD.hwnd, RAID.hwnd]
    assert d.keys == [("ctrl", "shift", "m")]
    DiscordControl(d).act("deafen")
    assert d.keys[-1] == ("ctrl", "shift", "d")


def test_discord_not_open():
    with pytest.raises(ToolError, match="Discord neatidarytas"):
        DiscordControl(FakeDesktop([NOTEPAD])).act("mute")


# ---------- žaidimų režimas ----------

def game(apps, config=GameModeConfig(launch=("raid",), close_apps=("spotify",))):
    rec = Recorder()
    launcher = rec.launcher(apps)
    wm, killed = manager()
    s, _, notes, _ = system()
    return GameMode(launcher, wm, s, config), rec, killed, notes


def test_game_mode_closes_apps_silences_and_launches_raid(apps):
    g, rec, killed, notes = game(apps)
    reply = g.start()
    assert rec.closed == [["Spotify.exe"]]
    assert killed == [25992]  # tik tuščias terminalas, ne Jarvio ir ne su npm
    assert notes == [False]
    assert len(rec.spawned) == 1 and "PlariumPlay" in rec.spawned[0][0]
    assert reply == (
        "Žaidimų režimas įjungtas: uždariau Spotify, tuščius terminalus, nutildžiau pranešimus, "
        "paleidžiu Raid: Shadow Legends."
    )
    assert g.stop() == "Žaidimų režimas baigtas, pranešimai vėl įjungti."
    assert notes == [False, True]


def test_game_mode_continues_when_a_step_fails(apps):
    g, rec, _, _ = game(apps)

    def broken(_enabled):
        raise ToolError("Šis veiksmas veikia tik Windows kompiuteryje.")

    g.system._set_notifications = broken
    reply = g.start()
    assert "Nepavyko nutildyti pranešimų" in reply
    assert rec.spawned  # Raid vis tiek paleistas


def test_game_mode_config_is_validated(apps, tmp_path):
    rec = Recorder()
    launcher = rec.launcher(apps)
    p = tmp_path / "game_mode.json"
    p.write_text(json.dumps({"launch": ["raid"], "close_apps": ["notepad"]}))
    with pytest.raises(ValueError):
        load_game_mode(p, launcher)
    p.write_text(json.dumps({"launch": ["minecraft"]}))
    with pytest.raises(ValueError):
        load_game_mode(p, launcher)
    shipped = load_game_mode(ROOT / "config" / "game_mode.json", launcher)
    assert shipped.launch == ("raid",)


# ---------- greitos komandos ----------

@pytest.mark.parametrize(
    "phrase, expected",
    [
        ("Padaryk ekrano nuotrauką", ("screenshot", {})),
        ("Užrakink kompiuterį", ("power_control", {"action": "lock", "confirmed": False})),
        ("užmigdyk kompiuterį", ("power_control", {"action": "sleep", "confirmed": False})),
        ("Išjunk kompiuterį", ("power_control", {"action": "shutdown", "confirmed": False})),
        ("Perkrauk kompiuterį", ("power_control", {"action": "restart", "confirmed": False})),
        ("Taip", ("power_control", {"action": "confirm", "confirmed": False})),
        ("Atšauk išjungimą", ("power_control", {"action": "cancel", "confirmed": False})),
        ("Išjunk mikrofoną", ("discord_control", {"action": "mute"})),
        ("Nutildyk Discord", ("discord_control", {"action": "deafen"})),
        ("Žaidimų režimas", ("game_mode", {"action": "start"})),
        ("Jarvis, įjunk žaidimų režimą", ("game_mode", {"action": "start"})),
        ("Baik žaidimų režimą", ("game_mode", {"action": "stop"})),
        ("Paleisk Believer per Spotify", ("spotify_search", {"query": "believer"})),
        ("Spotify Imagine Dragons", ("spotify_search", {"query": "imagine dragons"})),
        ("Perjunk į Discord", ("window_control", {"action": "focus", "window": "discord"})),
        # senos komandos nepasikeitė
        ("perkrauk", ("chrome_control", {"action": "reload", "tab_number": 0})),
        ("nutildyk", ("media_control", {"action": "mute", "amount": 0})),
    ],
)
def test_quick_commands(sites, phrase, expected):
    assert QuickCommands(sites).match(phrase) == expected


def test_router_shutdown_flow_and_app_commands(apps, log, sites, tmp_path):
    rec = Recorder()
    launcher = rec.launcher(apps)
    s, calls, _, _ = system()
    tb = build_toolbox(launcher, ROOT / "config" / "sites.json", FakeDesktop(), system=s, windows=manager()[0])
    router = CommandRouter(launcher, log, tb, QuickCommands(tb.sites))
    assert router.handle("Jarvis, išjunk kompiuterį").text == "Ar tikrai išjungti kompiuterį? Pasakyk „taip“."
    assert calls == []
    assert router.handle("taip").text.startswith("Kompiuteris išsijungs po 30 sekundžių.")
    assert calls == ["shutdown"]
    assert router.handle("atšauk išjungimą").text == "Atšaukiau, kompiuteris neišsijungs."
    # Spotify ir Discord paleidžiami ir uždaromi kaip programos
    assert router.handle("paleisk spotify").text == "Paleidžiu Spotify."
    assert rec.opened == ["spotify:"]
    assert router.handle("uždaryk discord").text == "Uždariau Discord."
    assert rec.closed == [["Discord.exe"]]
    for name in ("spotify_search", "discord_control", "screenshot", "power_control", "notifications", "game_mode"):
        assert name in tb.names


def test_yes_without_pending_question_goes_to_claude(apps, log, sites):
    # Pokalbyje „taip“ dažnai atsako į Claude klausimą – jo negalima paversti „Nėra ko patvirtinti“
    rec = Recorder()
    launcher = rec.launcher(apps)
    s, calls, _, _ = system()
    tb = build_toolbox(launcher, ROOT / "config" / "sites.json", FakeDesktop(), system=s, windows=manager()[0])
    router = CommandRouter(launcher, log, tb, QuickCommands(tb.sites))
    assert router.handle("taip") is None
    assert router.handle("jo") is None
    assert calls == []


@pytest.mark.parametrize("phrase", ["išjunk YouTube", "Jarvis, išjunk jutubą", "uždaryk YouTube Believer",
                                    "išjunk Spotify Believer", "išjunk Delfi"])
def test_close_words_never_open_or_play(sites, phrase):
    # „isjunk“ panašus į „ijunk“: anksčiau „išjunk YouTube“ atidarydavo YouTube
    found = QuickCommands(sites).match(phrase)
    assert found is None or found[0] not in ("open_website", "youtube_play", "spotify_search", "web_search")
