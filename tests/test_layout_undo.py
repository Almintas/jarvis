"""Langų išdėstymas balsu, „Jarvis, atšauk“ ir kelių žingsnių užduočių pagalbinės dalys."""

from __future__ import annotations

import pytest

from jarvis.brain import drop_old_images
from jarvis.quick import QuickCommands
from jarvis.router import CommandRouter
from jarvis.tools import build_toolbox
from jarvis.tools.base import ToolError
from jarvis.tools.desktop import Window
from jarvis.tools.layout import WindowLayout
from jarvis.tools.undo import MAX_AGE_S, UndoLog
from jarvis.tools.windows import Proc, WindowManager

from .test_control import FakeDesktop
from .test_jarvis import ROOT

# Trys monitoriai: pagrindinis viduryje, kairysis ir dešinysis; darbo sritis be 40 px užduočių juostos
MAIN, LEFT, RIGHT = (0, 0, 1920, 1080), (-2560, 0, 0, 1440), (1920, 0, 3840, 1080)
AREAS = [(MAIN, (0, 0, 1920, 1040)), (LEFT, (-2560, 0, 0, 1400)), (RIGHT, (1920, 0, 3840, 1040))]

CHROME = Window(1, "Delfi - Google Chrome", 100, "chrome.exe")
WORD = Window(2, "Ataskaita.docx - Word", 101, "WINWORD.EXE")
HUD = Window(3, "Jarvis", 102, "msedge.exe")


class Log:
    def write(self, *_a, **_k):
        pass


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class LayoutDesktop(FakeDesktop):
    def __init__(self, windows=None):
        super().__init__(windows)
        self.rects = {w.hwnd: (100, 100, 900, 700) for w in self._windows}
        self.max: set[int] = set()
        self.restored: list[int] = []

    def rect(self, hwnd):
        return self.rects.get(hwnd)

    def is_maximized(self, hwnd):
        return hwnd in self.max

    def place(self, hwnd, rect):
        self.max.discard(hwnd)
        self.rects[hwnd] = rect

    def maximize(self, hwnd):
        self.max.add(hwnd)

    def restore(self, hwnd):
        self.max.discard(hwnd)
        self.restored.append(hwnd)


def layout(windows=None):
    desktop = LayoutDesktop(windows or [CHROME, WORD, HUD])
    wm = WindowManager(desktop, procs=lambda: [Proc(9, 0, "python.exe", "python -m jarvis")], self_pid=9)
    undo = UndoLog(windows=wm, clock=Clock())
    return WindowLayout(wm, areas=lambda: AREAS, undo=undo), desktop, undo


# ---------- langų išdėstymas ----------

def test_move_window_to_left_screen_and_maximize():
    lay, desktop, _ = layout()
    assert lay.act("move_to_screen", "chrome", screen="left") == "chrome – 2 ekrane."
    assert desktop.rects[CHROME.hwnd] == (-2560, 0, 0, 1400) and CHROME.hwnd in desktop.max


def test_move_by_number_middle_and_next():
    lay, desktop, _ = layout()
    lay.act("move_to_screen", "word", screen="3")
    assert desktop.rects[WORD.hwnd] == (1920, 0, 3840, 1040)
    lay.act("move_to_screen", "word", screen="middle")  # pagal x: kairysis, pagrindinis, dešinysis
    assert desktop.rects[WORD.hwnd] == (0, 0, 1920, 1040)
    lay.act("move_to_screen", "word", screen="next")  # iš vidurinio – į dešinį
    assert desktop.rects[WORD.hwnd] == (1920, 0, 3840, 1040)
    with pytest.raises(ToolError, match="Ekranų yra 3"):
        lay.act("move_to_screen", "word", screen="7")


def test_snap_halves_on_current_screen():
    lay, desktop, _ = layout()
    desktop.rects[CHROME.hwnd] = (2000, 100, 2500, 600)  # dešiniajame ekrane
    lay.act("snap_left", "chromą")  # lietuviška galūnė
    assert desktop.rects[CHROME.hwnd] == (1920, 0, 2880, 1040)
    lay.act("snap_right", "chrome", screen="1")
    assert desktop.rects[CHROME.hwnd] == (960, 0, 1920, 1040)


