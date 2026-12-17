"""Jarvio įrankiai."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

from .apps_control import DiscordControl, SpotifyControl
from .base import Toolbox
from .chrome import ChromeControl, load_sites
from .computer import ComputerControl
from .confirm import Confirmations
from .desktop import Desktop, default_desktop
from .file_ops import FileOps
from .game_mode import GameMode, load_game_mode
from .launch_app import AppLauncher
from .layout import WindowLayout
from .media import MediaControl
from .programs import ProgramControl
from .routines import Routines, load_routines
from .screen import ScreenReader
from .system import SystemControl
from .undo import UndoLog
from .win_settings import WindowsSettings
from .windows import WindowManager


def build_toolbox(
    launcher: AppLauncher,
    sites_file: Path,
    desktop: Desktop | None = None,
    game_mode_file: Path | None = None,
    system: SystemControl | None = None,
    windows: WindowManager | None = None,
    routines_file: Path | None = None,
    screen: ScreenReader | None = None,
    programs: ProgramControl | None = None,
    computer: ComputerControl | None = None,
    file_ops: FileOps | None = None,
    win_settings: WindowsSettings | None = None,
) -> Toolbox:
    """Visi įrankiai: programos, Chrome, garsas, langai, terminalai, Spotify, Discord, kompiuteris, žaidimų režimas,
    ekrano matymas ir rutinos."""
    desktop = desktop or default_desktop()
    chrome = ChromeControl(desktop, load_sites(sites_file))
    windows = windows or WindowManager(desktop)
    system = system or SystemControl(desktop)
    game_file = game_mode_file or sites_file.parent / "game_mode.json"
    game = GameMode(launcher, windows, system, load_game_mode(game_file, launcher))
    extra = (
        chrome.tools()
        + [MediaControl(desktop).tool()]
        + windows.tools()
        + system.tools()
        + [SpotifyControl().tool(), DiscordControl(desktop).tool(), game.tool()]
        + [(screen or ScreenReader()).tool()]
    )
    # Bendras kompiuterio valdymas: bet kuri programa, pelė ir klaviatūra, failai, nustatymai.
    # Pavojingi veiksmai (ištrynimas, priverstinis uždarymas) laukia vartotojo „taip“.
    confirmations = Confirmations()
    computer = computer or ComputerControl(desktop)
    programs = programs or ProgramControl(windows, confirmations, launcher=launcher)
    programs.confirmations = confirmations
    file_ops = file_ops or FileOps(confirmations)
    file_ops.confirmations = confirmations
    extra += (
        programs.tools()
        + [computer.tool(), file_ops.tool(), (win_settings or WindowsSettings()).tool()]
        + [confirmations.tool()]
    )
    # „Jarvis, atšauk“ ir langų išdėstymas („perkelk Chrome į kairį ekraną“)
    undo = UndoLog(windows=windows, programs=programs)
    layout = WindowLayout(windows, undo=undo)
    extra += [layout.tool(), undo.tool()]
    toolbox = Toolbox(launcher, extra, chrome.sites)
    toolbox.chrome = chrome  # laiškų, kalendoriaus ir užsakymų puslapiai atidaromi Chrome
    toolbox.confirmations = confirmations  # laiškų siuntimas ir užsakymai laukia vartotojo „taip“
    toolbox.computer = computer  # apmokėjimo puslapiuose spausti leidžiama tik po vartotojo „taip“
    undo.toolbox = toolbox
    toolbox.undo = undo
    toolbox.matchers.append(confirmations)  # „taip“ / „ne“ į Jarvio klausimą „Ar tikrai?“
    toolbox.matchers += [undo, layout]
    toolbox.fallbacks.append(programs)  # „atidaryk Word“ – kai niekas kitas neatpažino
    if sys.platform == "win32" and programs.launcher is launcher:
        # Programų sąrašą (Start meniu) paruošiame fone, kad pirma „atidaryk ...“ komanda būtų greita
        threading.Thread(target=programs.programs, daemon=True, name="jarvis-programs").start()
    # Rutinos („darbo režimas“) vykdo kitus įrankius, todėl kuriamos jau turint visą įrankių rinkinį
    routines = Routines(toolbox, load_routines(routines_file or sites_file.parent / "routines.json"))
    routines.check()
    if routines.routines:
        toolbox.add(routines.tool())
        toolbox.matchers.append(routines)
    return toolbox
