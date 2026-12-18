"""Bendras kompiuterio valdymas: bet kuri programa, pelė ir klaviatūra, failai, nustatymai, patvirtinimai."""

from __future__ import annotations

import pytest
from PIL import Image

from jarvis.quick import QuickCommands
from jarvis.router import CommandRouter
from jarvis.tools import build_toolbox
from jarvis.tools.base import ToolError
from jarvis.tools.computer import ComputerControl, parse_keys
from jarvis.tools.confirm import CONFIRM_WINDOW_S, Confirmations
from jarvis.tools.desktop import Window
from jarvis.tools.file_ops import FileOps
from jarvis.tools.programs import Program, ProgramControl
from jarvis.tools.win_settings import WindowsSettings
from jarvis.tools.windows import Proc, WindowManager

from .test_control import FakeDesktop
from .test_jarvis import ROOT, Recorder


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class MouseDesktop(FakeDesktop):
    def __init__(self, windows=None):
        super().__init__(windows)
        self.mouse: list[tuple] = []

    def mouse_move(self, fx, fy):
        self.mouse.append(("move", round(fx, 3), round(fy, 3)))

    def mouse_button(self, button="left", down=True):
        self.mouse.append((button, down))

    def mouse_scroll(self, clicks, horizontal=False):
        self.mouse.append(("scroll", clicks))


NOTEPAD = Window(20, "Be pavadinimo - Notepad", 900, "Notepad.exe")
WORD = Window(21, "Ataskaita.docx - Word", 901, "WINWORD.EXE")
TERMINAL = Window(22, "PowerShell", 902, "WindowsTerminal.exe")
HUD = Window(23, "Jarvis", 903, "msedge.exe")
EXPLORER = Window(24, "Dokumentai", 904, "explorer.exe")


def computer(windows=None, size=(2560, 1600), look=True, clock=None):
    desktop = MouseDesktop(windows or [NOTEPAD])
    # monitors=[]: Windows kompiuteryje su keliais monitoriais testas kitaip imtų tikruosius ekranus
    c = ComputerControl(desktop, grab=lambda: Image.new("RGB", size), sleep=lambda s: None,
                        monitors=lambda: [], active=lambda: None, clock=clock or Clock())
    if look:  # pelę valdyti galima tik pasižiūrėjus į ekraną
        c.act("screenshot")
    return c, desktop


# ---------- pelė ir klaviatūra ----------

def test_screenshot_is_scaled_and_has_image():
    c, _ = computer()
    shot = c.act("screenshot")
    assert shot.image and "1280x800" in shot
    assert c.shot_size == (1280, 800)


def test_click_maps_screenshot_pixels_to_screen_fraction():
    c, desktop = computer()
    c.act("screenshot")
    result = c.act("click", x=640, y=400)
    assert ("move", 0.5, 0.501) in desktop.mouse
    assert desktop.mouse[-2:] == [("left", True), ("left", False)]
    assert result.image  # po veiksmo – naujas ekrano vaizdas


def test_double_and_right_click():
    c, desktop = computer()
    c.act("double_click", x=10, y=10)
    assert desktop.mouse.count(("left", True)) == 2
    c.act("right_click", x=10, y=10)
    assert ("right", True) in desktop.mouse


def test_click_outside_screen_is_refused():
    c, _ = computer()
    with pytest.raises(ToolError):
        c.act("click", x=5000, y=10)


def test_drag_and_scroll():
    c, desktop = computer()
    c.act("drag", x=0, y=0, to_x=100, to_y=100)
    assert desktop.mouse[1] == ("left", True) and desktop.mouse[-1] == ("left", False)
    c.act("scroll", amount=3)
    assert ("scroll", -3) in desktop.mouse  # teigiamas – žemyn


def test_type_and_keys():
    c, desktop = computer()
    c.act("type", text="Labas")
    c.act("key", text="Ctrl+S")
    assert desktop.typed == ["Labas"] and desktop.keys == [("ctrl", "s")]


def test_no_typing_into_terminal():
    c, desktop = computer([TERMINAL])
    with pytest.raises(ToolError):
        c.act("type", text="dir")
    with pytest.raises(ToolError):
        c.act("key", text="enter")
    assert desktop.typed == [] and desktop.keys == []


def test_click_needs_own_screenshot_first():
    """look_at_screen vaizdas kitokio dydžio: jo koordinatėmis spausti negalima."""
    c, desktop = computer(look=False)
    with pytest.raises(ToolError, match="screenshot"):
        c.act("click", x=10, y=10)
    assert desktop.mouse == []
    c.act("type", text="Labas")  # klaviatūrai ekrano vaizdo nereikia
    assert desktop.typed == ["Labas"]


