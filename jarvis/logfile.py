"""Klaidų ir eigos žurnalas faile: logs/jarvis-<procesas>.log (pvz. logs/jarvis-server.log).

Iki šiol Jarvio išvestis buvo matoma tik konsolės lange, todėl nulūžus serveriui ar balso klientui
neišlikdavo jokio pėdsako. Kiekvienas procesas rašo į savo failą (Windows neleidžia kelioms
programoms kartu sukti to paties failo); failas pasisuka pasiekęs 1 MB, laikomos 3 senos kopijos.
"""

from __future__ import annotations

import copy
import logging
import logging.handlers
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_BYTES = 1_000_000
BACKUPS = 3
FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
# httpx kiekvieną užklausą rašo INFO lygiu: telefono apklausa kas 2 s užpildydavo žurnalą (4500 eilučių per
# vakarą), o kalendoriaus užklausose matėsi slaptas iCal adresas. Rašome tik jų įspėjimus ir klaidas.
QUIET = ("httpx", "httpcore", "hpack", "websockets")


def quiet_noisy_loggers() -> None:
    for name in QUIET:
        logging.getLogger(name).setLevel(logging.WARNING)


def log_dir() -> Path:
    return Path(os.environ.get("JARVIS_LOG_DIR") or ROOT / "logs")


def log_path(name: str) -> Path:
    return log_dir() / f"{name}.log"


def file_handler(name: str) -> logging.Handler | None:
    try:
        path = log_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS,
                                                       encoding="utf-8", delay=True)
    except OSError:
        return None  # žurnalas niekada neturi sutrukdyti Jarviui pasileisti
    handler.setFormatter(logging.Formatter(FORMAT))
    return handler


def setup(name: str) -> None:
    """Prideda failo žurnalą šakniniam logger'iui ir įrašo nesugautas klaidas (traceback)."""
    handler = file_handler(name)
    if handler is None:
        return
    quiet_noisy_loggers()
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level > logging.INFO or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)
    catch_crashes()


def catch_crashes() -> None:
    crash_log = logging.getLogger("jarvis.crash")
    previous = sys.excepthook

    def on_crash(kind, value, tb):
        if not issubclass(kind, KeyboardInterrupt):
            crash_log.critical("Nesugauta klaida", exc_info=(kind, value, tb))
        previous(kind, value, tb)

    def on_thread_crash(args):
        if args.exc_type is not SystemExit:
            crash_log.error("Klaida gijoje %s", getattr(args.thread, "name", "?"),
                            exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = on_crash
    threading.excepthook = on_thread_crash


def uvicorn_config(name: str) -> dict:
    """uvicorn žurnalo nustatymai + tas pats failas (uvicorn savo logger'ių į šakninį neperduoda)."""
    from uvicorn.config import LOGGING_CONFIG

    config = copy.deepcopy(LOGGING_CONFIG)
    path = log_path(name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return config
    config["formatters"]["file"] = {"format": FORMAT}
    config["handlers"]["file"] = {
        "class": "logging.handlers.RotatingFileHandler", "filename": str(path), "maxBytes": MAX_BYTES,
        "backupCount": BACKUPS, "encoding": "utf-8", "delay": True, "formatter": "file",
    }
    config["loggers"]["uvicorn"]["handlers"] = [*config["loggers"]["uvicorn"].get("handlers", []), "file"]
    # Jarvio moduliai (jarvis.*) rašo per šakninį logger'į: į konsolę ir į failą
    config["root"] = {"handlers": ["default", "file"], "level": "INFO"}
    for name in QUIET:
        config["loggers"][name] = {"level": "WARNING"}
    return config
