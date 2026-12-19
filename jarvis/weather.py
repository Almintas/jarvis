"""Orai iš Open-Meteo (nemokama, be API rakto): „koks oras“, „orai rytoj“, „koks oras Kaune“."""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import httpx

from .lt import degrees, locative, nominatives, plural, temp
from .tools.base import Tool, ToolError, tool

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
CACHE_S = 10 * 60
RETRIES = 2  # trumpas tinklo trūkis (pvz. antivirusinė, Wi-Fi) neturi iškart virsti klaida

log = logging.getLogger("jarvis")

# WMO orų kodai -> trumpas aprašymas
WMO = {
    0: "giedra", 1: "daugiausia giedra", 2: "nedidelis debesuotumas", 3: "debesuota",
    45: "rūkas", 48: "rūkas su šerkšnu",
    51: "silpna dulksna", 53: "dulksna", 55: "stipri dulksna", 56: "lijundra", 57: "lijundra",
    61: "silpnas lietus", 63: "lietus", 65: "smarkus lietus", 66: "lijundra", 67: "lijundra",
    71: "silpnas sniegas", 73: "sninga", 75: "smarkus sniegas", 77: "sniego kruopos",
    80: "trumpas lietus", 81: "lietaus prausmai", 82: "smarkūs lietaus prausmai",
    85: "trumpas sniegas", 86: "smarkus sniegas",
    95: "perkūnija", 96: "perkūnija su kruša", 99: "perkūnija su kruša",
}
DAYS = {"now": 0, "today": 0, "tomorrow": 1, "day_after": 2}
DAY_WORDS = {"today": "Šiandien", "tomorrow": "Rytoj", "day_after": "Poryt"}


Fetch = Callable[[str, dict], dict]


def _http_get(url: str, params: dict, retries: int = RETRIES, pause: float = 1.0) -> dict:
    for attempt in range(retries + 1):
        try:
            r = httpx.get(url, params=params, timeout=8)
            r.raise_for_status()
            return r.json()
        except httpx.TransportError:
            if attempt >= retries:
                raise
            time.sleep(pause)
    raise AssertionError("unreachable")