def test_stale_screenshot_must_be_refreshed():
    clock = Clock()
    c, desktop = computer(clock=clock)
    clock.now += 600
    with pytest.raises(ToolError, match="pasenęs"):
        c.act("click", x=10, y=10)
    c.act("screenshot")
    c.act("click", x=10, y=10)
    assert ("left", True) in desktop.mouse


def test_command_with_full_path_is_blocked():
    c, desktop = computer([EXPLORER])
    for text in (r"C:\Windows\System32\cmd.exe", r'"C:\Program Files\PowerShell\7\pwsh.exe" -c x',
                 "%ComSpec% /c del x", "start powershell.exe", "Labas\nreg add HKCU\\x"):
        with pytest.raises(ToolError, match="komand"):
            c.act("type", text=text)
    assert desktop.typed == []
    # Įprastas tekstas su tais pačiais žodžiais leidžiamas
    c.act("type", text="Rytoj bash kursas, cmd ir sc santrumpos")
    assert desktop.typed == ["Rytoj bash kursas, cmd ir sc santrumpos"]


def test_task_manager_typing_allowed_but_not_run_new_task():
    c, desktop = computer([Window(30, "Task Manager", 905, "Taskmgr.exe")])
    c.act("type", text="chrome")
    assert desktop.typed == ["chrome"]
    for title in ("Create new task", "Kurti naują užduotį"):
        c, desktop = computer([Window(31, title, 905, "Taskmgr.exe")])
        with pytest.raises(ToolError, match="naują užduotį"):
            c.act("type", text="notepad")
        assert desktop.typed == []


def test_plus_key_alone():
    assert parse_keys("+") == ("plus",)
    assert parse_keys("ctrl++") == ("ctrl", "plus")


def test_command_like_text_and_run_dialog_are_blocked():
    c, desktop = computer([EXPLORER])
    with pytest.raises(ToolError):
        c.act("type", text="powershell -c Remove-Item x")
    with pytest.raises(ToolError):
        c.act("key", text="win+r")
    assert desktop.typed == [] and desktop.keys == []


def test_parse_keys():
    assert parse_keys("Control+Shift+t") == ("ctrl", "shift", "t")
    assert parse_keys("alt+f4") == ("alt", "f4")
    assert parse_keys("return") == ("enter",)
    with pytest.raises(ToolError):
        parse_keys("ctrl+nesamas")
    with pytest.raises(ToolError):
        parse_keys("r+win")


# ---------- programos ----------

