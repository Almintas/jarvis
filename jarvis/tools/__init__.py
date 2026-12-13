"""Jarvio įrankiai."""

from __future__ import annotations

from pathlib import Path

from .base import Toolbox
from .chrome import ChromeControl, load_sites
from .desktop import Desktop, default_desktop
from .launch_app import AppLauncher
from .media import MediaControl
from .windows import WindowManager


def build_toolbox(launcher: AppLauncher, sites_file: Path, desktop: Desktop | None = None) -> Toolbox:
    """Visi įrankiai: programos, Chrome, garsas, langai ir terminalai."""
    desktop = desktop or default_desktop()
    chrome = ChromeControl(desktop, load_sites(sites_file))
    extra = chrome.tools() + [MediaControl(desktop).tool()] + WindowManager(desktop).tools()
    return Toolbox(launcher, extra, chrome.sites)