class Weather:
    def __init__(self, default_city: str = "Vilnius", fetch: Fetch | None = None, clock=time.monotonic):
        self.default_city = default_city
        self.fetch = fetch or _http_get
        self.clock = clock
        self._lock = threading.Lock()
        self._places: dict[str, tuple[float, float, str] | None] = {}
        self._cache: dict[tuple[float, float], tuple[float, dict]] = {}

    def _place(self, city: str) -> tuple[float, float, str]:
        key = city.lower()
        if key in self._places and self._places[key]:
            return self._places[key]
        for name in nominatives(city):
            data = self.fetch(GEOCODE_URL, {"name": name, "count": 1, "language": "lt", "format": "json"})
            results = data.get("results") or []
            if results:
                r = results[0]
                found = (float(r["latitude"]), float(r["longitude"]), name if name[0].isupper() else r.get("name", name))
                self._places[key] = found
                return found
        raise ToolError(f"Neradau vietovės „{city}“.")

    def _forecast(self, lat: float, lon: float) -> dict:
        now = self.clock()
        with self._lock:
            hit = self._cache.get((lat, lon))
            if hit and now - hit[0] < CACHE_S:
                return hit[1]
        data = self.fetch(FORECAST_URL, {
            "latitude": lat, "longitude": lon,
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "auto", "forecast_days": 3, "wind_speed_unit": "ms",
        })
        with self._lock:
            self._cache[(lat, lon)] = (now, data)
        return data

    @staticmethod
    def _failed(exc: httpx.HTTPError) -> ToolError:
        # Tikra priežastis į logą, kad būtų matyti, ar tai SSL, DNS, laikas baigėsi ar serverio atsakymas
        log.warning("Orai: nepavyko gauti iš Open-Meteo: %s: %s", type(exc).__name__, exc)
        if isinstance(exc, httpx.HTTPStatusError):
            return ToolError("Orų tarnyba šiuo metu neatsako, pabandysiu vėliau.")
        return ToolError("Nepavyko gauti orų (ar yra internetas?).")

    def report(self, city: str = "", day: str = "now") -> str:
        city = (city or "").strip() or self.default_city
        try:
            lat, lon, name = self._place(city)
            data = self._forecast(lat, lon)
        except httpx.HTTPError as exc:
            raise self._failed(exc) from exc
        where = locative(name) if name == city or city == self.default_city else city
        idx = DAYS.get(day, 0)
        daily = data.get("daily", {})
        try:
            lo = daily["temperature_2m_min"][idx]
            hi = daily["temperature_2m_max"][idx]
            code = daily["weather_code"][idx]
            rain = (daily.get("precipitation_probability_max") or [None] * 3)[idx]
        except (KeyError, IndexError, TypeError) as exc:
            raise ToolError("Orų prognozė nepilna, pabandyk vėliau.") from exc
        rain_part = f", kritulių tikimybė {rain} {plural(rain, 'procentas', 'procentai', 'procentų')}" if rain else ""
        span = f"nuo {temp(lo)} iki {degrees(hi)}" if round(lo) != round(hi) else degrees(hi)
        if day in ("now", "today"):
            cur = data.get("current", {})
            now_part = ""
            if "temperature_2m" in cur:
                desc = WMO.get(cur.get("weather_code"), "")
                feels = cur.get("apparent_temperature")
                feels_part = (f", jaučiasi kaip {temp(feels)}"
                              if feels is not None and abs(round(feels) - round(cur["temperature_2m"])) >= 3 else "")
                now_part = f"{where[0].upper() + where[1:]} dabar {degrees(cur['temperature_2m'])}{feels_part}" \
                           f"{', ' + desc if desc else ''}. "
            return f"{now_part}Šiandien {span}{rain_part}."
        desc = WMO.get(code, "")
        return f"{DAY_WORDS[day]} {where} {span}{', ' + desc if desc else ''}{rain_part}."

    def data(self, city: str = "") -> dict:
        """Orai ekrano skydeliui (HUD): dabar ir trijų dienų prognozė skaičiais."""
        city = (city or "").strip() or self.default_city
        try:
            lat, lon, name = self._place(city)
            data = self._forecast(lat, lon)
        except httpx.HTTPError as exc:
            raise self._failed(exc) from exc
        cur = data.get("current") or {}
        out: dict = {"city": name, "now": None, "days": []}
        if "temperature_2m" in cur:
            code = cur.get("weather_code")
            out["now"] = {"temp": cur.get("temperature_2m"), "feels": cur.get("apparent_temperature"),
                          "wind": cur.get("wind_speed_10m"), "code": code, "desc": WMO.get(code, "")}
        daily = data.get("daily") or {}
        lows, highs = daily.get("temperature_2m_min") or [], daily.get("temperature_2m_max") or []
        codes, rains = daily.get("weather_code") or [], daily.get("precipitation_probability_max") or []
        dates = daily.get("time") or []
        for i in range(min(len(lows), len(highs), 3)):
            code = codes[i] if i < len(codes) else None
            out["days"].append({"date": dates[i] if i < len(dates) else "", "lo": lows[i], "hi": highs[i],
                                "code": code, "desc": WMO.get(code, ""), "rain": rains[i] if i < len(rains) else None})
        return out

    def tool(self) -> Tool:
        return tool(
            "weather",
            "Orų prognozė (Open-Meteo). city – miestas lietuviškai (\"\" – vartotojo miestas), "
            "day – now (dabar ir šiandien), today, tomorrow, day_after. Grąžina trumpą tekstą, kurį gali pasakyti.",
            {"city": {"type": "string"}, "day": {"type": "string", "enum": list(DAYS)}},
            lambda a: self.report(str(a.get("city", "")), str(a.get("day", "now"))),
        )
