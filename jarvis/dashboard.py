"""Duomenys ekrano skydeliui (HUD): orai, kalendorius, priminimai, užrašai, kompiuterio būklė ir įrenginiai.

GET /hud/data grąžina viską vienu JSON. Kiekviena dalis skaičiuojama atskirai ir turi savo galiojimo laiką:
lėtos dalys (siurblys, televizorius, kompiuterio matavimai) atnaujinamos fone, o skydelis iškart gauna
paskutinę žinomą reikšmę. Vienos dalies klaida (pvz. nėra interneto orams) kitų nesugadina.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from typing import Any, Callable

from .tools.base import ToolError

log = logging.getLogger("jarvis")

# Kiek sekundžių dalis laikoma šviežia (0 – skaičiuojama kiekvieną kartą, nes pigu)
TTL = {"weather": 600, "calendar": 300, "reminders": 0, "notes": 0, "pc": 30, "devices": 30, "guard": 0, "phone": 0, "car": 0}
# Nepavykusi dalis bandoma iš naujo greičiau nei po viso TTL (kitaip orų klaida kabotų 10 min.)
ERROR_RETRY_S = 30.0
# Kiek laiko laukti pirmo (dar neturimo) atsakymo, kol grąžinama be jo
FIRST_WAIT_S = 8.0
MAX_EVENTS = 6
MAX_REMINDERS = 6
MAX_NOTES = 4
MAX_LISTS = 3
MAX_ITEMS = 6


def _tv_online(ip: str) -> bool:
    from .tv import _port_open

    return any(_port_open(ip, port, 0.7) for port in (3001, 3000, 8080))


class Dashboard:
    def __init__(self, daily, notes, health, vacuum, tv, guard, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] | None = None, tv_online: Callable[[str], bool] | None = None,
                 phone=None, car=None):
        self.daily = daily
        self.notes = notes
        self.health = health
        self.vacuum = vacuum
        self.tv = tv
        self.guard = guard
        self.phone = phone
        self.car = car
        self.clock = clock
        self.now = now or getattr(daily, "now", None) or (lambda: datetime.now().astimezone())
        self.tv_online = tv_online or _tv_online
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, Any]] = {}
        self._running: dict[str, Any] = {}
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="jarvis-hud")
        self._parts: dict[str, Callable[[], Any]] = {
            "weather": self.weather, "calendar": self.calendar, "reminders": self.reminders,
            "notes": self.notes_part, "pc": self.pc, "devices": self.devices, "guard": self.guard_part,
        }
        if phone is not None:
            self._parts["phone"] = self.phone.status
        if car is not None:
            self._parts["car"] = self.car.status

    # ---- visas skydelis ----
    def snapshot(self, wait_s: float = FIRST_WAIT_S) -> dict:
        now = self.clock()
        first: list = []
        with self._lock:
            for name in self._parts:
                hit = self._cache.get(name)
                if hit is not None and now - hit[0] < TTL[name]:
                    continue
                if TTL[name] == 0:
                    continue  # pigios dalys skaičiuojamos žemiau, šioje gijoje
                fut = self._running.get(name)
                if fut is None:
                    fut = self._pool.submit(self._compute, name)
                    self._running[name] = fut
                if hit is None:
                    first.append(fut)
        if first:
            wait(first, timeout=wait_s)
        out: dict[str, Any] = {"time": self.now().isoformat(timespec="seconds")}
        for name in self._parts:
            if TTL[name] == 0:
                out[name] = self._safe(name)
                continue
            with self._lock:
                hit = self._cache.get(name)
            out[name] = hit[1] if hit is not None else {"loading": True}
        return out

    def _compute(self, name: str) -> None:
        try:
            value = self._safe(name)
            now = self.clock()
            with self._lock:
                if isinstance(value, dict) and "error" in value:
                    # Klaidą bandome vėl po ERROR_RETRY_S; jei turėjome gerą reikšmę, rodome ją toliau
                    prev = self._cache.get(name)
                    if prev is not None and not (isinstance(prev[1], dict) and "error" in prev[1]):
                        value = prev[1]
                    self._cache[name] = (now - TTL[name] + min(ERROR_RETRY_S, TTL[name]), value)
                else:
                    self._cache[name] = (now, value)
        finally:
            with self._lock:
                self._running.pop(name, None)

    def _safe(self, name: str) -> Any:
        try:
            return self._parts[name]()
        except ToolError as exc:
            return {"error": str(exc)}
        except Exception as exc:  # skydelis neturi lūžti dėl vienos dalies
            log.warning("HUD dalis %s: %s", name, exc)
            return {"error": "Nepavyko gauti duomenų."}

    def expire(self, *names: str) -> None:
        """Po komandos (pvz. „įjunk siurblį“) kitas užklausimas atnaujins šias dalis."""
        with self._lock:
            for name in names:
                if name in self._cache:
                    self._cache[name] = (-1e12, self._cache[name][1])

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    # ---- dalys ----
    def weather(self) -> dict:
        return self.daily.weather.data()

    def calendar(self) -> dict:
        google = getattr(self.daily, "google", None)
        cal = getattr(google, "calendar", None)
        if cal is None or not cal.configured:
            return {"configured": False, "events": []}
        now = self.now()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        events = [ev for ev in cal.events(start, start + timedelta(days=3)) if ev.all_day or ev.end > now]
        events.sort(key=lambda ev: (ev.start.date(), not ev.all_day, ev.start))
        return {"configured": True, "events": [
            {"start": ev.start.isoformat(timespec="minutes"), "end": ev.end.isoformat(timespec="minutes"),
             "title": ev.title, "all_day": ev.all_day, "location": ev.location}
            for ev in events[:MAX_EVENTS]]}

    def reminders(self) -> dict:
        items = self.daily.reminders.pending()
        return {"count": len(items), "items": [
            {"id": r.id, "due": r.due, "text": r.message or ("Laikmatis" if r.timer else "Priminimas"), "timer": r.timer}
            for r in items[:MAX_REMINDERS]]}

    def notes_part(self) -> dict:
        state = self.notes.state()
        notes = state.get("notes", [])[-MAX_NOTES:][::-1]
        lists = []
        for lst in state.get("lists", []):
            open_items = [i["text"] for i in lst.get("items", []) if not i.get("done")]
            if open_items:
                lists.append({"name": lst["name"], "items": open_items[:MAX_ITEMS], "more": max(0, len(open_items) - MAX_ITEMS)})
        return {"notes": [{"text": n["text"], "created": n.get("created", "")} for n in notes],
                "lists": lists[:MAX_LISTS]}

    def pc(self) -> dict:
        s = self.health.probe.snapshot()
        disks = [{"drive": d["mount"].rstrip(":\\/") or d["mount"], "free": d["free"], "total": d["total"]}
                 for d in s.disks]
        updates = self.health.cached_updates()
        defender = s.defender or None
        return {
            "cpu": s.cpu_percent, "ram": s.ram_percent, "cpu_temp": s.cpu_temp, "gpu_temp": s.gpu_temp,
            "battery": s.battery, "disks": disks,
            "defender": None if defender is None else bool(defender.get("realtime", True) or defender.get("other")),
            "antivirus": None if defender is None else (
                "Defender" if defender.get("realtime", True) else defender.get("other")),
            "updates": updates.get("count") if isinstance(updates, dict) else None,
            "reboot": s.reboot_pending,
            "limits": {"cpu_temp": self.health.cpu_max, "gpu_temp": self.health.gpu_max,
                       "disk_free_gb": self.health.disk_min_gb},
        }

    def devices(self) -> dict:
        out: dict[str, Any] = {}
        vac = self.vacuum
        if vac.configured:
            try:
                state, battery = vac.state()
                out["vacuum"] = {"name": vac.name, "online": True, "state": state,
                                 "battery": int(battery) if battery is not None else None}
            except Exception as exc:  # išjungtas ar ne Wi-Fi tinkle
                log.info("HUD: siurblys nepasiekiamas: %s", exc)
                out["vacuum"] = {"name": vac.name, "online": False, "state": "nepasiekiamas", "battery": None}
        else:
            out["vacuum"] = {"name": vac.name, "configured": False}
        if self.tv.configured:
            on = self.tv_online(self.tv.ip)
            out["tv"] = {"online": on, "state": "įjungtas" if on else "išjungtas"}
        else:
            out["tv"] = {"configured": False}
        return out

    def guard_part(self) -> dict:
        st = self.guard.status()
        return {"armed": bool(st.get("armed")), "events": len(st.get("events") or [])}