def test_split_two_windows_side_by_side():
    lay, desktop, _ = layout()
    assert "chrome kairėje, WINWORD dešinėje" in lay.act("split", "chrome", "word")
    assert desktop.rects[CHROME.hwnd] == (0, 0, 960, 1040)
    assert desktop.rects[WORD.hwnd] == (960, 0, 1920, 1040)


def test_split_without_names_uses_two_top_windows_not_jarvis():
    lay, desktop, _ = layout([HUD, CHROME, WORD])
    desktop.foreground = lambda: CHROME
    lay.act("split")
    assert desktop.rects[CHROME.hwnd] == (0, 0, 960, 1040)
    assert desktop.rects[WORD.hwnd] == (960, 0, 1920, 1040)
    assert desktop.rects[HUD.hwnd] == (100, 100, 900, 700)


def test_unknown_window_is_reported():
    lay, _, _ = layout()
    with pytest.raises(ToolError, match="neradau"):
        lay.act("snap_left", "excel")


def test_layout_undo_returns_windows():
    lay, desktop, undo = layout()
    desktop.max.add(CHROME.hwnd)
    lay.act("split", "chrome", "word")
    assert "Grąžinau langus" in undo.undo()
    assert desktop.rects[WORD.hwnd] == (100, 100, 900, 700) and CHROME.hwnd in desktop.max


@pytest.mark.parametrize("text, expected", [
    ("Perkelk Chrome į kairį ekraną", {"action": "move_to_screen", "window": "chrome", "screen": "left"}),
    ("Jarvis, perkelk Word į trečią monitorių", {"action": "move_to_screen", "window": "word", "screen": "3"}),
    ("permesk discord į kitą ekraną", {"action": "move_to_screen", "window": "discord", "screen": "next"}),
    ("perkelk Chrome į 2 ekraną", {"action": "move_to_screen", "window": "chrome", "screen": "2"}),
    ("Chrome į kairę pusę", {"action": "snap_left", "window": "chrome"}),
    ("perkelk Word į dešinę", {"action": "snap_right", "window": "word"}),
    ("padalink ekraną pusiau", {"action": "split", "window": "", "window2": ""}),
    ("padalink ekraną tarp Chrome ir Word", {"action": "split", "window": "chrome", "window2": "word"}),
])
def test_layout_quick_phrases(text, expected):
    lay, _, _ = layout()
    tool, args = lay.match(text)
    assert tool == "window_layout"
    assert {k: args[k] for k in expected} == expected


@pytest.mark.parametrize("text", ["perkelk failą į dokumentus", "kairė", "padalink", "kas yra kairėje pusėje ekrano"])
def test_layout_does_not_steal_other_commands(text):
    lay, _, _ = layout()
    assert lay.match(text) is None


# ---------- atšaukimas ----------

def toolbox_with(windows=None):
    from jarvis.tools.launch_app import AppLauncher, load_allowlist
    from jarvis.tools.system import SystemControl

    desktop = LayoutDesktop(windows if windows is not None else [CHROME, HUD])
    wm = WindowManager(desktop, procs=lambda: [Proc(9, 0, "python.exe", "python -m jarvis")], self_pid=9)
    spawned, closed = [], []
    launcher = AppLauncher(load_allowlist(ROOT / "config" / "apps.json"), spawn=spawned.append,
                           open_uri=spawned.append, close=lambda names, force=False: closed.append(names) or True)
    toolbox = build_toolbox(launcher, ROOT / "config" / "sites.json", desktop=desktop, windows=wm,
                            system=SystemControl(desktop, power=lambda a: closed.append(a),
                                                 set_notifications=lambda e: None))
    return toolbox, desktop, spawned, closed


def test_undo_volume_and_no_redo_loop():
    toolbox, desktop, _, _ = toolbox_with()
    toolbox.run("media_control", {"action": "volume_up", "amount": 20})
    desktop.keys.clear()
    assert toolbox.run("undo_last", {}).startswith("Atšaukiau garso")
    assert desktop.keys and all(k == ("volume_down",) for k in desktop.keys)
    with pytest.raises(ToolError, match="Nėra ką atšaukti"):
        toolbox.run("undo_last", {})  # pats atšaukimas neįsimenamas