PROGRAMS = [
    Program("Word", r"C:\Start\Word.lnk"),
    Program("WordPad", r"C:\Start\WordPad.lnk"),
    Program("Calculator", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", store=True),
    Program("Settings", "windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel",
            store=True),
    Program("Uninstall Steam", r"C:\Start\Uninstall Steam.lnk"),
    Program("Steam", r"C:\Start\Steam.lnk"),
]


def programs(windows=None, procs=None):
    desktop = MouseDesktop(windows or [NOTEPAD, WORD, HUD, TERMINAL])
    wm = WindowManager(desktop, procs=lambda: procs or [Proc(1, 0, "python.exe", "python -m jarvis")], self_pid=1)
    started, killed = [], []
    confirm = Confirmations(clock=Clock())
    pc = ProgramControl(wm, confirm, programs=lambda: list(PROGRAMS), start=started.append, kill=killed.append)
    return pc, desktop, started, killed, confirm


def test_open_any_program_by_name_and_lithuanian_name():
    pc, _, started, _, _ = programs()
    assert pc.open("word") == "Atidarau Word."
    assert started[-1].name == "Word"  # ne WordPad
    pc.open("skaičiuotuvą")
    assert started[-1].name == "Calculator"
    pc.open("nustatymus")
    assert started[-1].name == "Settings"


def test_uninstallers_are_never_started():
    pc, _, started, _, _ = programs()
    pc.open("steam")
    assert started[-1].name == "Steam"
    assert all("Uninstall" not in p.name for p in pc.programs())


def test_unknown_program_suggests_similar():
    pc, _, started, _, _ = programs()
    with pytest.raises(ToolError, match="neradau"):
        pc.open("photoshop")
    assert started == []


def test_close_program_gracefully():
    pc, desktop, _, _, _ = programs()
    assert pc.close("word").startswith("Uždarau WINWORD")
    assert desktop.closed == [WORD.hwnd]


def test_close_program_never_touches_jarvis_or_terminals():
    pc, desktop, _, _, _ = programs()
    with pytest.raises(ToolError):
        pc.close("jarvis")
    with pytest.raises(ToolError):
        pc.close("powershell")
    assert desktop.closed == []


def test_force_close_needs_confirmation():
    pc, _, _, killed, confirm = programs()
    question = pc.close("notepad", force=True)
    assert "Ar tikrai" in question and killed == []
    assert "Priverstinai" in confirm.confirm()
    assert killed == [NOTEPAD.pid]


def test_force_close_store_app_kills_real_process_not_frame_host():
    """Skaičiuotuvo langas priklauso ApplicationFrameHost.exe, kurio žudyti negalima (bendras visoms programoms)."""
    calc = Window(40, "Calculator", 950, "ApplicationFrameHost.exe")
    procs = [Proc(1, 0, "python.exe", "python -m jarvis"), Proc(950, 2, "ApplicationFrameHost.exe"),
             Proc(951, 2, "CalculatorApp.exe")]
    pc, _, _, killed, confirm = programs([calc], procs)
    assert "Ar tikrai" in pc.close("skaičiuotuvą", force=True)
    confirm.confirm()
    assert killed == [951]


def test_confirmation_expires_and_can_be_cancelled():
    clock = Clock()
    c = Confirmations(clock=clock)
    ran = []
    c.ask("ištrinti x", lambda: ran.append(1) or "ok")
    assert c.match("ne") == ("confirm_action", {"action": "cancel"})
    clock.now += CONFIRM_WINDOW_S + 1
    assert c.match("taip") is None
    with pytest.raises(ToolError):
        c.confirm()
    assert ran == []


# ---------- failai ----------

@pytest.fixture
def home(tmp_path):
    for name in ("Desktop", "Documents", "Downloads"):
        (tmp_path / name).mkdir()
    return tmp_path


def files(home):
    recycled = []
    confirm = Confirmations(clock=Clock())
    return FileOps(confirm, home=home, recycle=recycled.append, reveal=lambda p: None), recycled, confirm


def test_create_move_rename_copy(home):
    ops, _, _ = files(home)
    assert "Sukūriau" in ops.run("create_folder", "Darbalaukis/Projektai")
    assert (home / "Desktop" / "Projektai").is_dir()
    ops.run("create_text_file", "Dokumentai/pirkiniai", text="pienas")
    assert (home / "Documents" / "pirkiniai.txt").read_text(encoding="utf-8") == "pienas"
    ops.run("move", "Dokumentai/pirkiniai.txt", to="Darbalaukis/Projektai")
    assert (home / "Desktop" / "Projektai" / "pirkiniai.txt").exists()
    ops.run("rename", "Darbalaukis/Projektai/pirkiniai.txt", to="sarasas")
    assert (home / "Desktop" / "Projektai" / "sarasas.txt").exists()
    ops.run("copy", "Darbalaukis/Projektai", to="Atsisiuntimai")
    assert (home / "Downloads" / "Projektai" / "sarasas.txt").exists()
    assert "sarasas.txt" in ops.run("list", "Darbalaukis/Projektai")


def test_files_never_overwritten_or_outside_home(home, tmp_path_factory):
    ops, _, _ = files(home)
    (home / "Desktop" / "a.txt").write_text("1")
    (home / "Documents" / "a.txt").write_text("2")
    with pytest.raises(ToolError, match="neperrašau"):
        ops.run("move", "Darbalaukis/a.txt", to="Dokumentai")
    outside = tmp_path_factory.mktemp("kitur")
    with pytest.raises(ToolError, match="vartotojo aplanke"):
        ops.run("list", str(outside))
    with pytest.raises(ToolError):
        ops.run("list", "../")
    (home / "AppData").mkdir()
    with pytest.raises(ToolError):
        ops.run("list", str(home / "AppData"))
    with pytest.raises(ToolError):
        ops.run("rename", "Darbalaukis/a.txt", to="a.exe")


def test_delete_goes_to_recycle_bin_only_after_yes(home):
    ops, recycled, confirm = files(home)
    (home / "Desktop" / "senas.txt").write_text("x")
    question = ops.run("delete", "Darbalaukis/senas.txt")
    assert "Ar tikrai" in question and recycled == []
    assert "Šiukšlinę" in confirm.confirm()
    assert recycled == [home / "Desktop" / "senas.txt"]
    with pytest.raises(ToolError):
        ops.run("delete", "Darbalaukis")


# ---------- nustatymai ----------

def test_windows_settings():
    opened, levels, dark = [], [], []
    s = WindowsSettings(open_uri=opened.append, set_brightness=levels.append, get_brightness=lambda: 95,
                        set_dark=dark.append)
    s.run("open", "bluetooth")
    assert opened == ["ms-settings:bluetooth"]
    assert s.run("brightness_up", amount=10) == "Ryškumas 100 procentų."
    s.run("brightness_set", amount=40)
    assert levels == [100, 40]
    s.run("dark_mode")
    assert dark == [True]
    with pytest.raises(ToolError):
        s.run("open", "nesamas")


# ---------- greitos komandos per maršrutizatorių ----------

def test_router_opens_any_program_and_yes_confirms(tmp_path, apps, log, monkeypatch):
    from jarvis.tools import programs as programs_module

    started = []
    monkeypatch.setattr(programs_module, "_default_programs", lambda: list(PROGRAMS))
    monkeypatch.setattr(programs_module, "_default_start", started.append)
    rec = Recorder()
    launcher = rec.launcher(apps)
    desktop = MouseDesktop([NOTEPAD])
    toolbox = build_toolbox(launcher, ROOT / "config" / "sites.json", desktop=desktop,
                            windows=WindowManager(desktop, procs=lambda: [], self_pid=1))
    router = CommandRouter(launcher, log, toolbox, QuickCommands(toolbox.sites, toolbox.matchers))

    reply = router.handle("Jarvis, atidaryk Word")
    assert reply is not None and reply.text == "Atidarau Word."
    assert started[-1].name == "Word"
    assert router.handle("atidaryk tą dalyką, kurį vakar žiūrėjau") is None  # tegul sprendžia Claude

    reply = router.handle("uždaryk notepad")
    assert reply is not None and desktop.closed == [NOTEPAD.hwnd]

    # „taip“ be laukiančio klausimo – ne mūsų reikalas
    assert toolbox.run("confirm_action", {"action": "cancel"}) == "Nėra ko atšaukti."
    question = toolbox.run("close_program", {"name": "notepad", "force": True})
    assert "Ar tikrai" in question
    reply = router.handle("taip")
    assert reply is not None and "Priverstinai" in reply.text


def test_new_tools_are_registered(apps):
    toolbox = build_toolbox(Recorder().launcher(apps), ROOT / "config" / "sites.json", desktop=MouseDesktop())
    for name in ("open_program", "close_program", "list_programs", "computer", "manage_files",
                 "windows_settings", "confirm_action"):
        assert name in toolbox.names


def test_screenshot_jpeg_stays_small_even_for_detailed_images():
    """Žemėlapis per kelis ekranus: JPEG turi tilpti į vieną Claude pranešimą (anksčiau „Failed to decode JSON“)."""
    import numpy as np
    from PIL import Image

    from jarvis.tools.screen import MAX_BYTES, to_jpeg

    noise = np.random.default_rng(1).integers(0, 255, (1080, 5760, 3), dtype=np.uint8)
    assert len(to_jpeg(Image.fromarray(noise))) <= MAX_BYTES


# ---------- keli monitoriai ----------

class MultiDesktop(MouseDesktop):
    def mouse_move(self, fx, fy, virtual=False):
        self.mouse.append(("move", round(fx, 4), round(fy, 4), virtual))


MAIN, LEFT, RIGHT = (0, 0, 1920, 1080), (-2560, 0, 0, 1440), (1920, 0, 3840, 1080)


def multi(active=RIGHT):
    desktop = MultiDesktop([NOTEPAD])
    grabbed = []

    def grab(bbox=None):
        grabbed.append(bbox)
        l, t, r, b = bbox
        return Image.new("RGB", (r - l, b - t))

    c = ComputerControl(desktop, grab=grab, sleep=lambda s: None, monitors=lambda: [RIGHT, LEFT, MAIN],
                        active=lambda: active)
    return c, desktop, grabbed


def test_order_monitors_puts_primary_first():
    from jarvis.tools.screen import order_monitors

    assert order_monitors([RIGHT, LEFT, MAIN]) == [MAIN, LEFT, RIGHT]


def test_first_screenshot_shows_monitor_with_active_window():
    c, _, grabbed = multi(active=RIGHT)
    shot = c.act("screenshot")
    assert grabbed == [RIGHT] and "3 ekranas iš 3" in shot and "screen=1, 2" in shot


def test_click_on_other_monitor_maps_to_virtual_desktop():
    """Logai: „negaliu valdyti pelės kituose ekranuose, tik ten, kur HUD“."""
    c, desktop, grabbed = multi()
    c.act("screenshot", screen=2)  # kairysis 2560x1440 -> 1280x720
    assert grabbed[-1] == LEFT and c.shot_size == (1280, 720)
    c.act("click", x=640, y=360)
    # taškas (-1279, 721) virtualiame darbalaukyje nuo -2560 iki 3840 pločio ir 0..1440 aukščio
    assert ("move", 0.2002, 0.5007, True) in desktop.mouse
    assert grabbed[-1] == LEFT  # po veiksmo – to paties ekrano vaizdas

    c.act("screenshot", screen=3)
    desktop.mouse.clear()
    c.act("click", x=0, y=0)
    assert desktop.mouse[0] == ("move", round((1920 + 0.75 + 2560) / 6400, 4), round(0.75 / 1440, 4), True)


def test_wrong_screen_number_and_click_without_looking():
    c, _, _ = multi()
    with pytest.raises(ToolError, match="nuo 1 iki 3"):
        c.act("screenshot", screen=5)
    c.act("screenshot", screen=1)
    with pytest.raises(ToolError, match="Pirma pasižiūrėk į 2 ekraną"):
        c.act("click", x=10, y=10, screen=2)


def test_single_monitor_keeps_old_behaviour():
    c, desktop = computer()
    c._monitors = lambda: [MAIN]
    c.act("click", x=640, y=400)
    assert ("move", 0.5, 0.501) in desktop.mouse


# ---------- Jarvio pelė netrukdo vartotojo pelei ----------

class ExactDesktop(MouseDesktop):
    """Windows valdymas su tiksliu pelės nustatymu (fiziniais pikseliais) ir grąžinimu atgal."""

    def __init__(self, windows=None, cursor=(5, 5)):
        super().__init__(windows)
        self.cursor = cursor
        self.trail: list[tuple[int, int]] = []

    def cursor_pos(self):
        return self.cursor

    def cursor_to(self, px, py):
        self.cursor = (px, py)
        self.trail.append((px, py))
        self.mouse.append(("to", px, py))


def test_click_hits_exact_pixel_and_returns_users_mouse():
    desktop = ExactDesktop([NOTEPAD], cursor=(123, 456))
    c = ComputerControl(desktop, grab=lambda *a: Image.new("RGB", (2560, 1600)), sleep=lambda s: None,
                        monitors=lambda: [], active=lambda: None)
    c.act("screenshot")
    c.act("click", x=640, y=400)
    assert ("to", 1280, 800) in desktop.mouse  # 2× mažesnio vaizdo taškas -> tikras pikselis
    assert desktop.mouse.index(("to", 1280, 800)) < desktop.mouse.index(("left", True))
    assert desktop.cursor == (123, 456)  # vartotojo pelė grąžinta


def test_click_on_second_monitor_uses_its_physical_rect():
    screens = [(0, 0, 1920, 1080), (-1920, 0, 0, 1080)]
    desktop = ExactDesktop([NOTEPAD], cursor=(10, 10))
    c = ComputerControl(desktop, grab=lambda *a: Image.new("RGB", (1920, 1080)), sleep=lambda s: None,
                        monitors=lambda: screens, active=lambda: screens[0])
    shot = c.act("screenshot", screen=2)
    w, h = c.shot_size
    c.act("click", x=w // 2, y=h // 2, screen=2)
    px, py = desktop.trail[0]
    assert -1000 < px < -920 and 500 < py < 580  # antro (kairiojo) ekrano vidurys
    assert desktop.cursor == (10, 10) and shot.image


def test_drag_and_scroll_return_users_mouse_but_move_keeps_it():
    desktop = ExactDesktop([NOTEPAD], cursor=(7, 7))
    c = ComputerControl(desktop, grab=lambda *a: Image.new("RGB", (1280, 800)), sleep=lambda s: None,
                        monitors=lambda: [], active=lambda: None)
    c.act("screenshot")
    c.act("drag", x=10, y=10, to_x=100, to_y=100)
    assert desktop.cursor == (7, 7) and ("left", False) in desktop.mouse
    c.act("scroll", x=50, y=50, amount=2)
    assert desktop.cursor == (7, 7)
    c.act("move", x=50, y=50)
    assert desktop.cursor == (50, 50)
