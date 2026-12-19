"""Mašina (pvz. Audi A6 su Android Auto): ką apie ją žino kompiuterio Jarvis.

Telefono programėlė mato, kada telefonas prijungiamas prie mašinos per Android Auto, ir siunčia
POST /car/status: ar prijungta, mašinos markė, modelis ir metai (kuriuos praneša pati mašina), o jei mašina
juos teikia – kuro lygį, likusį atstumą ir ridą. Atsijungus nuo mašinos telefonas atsiunčia, kur ji liko
(telefono GPS), todėl kompiuteris gali atsakyti „kur pastačiau mašiną?“.

Ne visos mašinos per Android Auto teikia kurą ir ridą (senesnės dažniausiai ne). Tada žinoma tik tai, ar
važiuojama, kiek laiko ir kur mašina pastatyta.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .tools.base import Tool, tool

log = logging.getLogger("jarvis")

# Važiuojant telefonas praneša kas minutę; po tiek sekundžių tylos nebežinome, ar dar važiuojama
ONLINE_S = 5 * 60.0
FIELDS = ("make", "model", "year", "fuel_pct", "range_km", "odometer_km",
          "coolant_c", "rpm", "speed_kmh", "voltage", "ambient_c", "dtc_count")
# OBDeleven duomenys (variklio temperatūra, įtampa…) laikomi šviežiais tiek laiko
OBD_FRESH_S = 15 * 60.0
OBD_FIELDS = ("coolant_c", "rpm", "speed_kmh", "voltage", "ambient_c", "dtc_count")


def _ago(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 1:
        return "ką tik"
    if m < 60:
        return f"prieš {m} min."
    h, m = divmod(m, 60)
    if h < 24:
        return f"prieš {h} val." if m < 5 else f"prieš {h} val. {m} min."
    return f"prieš {h // 24} d."


def _duration(seconds: float) -> str:
    m = max(1, int(seconds // 60))
    if m < 60:
        return f"{m} min."
    h, m = divmod(m, 60)
    return f"{h} val." if not m else f"{h} val. {m} min."


def _km(value: float) -> str:
    return f"{int(round(value)):,}".replace(",", " ") + " km"


class Car:
    def __init__(self, path: Path | None, name: str = "", clock: Callable[[], float] = time.time):
        self.path = path
        self.name_setting = name.strip()
        self.clock = clock
        self._lock = threading.Lock()
        self.state: dict[str, Any] = {}
        self._load()

    # ---- telefono pranešimai ----
    def report(self, connected: bool, info: dict[str, Any] | None = None,
               location: dict[str, Any] | None = None) -> dict:
        info = info or {}
        with self._lock:
            now = self.clock()
            s = self.state
            was = bool(s.get("connected"))
            s["last_seen"] = now
            s["connected"] = bool(connected)
            if connected and not was:
                s["drive_started"] = now
                s.pop("parked", None)
            if not connected and was:
                started = s.get("drive_started")
                if isinstance(started, (int, float)):
                    s["last_drive_s"] = round(now - started)
                s["parked_at"] = now
            for key in FIELDS:
                value = info.get(key)
                if value not in (None, ""):
                    s[key] = value
            if any(info.get(k) is not None for k in OBD_FIELDS):
                s["obd_at"] = now
            if location and isinstance(location.get("lat"), (int, float)) and isinstance(location.get("lon"), (int, float)):
                spot = {"lat": round(float(location["lat"]), 6), "lon": round(float(location["lon"]), 6), "at": now}
                if isinstance(location.get("accuracy_m"), (int, float)):
                    spot["accuracy_m"] = round(float(location["accuracy_m"]))
                if connected:
                    s["last_location"] = spot
                else:
                    s["parked"] = spot
            elif was and not connected and s.get("last_location"):
                # Telefonas negavo vietos atsijungdamas: imame paskutinę važiuojant
                s["parked"] = dict(s["last_location"])
            if connected != was:
                log.info("Mašina %s", "prijungta" if connected else "atjungta")
            self._save_locked()
        return self.status()

    # ---- skydeliui ir Claude ----
    @property
    def name(self) -> str:
        if self.name_setting:
            return self.name_setting
        make = str(self.state.get("make") or "").strip()
        model = str(self.state.get("model") or "").strip()
        if model.lower().startswith(make.lower()):
            make = ""
        return " ".join(p for p in (make, model) if p) or "Mašina"

    def status(self) -> dict:
        with self._lock:
            s = dict(self.state)
        if not s.get("last_seen"):
            return {"seen": False, "name": self.name}
        now = self.clock()
        fresh = now - s["last_seen"] <= ONLINE_S
        out: dict[str, Any] = {"seen": True, "name": self.name, "driving": bool(s.get("connected")) and fresh,
                               "ago_s": max(0, round(now - s["last_seen"]))}
        for key in ("year", "fuel_pct", "range_km", "odometer_km", "dtc_count"):
            if s.get(key) is not None:
                out[key] = s[key]
        obd_at = s.get("obd_at")
        if isinstance(obd_at, (int, float)):
            out["obd_ago_s"] = max(0, round(now - obd_at))
            fresh_obd = now - obd_at <= OBD_FRESH_S
            for key in ("coolant_c", "voltage", "ambient_c") + (("rpm", "speed_kmh") if fresh_obd and out["driving"] else ()):
                if s.get(key) is not None:
                    out[key] = s[key]
        if out["driving"] and isinstance(s.get("drive_started"), (int, float)):
            out["drive_s"] = max(0, round(now - s["drive_started"]))
        if s.get("connected") and not fresh:
            out["stale"] = True  # telefonas nutilo važiuojant (išsikrovė, be ryšio)
        spot = s.get("parked") if not out["driving"] else None
        if spot:
            out["parked"] = {**spot, "ago_s": max(0, round(now - spot["at"])),
                             "map": f"https://maps.google.com/?q={spot['lat']},{spot['lon']}"}
        elif not out["driving"] and isinstance(s.get("parked_at"), (int, float)):
            out["parked_ago_s"] = max(0, round(now - s["parked_at"]))
        if s.get("last_drive_s"):
            out["last_drive_s"] = s["last_drive_s"]
        return out

    def describe(self) -> str:
        st = self.status()
        name = st["name"]
        if st.get("year"):
            name = f"{name} ({st['year']} m.)"
        if not st["seen"]:
            return ("Apie mašiną dar nieko nežinau. Prijunkite telefoną prie mašinos per Android Auto, kai "
                    "Jarvis programėlė įjungta, ir aš pamatysiu, kada važiuojate ir kur mašina pastatyta.")
        parts: list[str] = []
        if st["driving"]:
            parts.append(f"{name}: dabar važiuojate, jau {_duration(st.get('drive_s', 0))}")
        elif st.get("stale"):
            parts.append(f"{name}: paskutinį kartą telefonas buvo mašinoje {_ago(st['ago_s'])}")
        else:
            p = st.get("parked")
            if p:
                acc = f", tikslumas ~{p['accuracy_m']} m" if p.get("accuracy_m") else ""
                parts.append(f"{name} pastatyta {_ago(p['ago_s'])}. Vieta žemėlapyje: {p['map']}{acc}")
            else:
                ago = st.get("parked_ago_s")
                parts.append(f"{name} pastatyta{' ' + _ago(ago) if ago is not None else ''}, bet vietos nežinau "
                             "(telefonui neleista matyti vietos)")
            if st.get("last_drive_s"):
                parts.append(f"Paskutinė kelionė truko {_duration(st['last_drive_s'])}")
        if st.get("fuel_pct") is not None:
            fuel = f"Kuro {int(round(st['fuel_pct']))} %"
            if st.get("range_km") is not None:
                fuel += f", liks maždaug {_km(st['range_km'])}"
            parts.append(fuel)
        elif st.get("range_km") is not None:
            parts.append(f"Kuro liks maždaug {_km(st['range_km'])}")
        if st.get("odometer_km") is not None:
            parts.append(f"Rida {_km(st['odometer_km'])}")
        if st.get("obd_ago_s") is not None:
            obd = []
            if st.get("coolant_c") is not None:
                obd.append(f"variklio temperatūra {int(round(st['coolant_c']))} °C")
            if st.get("voltage") is not None:
                obd.append(f"akumuliatorius {st['voltage']:.1f} V".replace(".", ","))
            if st.get("ambient_c") is not None:
                obd.append(f"lauke {int(round(st['ambient_c']))} °C")
            if obd:
                parts.append(f"OBDeleven ({_ago(st['obd_ago_s'])}): " + ", ".join(obd))
            dtc = st.get("dtc_count")
            if dtc is not None:
                parts.append("Variklio klaidų nėra" if not dtc else f"Variklio blokas turi klaidų: {int(dtc)}")
        if st.get("fuel_pct") is None and st.get("range_km") is None and st.get("odometer_km") is None:
            parts.append("Kuro ir ridos ši mašina per Android Auto nepraneša (galima prijungti OBDeleven)")
        return ". ".join(parts) + "."

    def tool(self) -> Tool:
        return tool(
            "car_status",
            "Vartotojo mašina (Android Auto per telefoną): ar dabar važiuoja ir kiek laiko, kur mašina pastatyta "
            "(nuoroda į žemėlapį), markė ir modelis, o jei mašina ar OBDeleven adapteris praneša – kuras, likęs atstumas, "
            "rida, variklio temperatūra, akumuliatoriaus įtampa ir variklio klaidų skaičius. Naudok, kai klausia „kur mano "
            "mašina“, „kur pastačiau mašiną“, „kiek kuro“, „kokia mano mašina“, „ar važiuoju“, „ar yra klaidų mašinoje“, "
            "„kokia akumuliatoriaus įtampa“.",
            {},
            lambda _args: self.describe(),
        )

    # ---- diskas ----
    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            self.state = data

    def _save_locked(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("Nepavyko išsaugoti mašinos būsenos: %s", exc)