def test_undo_goes_back_step_by_step():
    toolbox, desktop, _, _ = toolbox_with()
    toolbox.run("chrome_control", {"action": "new_tab", "tab_number": 0})
    toolbox.run("media_control", {"action": "mute", "amount": 0})
    desktop.keys.clear()
    toolbox.run("undo_last", {})
    toolbox.run("undo_last", {})
    assert desktop.keys[0] == ("volume_mute",) and desktop.keys[-1] == ("ctrl", "w")


def test_undo_launch_closes_only_new_window_of_that_app():
    toolbox, desktop, spawned, _ = toolbox_with()
    discord = Window(50, "Discord", 500, "Discord.exe")
    other = Window(51, "Be pavadinimo - Notepad", 501, "notepad.exe")

    def launch_appears():
        desktop._windows += [discord, other]

    state = toolbox.undo.before("launch_app", {"app_id": "discord"})
    launch_appears()
    toolbox.undo.after("launch_app", {"app_id": "discord"}, state)
    toolbox.run("undo_last", {})
    assert desktop.closed == [discord.hwnd]


def test_undo_launch_via_router_and_fallback_close():
    toolbox, desktop, spawned, closed = toolbox_with()
    router = CommandRouter(toolbox.launcher, Log(), toolbox, QuickCommands(toolbox.sites, toolbox.matchers))
    assert router.handle("paleisk Discord").text.startswith("Paleidžiu")
    reply = router.handle("Jarvis, atšauk")
    # Naujo lango neatsirado (testas) – uždaromas pagal proceso pavadinimą
    assert "Uždariau Discord" in reply.text and closed == [["Discord.exe"]]


def test_undo_typed_text_presses_ctrl_z_in_same_window():
    toolbox, desktop, _, _ = toolbox_with([Window(60, "Be pavadinimo - Notepad", 600, "Notepad.exe")])
    toolbox.undo.after("computer", {"action": "type", "text": "Labas"}, 60)
    toolbox.run("undo_last", {})
    assert desktop.keys[-1] == ("ctrl", "z")


def test_undo_shutdown_cancels_it():
    toolbox, _, _, power = toolbox_with()
    toolbox.run("power_control", {"action": "shutdown", "confirmed": True})
    toolbox.run("undo_last", {})
    assert power == ["shutdown", "cancel"]


def test_undo_minimize_restores_window():
    toolbox, desktop, _, _ = toolbox_with()
    toolbox.run("window_control", {"action": "minimize", "window": "chrome"})
    toolbox.run("undo_last", {})
    assert desktop.restored == [CHROME.hwnd]


def test_undo_expires():
    toolbox, _, _, _ = toolbox_with()
    toolbox.run("media_control", {"action": "mute", "amount": 0})
    toolbox.undo.entries[-1].at -= MAX_AGE_S + 1
    with pytest.raises(ToolError, match="Nėra ką atšaukti"):
        toolbox.run("undo_last", {})


def test_undo_phrase_does_not_override_pending_confirmation():
    toolbox, _, _, _ = toolbox_with()
    router = CommandRouter(toolbox.launcher, Log(), toolbox, QuickCommands(toolbox.sites, toolbox.matchers))
    toolbox.run("media_control", {"action": "mute", "amount": 0})
    confirm = next(m for m in toolbox.matchers if type(m).__name__ == "Confirmations")
    confirm.ask("ištrinti failą", lambda: "ištryniau")
    reply = router.handle("atšauk")
    assert "ištryniau" not in reply.text and toolbox.undo.entries  # atšauktas klausimas, ne garsas


# ---------- kelių žingsnių užduotys ----------

def test_only_last_screenshots_are_sent_again():
    def result(n):
        return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": str(n), "content": [
            {"type": "text", "text": f"vaizdas {n}"}, {"type": "image", "source": {"data": str(n)}}]}]}

    messages = [{"role": "user", "content": "atsisiųsk ir atidaryk"}] + [result(n) for n in range(5)]
    drop_old_images(messages, keep=3)
    images = [b["content"][1]["type"] for m in messages[1:] for b in m["content"]]
    assert images == ["text", "text", "image", "image", "image"]
