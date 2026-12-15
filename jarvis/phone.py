"""Telefonas HUD įrenginių skydelyje: ar Jarvis programėlė prisijungusi, baterija ir „Rasti telefoną“.

Programėlė kas ~15–30 s kreipiasi į serverį (antraštė X-Jarvis-Source: phone), todėl iš to matome, ar ji
gyva. Kas minutę ji dar atsiunčia POST /phone/status su baterija ir įkrovimu. Paskutinė būsena išsaugoma
diske, kad po serverio paleidimo iš naujo skydelis rodytų „paskutinį kartą matytas …“, o ne tuščią eilutę.

„Rasti telefoną“ – pranešimas `find_phone`, skirtas tik telefonui: programėlė jį gavusi garsiai skamba
(žadintuvo garsu, todėl girdėti ir begarsiame režime), kol paspaudžiamas „Radau“.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .tools.base import Tool, tool

log = logging.getLogger("jarvis")

# Programėlė tikrina serverį kas 15–30 s; po 90 s tylos laikome, kad ji neprisijungusi
ONLINE_S = 90.0
# Būsena į diską rašoma ne dažniau kaip kas 5 min. (ir iškart, kai pasikeičia įkrovimas)
SAVE_EVERY_S = 300.0


class Phone:
    def __init__(self, path: Path | None, announcer, clock: Callable[[], float] = time.time):
        self.path = path
        self.announcer = announcer
        self.clock = clock
        self._lock = threading.Lock()
        self.last_seen: float | None = None
        self.battery: int | None = None
        self.charging: bool | None = None
        self.home: bool | None = None
        self.reported_at: float | None = None
        self.ring_at: float | None = None
        self._saved_at = 0.0
        self._load()

    # ---- programėlės pranešimai ----
    def seen(self) -> None:
        """Bet kuri telefono užklausa su teisingu slaptažodžiu: programėlė gyva."""
        with self._lock:
            self.last_seen = self.clock()

    def report(self, battery: int | None = None, charging: bool | None = None, home: bool | None = None) -> dict:
        with self._lock:
            now = self.clock()
            changed = charging is not None and charging != self.charging
            self.last_seen = now
            self.reported_at = now
            if battery is not None:
                self.battery = max(0, min(100, int(battery)))
            if charging is not None:
                self.charging = bool(charging)
            if home is not None:
                self.home = bool(home)
            if changed or now - self._saved_at >= SAVE_EVERY_S:
                self._save_locked()
        return self.status()

    # ---- skydeliui ----
    def status(self) -> dict:
        with self._lock:
            if self.last_seen is None:
                return {"seen": False, "online": False}
            now = self.clock()
            out: dict[str, Any] = {
                "seen": True,
                "online": now - self.last_seen <= ONLINE_S,
                "last_seen": datetime.fromtimestamp(self.last_seen).astimezone().isoformat(timespec="seconds"),
                "ago_s": max(0, round(now - self.last_seen)),
            }
            if self.battery is not None:
                out["battery"] = self.battery
            if self.charging is not None:
                out["charging"] = self.charging
            if self.home is not None:
                out["home"] = self.home
            if self.ring_at is not None and now - self.ring_at < 60:
                out["ringing"] = True
            return out

    # ---- „Rasti telefoną“ ----
    def ring(self) -> str:
        st = self.status()
        self.announcer.add("Ieškote telefono? Aš čia!", kind="find_phone", only="phone")
        with self._lock:
            self.ring_at = self.clock()
        if not st.get("online"):
            return ("Telefonas dabar neprisijungęs. Jei per 10 minučių prisijungs, iškart suskambės.")
        return "Telefonas skamba."

    def tool(self) -> Tool:
        return tool(
            "find_phone",
            "Rasti telefoną: Jarvis programėlė telefone garsiai suskamba (net begarsiame režime), kol paspaudžiama "
            "„Radau“. Naudok, kai vartotojas sako „kur mano telefonas“, „surask telefoną“, „paskambink į telefoną“.",
            {},
            lambda _args: self.ring(),
        )

    # ---- diskas ----
    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        seen = data.get("last_seen")
        self.last_seen = float(seen) if isinstance(seen, (int, float)) else None
        self.battery = data.get("battery") if isinstance(data.get("battery"), int) else None
        self.charging = data.get("charging") if isinstance(data.get("charging"), bool) else None
        self.home = data.get("home") if isinstance(data.get("home"), bool) else None

    def _save_locked(self) -> None:
        if self.path is None:
            return
        self._saved_at = self.clock()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"last_seen": self.last_seen, "battery": self.battery,
                                       "charging": self.charging, "home": self.home}), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("Nepavyko išsaugoti telefono būsenos: %s", exc)
