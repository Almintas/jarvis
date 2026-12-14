"""Jarvio įrankiai."""

from __future__ import annotations

from pathlib import Path

from .apps_control import DiscordControl, SpotifyControl
from .base import Toolbox
from .chrome import ChromeControl, load_sites
from .desktop import Desktop, default_desktop
from .game_mode import GameMode, load_game_mode
from .launch_app import AppLauncher
from .media import MediaControl
from .routines import Routines, load_routines
from .screen import ScreenReader
from .system import SystemControl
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
    toolbox = Toolbox(launcher, extra, chrome.sites)
    # Rutinos („darbo režimas“) vykdo kitus įrankius, todėl kuriamos jau turint visą įrankių rinkinį
    routines = Routines(toolbox, load_routines(routines_file or sites_file.parent / "routines.json"))
    routines.check()
    if routines.routines:
        toolbox.add(routines.tool())
        toolbox.matchers.append(routines)
    return toolbox
