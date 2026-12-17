"""Išmanieji namai per Home Assistant: šviesos, šildymas, žaliuzės, kištukai, spynos, scenos, kameros ir
durų skambutis.

Jarvis jungiasi prie jūsų Home Assistant serverio jo REST API (namų tinkle, be debesies) su ilgalaikiu
prieigos raktu (Profilis → Saugumas → Ilgalaikiai prieigos raktai). Įrenginiai atpažįstami pagal jų
pavadinimus ir zonas (Area) Home Assistant'e, todėl „įjunk šviesą svetainėje“ įjungia visas svetainės
lempas, net jei jų pavadinimuose žodžio „svetainė“ nėra.

Greitos komandos (be AI): „įjunk šviesą virtuvėje“, „išjunk visas šviesas“, „šviesa svetainėje 40 procentų“,
„pritemdyk šviesą“, „šviesa miegamajame raudona“, „šildymas 21 laipsnis“, „išjunk šildymą“, „atidaryk žaliuzes“,
„užrakink duris“, „kokia temperatūra namuose“, „kokios šviesos įjungtos“, „įjunk kavos aparatą“ (bet koks
įrenginys pagal pavadinimą). Kita (pvz. „kas prie durų?“ – kameros vaizdas) – per Claude, įrankiu
`home_assistant`.

Saugumas: duris atrakinti, garažo vartus ar kiemo vartus atidaryti galima tik aiškiai patvirtinus; greitomis
komandomis to padaryti nepavyks (kad kreivai išgirsta frazė neatrakintų durų).
"""

from __future__ import annotations

import difflib
import io
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import httpx

from .lt import degrees, plain, read_number
from .tools.base import Tool, ToolError, ToolText, tool

log = logging.getLogger("jarvis")

SETUP = ("Home Assistant neprijungtas. Į .env failą įrašykite JARVIS_HA_URL (pvz. http://homeassistant.local:8123) "
         "ir JARVIS_HA_TOKEN (ilgalaikis prieigos raktas iš Home Assistant profilio, žr. README).")
STATES_TTL_S = 15
AREAS_TTL_S = 10 * 60
PHOTO_NAME = re.compile(r"^doorbell-\d{8}-\d{6}\.jpg$")
KEEP_PHOTOS = 50

ACTIONS = ["list", "status", "on", "off", "toggle", "brightness", "color", "temperature", "hvac_mode",
           "open", "close", "lock", "unlock", "camera"]

# Domenai, kuriuos įjungti/išjungti galima „įjunk <pavadinimas>“
SWITCHABLE = ("light", "switch", "fan", "input_boolean", "scene", "script", "media_player", "climate",
              "humidifier", "automation", "cover", "button", "siren", "water_heater")
ON_SERVICE = {"scene": "turn_on", "script": "turn_on", "cover": "open_cover", "button": "press",
              "lock": "lock", "vacuum": "start"}
OFF_SERVICE = {"cover": "close_cover", "lock": "lock", "vacuum": "return_to_base"}
# Ką atidaryti / atrakinti galima tik aiškiai patvirtinus
SENSITIVE_COVERS = {"garage", "gate", "door"}

STATE_LT = {
    "on": "įjungta", "off": "išjungta", "open": "atidaryta", "opening": "atsidaro", "closed": "uždaryta",
    "closing": "užsidaro", "locked": "užrakinta", "unlocked": "atrakinta", "locking": "rakinama",
    "unlocking": "atrakinama", "jammed": "užstrigo", "unavailable": "nepasiekiama", "unknown": "nežinoma",
    "heat": "šildo", "cool": "vėsina", "auto": "automatinis režimas", "heat_cool": "šildo arba vėsina",
    "dry": "sausinimas", "fan_only": "tik ventiliatorius", "playing": "groja", "paused": "pristabdyta",
    "idle": "laukia", "home": "namie", "not_home": "ne namie", "armed_away": "apsauga įjungta",
    "armed_home": "apsauga įjungta (namie)", "disarmed": "apsauga išjungta", "triggered": "SUVEIKĖ",
}
HVAC_LT = {"heat": "šildymas", "cool": "vėsinimas", "auto": "automatinis režimas", "off": "išjungta",
           "heat_cool": "šildymas ir vėsinimas", "dry": "sausinimas", "fan_only": "ventiliatorius"}

# Spalvos lietuviškai -> Home Assistant color_name (CSS spalvos) arba šviesos temperatūra kelvinais
COLORS: tuple[tuple[str, str], ...] = (
    ("raudon", "red"), ("melyn", "blue"), ("zydr", "deepskyblue"), ("zali", "green"), ("zal", "green"),
    ("gelton", "yellow"), ("oranz", "orange"), ("violet", "purple"), ("purpur", "purple"),
    ("rozin", "pink"), ("balt", "white"), ("silt", "warm"), ("salt", "cold"),
)
COLOR_LT = {"red": "raudona", "blue": "mėlyna", "deepskyblue": "žydra", "green": "žalia", "yellow": "geltona",
            "orange": "oranžinė", "purple": "violetinė", "pink": "rožinė", "white": "balta", "warm": "šilta",
            "cold": "šalta"}

# ---------------- Lietuviški žodžiai greitoms komandoms ----------------
FILLER = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a", "tai", "man", "mano",
          "per", "i", "is", "ant", "prie", "su", "ir", "kad", "dabar", "pat", "visai", "kur", "yra"}
ON_VERBS = {"ijunk", "ijungk", "uzdek", "uzdegk", "aktyvuok", "paleisk", "ijungti"}
OFF_VERBS = {"isjunk", "isjungk", "uzgesink", "gesink", "isjungti", "sustabdyk"}
OPEN_VERBS = {"atidaryk", "atitrauk", "pakelk", "atverk"}
CLOSE_VERBS = {"uzdaryk", "uztrauk", "nuleisk", "uzverk"}
LOCK_VERBS = {"uzrakink", "rakink"}
DIM_VERBS = {"pritemdyk", "patamsink", "prigesink", "sumazink"}
BRIGHT_VERBS = {"pasviesink", "padidink"}
SET_VERBS = {"nustatyk", "padaryk", "pakeisk", "nudazyk", "perjunk", "uzdek"}
ALL_WORDS = {"visas", "visa", "visos", "visus", "visur", "visi", "visu", "namuose", "namie", "namu", "viska"}
INSIDE_WORDS = {"viduje", "bute", "namuose", "namie", "kambaryje", "patalpoje"}
QUESTION_WORDS = {"ar", "kokia", "koks", "kokios", "kokie", "kiek", "kas", "kuri", "kurios", "kurie"}
UNIT_WORDS = ("laipsn", "procent", "proc")


def _light_word(w: str) -> bool:
    return ((w.startswith("svies") and not w.startswith(("sviesi", "sviesum", "sviesesn")))
            or w.startswith(("lemp", "apsviet", "sviestuv", "lempute")))


DOMAIN_WORDS: tuple[tuple[Callable[[str], bool], str], ...] = (
    (_light_word, "light"),
    (lambda w: w.startswith(("sildym", "termostat", "radiator", "kaloriferi", "grindu", "kondicionier")), "climate"),
    (lambda w: w.startswith(("zaliuz", "uzuolaid", "rolet", "markiz", "vartai", "vartus", "vartu")), "cover"),
    (lambda w: w.startswith(("kistuk", "rozet", "lizd")), "switch"),
    (lambda w: w.startswith("ventiliator"), "fan"),
    (lambda w: w.startswith(("spyn", "uzrakt")), "lock"),
    (lambda w: w.startswith(("scen", "rezim")), "scene"),
)


def _domain_of(word: str) -> str | None:
    for test, domain in DOMAIN_WORDS:
        if test(word):
            return domain
    return None


def _color_of(word: str) -> str | None:
    for stem, color in COLORS:
        if word.startswith(stem) and len(word) <= len(stem) + 6:
            return color
    return None


def same_word(a: str, b: str) -> bool:
    """Ar tai tas pats žodis kitu linksniu: „svetainėje“ ~ „svetainės“, „miegamajame“ ~ „miegamasis“."""
    if a == b:
        return True
    short = min(len(a), len(b))
    if short < 3:
        return False
    common = 0
    for x, y in zip(a, b):
        if x != y:
            break
        common += 1
    if short <= 5:
        return common >= 3 and common >= short - 2
    return common >= 4 and common >= short - 3


def _words(text: str) -> list[str]:
    return [p for p in (plain(w) for w in re.split(r"[\s_.,;:!?()\-–/]+", text)) if p]


class Entity:
    def __init__(self, raw: dict, area: str = ""):
        self.raw = raw
        self.entity_id: str = raw.get("entity_id", "")
        self.domain = self.entity_id.split(".", 1)[0]
        attrs = raw.get("attributes") or {}
        self.attrs: dict = attrs
        self.name: str = str(attrs.get("friendly_name") or self.entity_id.split(".", 1)[-1].replace("_", " "))
        self.state: str = str(raw.get("state", ""))
        self.area = area
        self.words = set(_words(self.name)) | set(_words(area)) | set(_words(self.entity_id.split(".", 1)[-1]))

    @property
    def device_class(self) -> str:
        return str(self.attrs.get("device_class") or "")

    def mentions(self, word: str) -> bool:
        return any(same_word(word, w) for w in self.words)


class HomeAssistant:
    def __init__(self, url: str = "", token: str = "", data_dir: Path | None = None,
                 transport: httpx.BaseTransport | None = None, clock: Callable[[], float] = time.monotonic,
                 timeout: float = 5.0):
        self.url = url.strip().rstrip("/")
        if self.url and not self.url.startswith(("http://", "https://")):
            self.url = "http://" + self.url
        self.token = token.strip()
        self.photos = Path(data_dir) / "home_photos" if data_dir else None
        self.clock = clock
        self._transport = transport
        self._timeout = timeout
        self._http: httpx.Client | None = None
        self._states: list[dict] = []
        self._states_at = -1e9
        self._areas: dict[str, str] = {}
        self._areas_at = -1e9
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.url and self.token)

    # ---------------- REST API ----------------
    @property
    def http(self) -> httpx.Client:
        if not self.configured:
            raise ToolError(SETUP)
        if self._http is None:
            self._http = httpx.Client(base_url=self.url, timeout=self._timeout, transport=self._transport,
                                      headers={"Authorization": f"Bearer {self.token}"})
        return self._http

    def request(self, method: str, path: str, payload: Any = None) -> httpx.Response:
        try:
            r = self.http.request(method, path, json=payload)
        except httpx.TimeoutException as exc:
            raise ToolError(f"Home Assistant neatsako adresu {self.url}.") from exc
        except httpx.HTTPError as exc:
            raise ToolError(f"Nepavyko prisijungti prie Home Assistant ({self.url}). Ar jis įjungtas?") from exc
        if r.status_code == 401:
            raise ToolError("Home Assistant atmetė prieigos raktą (JARVIS_HA_TOKEN). Sukurkite naują ilgalaikį raktą.")
        if r.status_code == 404:
            raise ToolError("Home Assistant tokio įrenginio ar veiksmo neturi.")
        if r.status_code >= 400:
            detail = r.text.strip()[:200]
            raise ToolError(f"Home Assistant komandos nepriėmė ({r.status_code}{': ' + detail if detail else ''}).")
        return r

    def check(self) -> str:
        """Ar ryšys veikia: „API running.“"""
        return str(self.request("GET", "/api/").json().get("message", ""))

    def states(self, fresh: bool = False) -> list[dict]:
        with self._lock:
            if fresh or self.clock() - self._states_at > STATES_TTL_S:
                data = self.request("GET", "/api/states").json()
                self._states = data if isinstance(data, list) else []
                self._states_at = self.clock()
            return self._states

    def areas(self) -> dict[str, str]:
        """entity_id -> zonos pavadinimas (iš Home Assistant šablono; senesnės versijos – be zonų)."""
        if self.clock() - self._areas_at < AREAS_TTL_S:
            return self._areas
        self._areas_at = self.clock()
        template = ("{% for s in states %}{% set a = area_name(s.entity_id) %}"
                    "{% if a %}{{ s.entity_id }}\t{{ a }}\n{% endif %}{% endfor %}")
        try:
            text = self.request("POST", "/api/template", {"template": template}).text
        except ToolError as exc:
            log.info("Home Assistant zonos nežinomos: %s", exc)
            return self._areas
        areas = {}
        for line in text.splitlines():
            if "\t" in line:
                eid, area = line.split("\t", 1)
                areas[eid.strip()] = area.strip()
        self._areas = areas
        return areas

    def entities(self, domains: tuple[str, ...] | None = None, fresh: bool = False) -> list[Entity]:
        areas = self.areas()
        out = [Entity(s, areas.get(s.get("entity_id", ""), "")) for s in self.states(fresh)]
        return [e for e in out if domains is None or e.domain in domains]

    def call(self, domain: str, service: str, data: dict) -> None:
        self.request("POST", f"/api/services/{domain}/{service}", data)
        self._states_at = -1e9  # būsena pasikeitė

    # ---------------- Įrenginių paieška ----------------
    def find(self, target: str, domains: tuple[str, ...] | None = None) -> list[Entity]:
        """Įrenginiai pagal pavadinimą ar zoną. Visi tikslinio teksto žodžiai turi tikti įrenginiui
        (domeno žodžiai, pvz. „šviesa“, nebūtini). Tuščias tekstas – visi tų domenų įrenginiai."""
        target = target.strip()
        entities = self.entities(domains)
        if not target:
            return [e for e in entities if e.state != "unavailable"] if domains else []
        exact = [e for e in entities if e.entity_id == target]
        if exact:
            return exact
        low = target.lower()
        named = [e for e in entities if e.name.lower() == low]
        if named:
            return named
        words = [w for w in _words(target) if w not in FILLER and w not in ALL_WORDS]
        hint = {d for w in words if (d := _domain_of(w))}
        key = [w for w in words if not _domain_of(w)]
        if key:
            found = [e for e in entities if all(e.mentions(w) for w in key)]
        else:
            found = [e for e in entities if not hint or e.domain in hint]
        if hint and len(found) > 1:
            narrowed = [e for e in found if e.domain in hint]
            found = narrowed or found
        if found:
            return found
        names = {e.name.lower(): e for e in entities}
        close = difflib.get_close_matches(low, list(names), n=1, cutoff=0.75)
        return [names[close[0]]] if close else []

    def _one(self, target: str, domains: tuple[str, ...] | None, what: str = "įrenginio") -> Entity:
        found = self.find(target, domains)
        if not found:
            raise ToolError(f"Home Assistant neradau {what} „{target}“.")
        if len(found) > 1:
            names = ", ".join(e.name for e in found[:6])
            raise ToolError(f"Radau kelis: {names}. Kurį turite omeny?")
        return found[0]

    def _many(self, target: str, domain: str, domains: tuple[str, ...]) -> list[Entity]:
        if domain:
            domains = (domain,)
        found = self.find(target, domains)
        if not found:
            raise ToolError(f"Home Assistant neradau „{target or domain}“." if (target or domain)
                            else "Pasakykite, kurį įrenginį.")
        return found

    # ---------------- Veiksmai ----------------
    def run(self, action: str, target: str = "", domain: str = "", value: str = "", number: float = 0,
            confirmed: bool = False) -> str:
        if not self.configured:
            raise ToolError(SETUP)
        target, domain, value = target.strip(), domain.strip(), value.strip()
        if action == "list":
            return self.list_text(domain or None)
        if action == "status":
            return self.status_text(target, domain)
        if action in ("on", "off", "toggle"):
            return self.switch(action, target, domain, confirmed)
        if action == "brightness":
            return self.brightness(target, number, value)
        if action == "color":
            return self.color(target, value)
        if action == "temperature":
            return self.set_temperature(target, number)
        if action == "hvac_mode":
            return self.hvac_mode(target, value)
        if action in ("open", "close"):
            return self.cover(action, target, confirmed)
        if action in ("lock", "unlock"):
            return self.lock(action, target, confirmed)
        if action == "camera":
            return self.camera(target)
        raise ToolError(f"Nežinomas veiksmas: {action}.")

    def switch(self, action: str, target: str, domain: str, confirmed: bool = False) -> str:
        found = self._many(target, domain, SWITCHABLE)
        if len(found) > 1 and not domain and len({e.domain for e in found}) > 1:
            lights = [e for e in found if e.domain == "light"]
            found = lights or found
        for e in found:
            if e.domain == "cover" and action != "off":
                self._guard_cover(e, confirmed)
        done = []
        for e in found:
            if action == "toggle":
                service = "toggle"
            elif action == "on":
                service = ON_SERVICE.get(e.domain, "turn_on")
            else:
                if e.domain in ("scene", "button"):
                    continue
                service = OFF_SERVICE.get(e.domain, "turn_off")
            self.call(e.domain, service, {"entity_id": e.entity_id})
            done.append(e)
        if not done:
            raise ToolError("To išjungti negalima.")
        names = _names(done)
        if action == "toggle":
            return f"Perjungta: {names}."
        if all(e.domain in ("scene", "script", "button") for e in done):
            return f"Įjungta: {names}."
        return f"{'Įjungta' if action == 'on' else 'Išjungta'}: {names}."

    def brightness(self, target: str, number: float, value: str = "") -> str:
        lights = self._many(target, "light", ("light",))
        step = value in ("up", "down")
        for e in lights:
            if step:
                data = {"entity_id": e.entity_id, "brightness_step_pct": (30 if value == "up" else -30)}
            else:
                pct = max(0, min(100, round(number)))
                if pct == 0:
                    self.call("light", "turn_off", {"entity_id": e.entity_id})
                    continue
                data = {"entity_id": e.entity_id, "brightness_pct": pct}
            self.call("light", "turn_on", data)
        if step:
            return f"{_names(lights)}: {'šviesiau' if value == 'up' else 'pritemdyta'}."
        return f"{_names(lights)}: šviesumas {round(number)} %."

    def color(self, target: str, value: str) -> str:
        lights = self._many(target, "light", ("light",))
        color = value.lower().strip()
        for stem, name in COLORS:  # leidžiama ir lietuviškai
            if plain(color).startswith(stem):
                color = name
                break
        for e in lights:
            data: dict[str, Any] = {"entity_id": e.entity_id}
            if color == "warm":
                data["color_temp_kelvin"] = 2700
            elif color == "cold":
                data["color_temp_kelvin"] = 6000
            elif re.fullmatch(r"#?[0-9a-f]{6}", color):
                h = color.lstrip("#")
                data["rgb_color"] = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
            else:
                data["color_name"] = color
            self.call("light", "turn_on", data)
        return f"{_names(lights)}: {COLOR_LT.get(color, color)} spalva."

    def set_temperature(self, target: str, number: float) -> str:
        if not 5 <= number <= 35:
            raise ToolError("Temperatūra turi būti nuo 5 iki 35 laipsnių.")
        found = self._many(target, "", ("climate", "water_heater"))
        if not target and len(found) > 1:
            names = ", ".join(e.name for e in found[:6])
            raise ToolError(f"Yra keli termostatai: {names}. Kuriame nustatyti?")
        for e in found:
            self.call(e.domain, "set_temperature", {"entity_id": e.entity_id, "temperature": number})
        t = int(number) if float(number).is_integer() else number
        unit = degrees(t) if isinstance(t, int) else f"{str(t).replace('.', ',')} laipsnio"
        return f"{_names(found)}: nustatyta {unit}."

    def hvac_mode(self, target: str, value: str) -> str:
        mode = value.lower() or "heat"
        if mode not in HVAC_LT:
            raise ToolError("Režimas: heat, cool, auto, heat_cool, dry, fan_only arba off.")
        found = self._many(target, "climate", ("climate",))
        for e in found:
            modes = e.attrs.get("hvac_modes") or []
            if modes and mode not in modes:
                raise ToolError(f"{e.name} režimo „{HVAC_LT[mode]}“ nepalaiko.")
            self.call("climate", "set_hvac_mode", {"entity_id": e.entity_id, "hvac_mode": mode})
        return f"{_names(found)}: {HVAC_LT[mode]}."

    def _guard_cover(self, e: Entity, confirmed: bool) -> None:
        if e.device_class in SENSITIVE_COVERS and not confirmed:
            raise ToolError(f"Ar tikrai atidaryti „{e.name}“? Tai saugumo veiksmas: pasakykite „taip, atidaryk“.")

    def cover(self, action: str, target: str, confirmed: bool) -> str:
        found = self._many(target, "cover", ("cover",))
        if action == "open":
            for e in found:
                self._guard_cover(e, confirmed)
        for e in found:
            self.call("cover", "open_cover" if action == "open" else "close_cover", {"entity_id": e.entity_id})
        return f"{'Atidaroma' if action == 'open' else 'Uždaroma'}: {_names(found)}."

    def lock(self, action: str, target: str, confirmed: bool) -> str:
        found = self._many(target, "lock", ("lock",))
        if action == "unlock":
            if len(found) > 1:
                raise ToolError(f"Kurias atrakinti: {', '.join(e.name for e in found[:6])}?")
            if not confirmed:
                return f"Ar tikrai atrakinti „{found[0].name}“? Pasakykite „taip, atrakink“."
        for e in found:
            self.call("lock", action, {"entity_id": e.entity_id})
        return f"{'Užrakinta' if action == 'lock' else 'Atrakinta'}: {_names(found)}."

    def snapshot(self, entity_id: str) -> bytes:
        data = self.request("GET", f"/api/camera_proxy/{entity_id}").content
        if not data:
            raise ToolError("Kamera vaizdo negrąžino.")
        try:  # Claude'ui užtenka 1280 px, siunčiama greičiau
            from PIL import Image

            img = Image.open(io.BytesIO(data))
            if img.width > 1280:
                img = img.convert("RGB")
                img.thumbnail((1280, 1280))
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=85)
                data = buf.getvalue()
        except Exception:  # ne JPEG ar nėra Pillow – siunčiame kaip yra
            pass
        return data

    def camera(self, target: str) -> ToolText:
        cams = self.find(target, ("camera",))
        if not cams:
            raise ToolError("Home Assistant kamerų neradau." if not target else f"Neradau kameros „{target}“.")
        if len(cams) > 1 and target:
            raise ToolError(f"Radau kelias kameras: {', '.join(e.name for e in cams[:6])}. Kurią?")
        cam = cams[0]
        return ToolText(f"Kameros „{cam.name}“ vaizdas dabar.", image=self.snapshot(cam.entity_id))

    # ---------------- Būsena ----------------
    def list_text(self, domain: str | None = None) -> str:
        domains = (domain,) if domain else ("light", "switch", "climate", "cover", "lock", "fan", "scene", "script",
                                             "camera", "media_player", "sensor", "binary_sensor", "event")
        entities = self.entities(domains, fresh=True)
        if not entities:
            return "Home Assistant įrenginių neradau."
        lines = []
        for e in sorted(entities, key=lambda e: (e.domain, e.area, e.name)):
            if e.domain == "sensor" and e.device_class not in ("temperature", "humidity"):
                continue
            where = f" [{e.area}]" if e.area else ""
            lines.append(f"{e.entity_id}: {e.name}{where} – {self._state_lt(e)}")
        return "\n".join(lines[:150])

    def _state_lt(self, e: Entity) -> str:
        if e.domain == "climate":
            cur, want = e.attrs.get("current_temperature"), e.attrs.get("temperature")
            parts = [STATE_LT.get(e.state, e.state)]
            if cur is not None:
                parts.append(f"dabar {_num(cur)} °C")
            if want is not None and e.state != "off":
                parts.append(f"nustatyta {_num(want)} °C")
            return ", ".join(parts)
        if e.domain == "sensor":
            unit = e.attrs.get("unit_of_measurement", "")
            return f"{e.state} {unit}".strip()
        if e.domain == "light" and e.state == "on" and e.attrs.get("brightness") is not None:
            return f"įjungta, {round(int(e.attrs['brightness']) * 100 / 255)} %"
        return STATE_LT.get(e.state, e.state)

    def status_text(self, target: str = "", domain: str = "") -> str:
        if domain == "temperature" or (not target and not domain):
            return self.temperature_text(target)
        if target or domain:
            found = self.find(target, (domain,) if domain else None)
            if not found:
                raise ToolError(f"Home Assistant neradau „{target or domain}“.")
            if not target and domain in ("light", "switch", "fan"):
                on = [e for e in found if e.state == "on"]
                if not on:
                    return "Visos šviesos išjungtos." if domain == "light" else "Viskas išjungta."
                return f"Įjungta: {_names(on)}."
            return " ".join(f"{e.name}: {self._state_lt(e)}." for e in found[:8])
        return ""

    def temperature_text(self, target: str = "") -> str:
        """„Kokia temperatūra namuose?“ – termostatai ir temperatūros jutikliai."""
        entities = self.entities(("climate", "sensor"))
        key = [w for w in _words(target) if w not in FILLER and w not in ALL_WORDS and not w.startswith("temperatur")]
        out = []
        for e in entities:
            if key and not all(e.mentions(w) for w in key):
                continue
            if e.domain == "climate" and e.attrs.get("current_temperature") is not None:
                out.append(f"{e.name}: {_num(e.attrs['current_temperature'])} °C")
            elif e.domain == "sensor" and e.device_class == "temperature" and _is_number(e.state):
                out.append(f"{e.name}: {_num(float(e.state))} °C")
        if not out:
            raise ToolError("Home Assistant temperatūros jutiklių neradau.")
        return ", ".join(out[:6]) + "."

    # ---------------- Claude įrankis ----------------
    def tool(self) -> Tool:
        return tool(
            "home_assistant",
            "Išmanieji namai per Home Assistant: šviesos, šildymas (termostatai), žaliuzės ir vartai, kištukai, "
            "ventiliatoriai, spynos, scenos ir scenarijai, kameros, jutikliai. target – įrenginio pavadinimas, zona "
            "(pvz. „svetainė“) arba entity_id; tuščias kartu su domain – visi to tipo įrenginiai (pvz. visos šviesos). "
            "Veiksmai: list (įrenginių sąrašas su būsenomis; pradėk nuo jo, jei nežinai pavadinimų), status "
            "(domain temperature – temperatūros namuose), on, off, toggle, brightness (number 0–100; value up/down – "
            "šviesiau/tamsiau), color (value – spalva angliškai, pvz. red, arba warm/cold), temperature (number °C), "
            "hvac_mode (value heat/cool/auto/off), open, close (žaliuzės, vartai), lock, unlock, camera (kameros "
            "vaizdas: „kas prie durų?“ – pažiūrėk ir trumpai pasakyk, ką matai). unlock ir garažo ar kiemo vartų "
            "open kviesk su confirmed=false: Jarvis pats paklaus. confirmed=true – TIK jei vartotojas aiškiai "
            "patvirtino („taip, atrakink“).",
            {"action": {"type": "string", "enum": ACTIONS},
             "target": {"type": "string", "description": "Pavadinimas, zona arba entity_id; kitaip tuščia"},
             "domain": {"type": "string", "description": "light, switch, climate, cover, lock, fan, scene, script, "
                                                          "camera, temperature arba tuščia"},
             "value": {"type": "string", "description": "Spalva, režimas arba up/down; kitaip tuščia"},
             "number": {"type": "number", "description": "Šviesumas % arba temperatūra °C; kitaip 0"},
             "confirmed": {"type": "boolean"}},
            lambda a: self.run(str(a.get("action", "list")), str(a.get("target", "") or ""),
                               str(a.get("domain", "") or ""), str(a.get("value", "") or ""),
                               float(a.get("number", 0) or 0), bool(a.get("confirmed", False))),
        )

    # ---------------- Greitos komandos (be AI) ----------------
    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        if not self.configured:
            return None
        raw = [w for w in re.split(r"\s+", text.replace(",", ".").strip()) if w]
        words: list[str] = []
        numbers: list[float] = []
        for w in raw:
            m = re.fullmatch(r"(\d+(?:\.\d+)?)(%|°c?)?[.!?]?", w.lower())
            if m:
                numbers.append(float(m.group(1)))
                words.append("#")
                if m.group(2):
                    words.append("procentu" if m.group(2) == "%" else "laipsniu")
                continue
            p = plain(w)
            if p and p not in FILLER:
                words.append(p)
        if not words or len(words) > 9 or any(w.startswith(("kompiuter", "ekran", "monitori", "televiz")) for w in words):
            return None
        # skaičiai žodžiais tik prieš „laipsnių“ / „procentų“: „dvidešimt vienas laipsnis“
        i = 0
        while i < len(words):
            got = read_number(words, i) if words[i] != "#" else None
            if got and i + got[1] < len(words) and words[i + got[1]].startswith(UNIT_WORDS):
                numbers.append(float(got[0]))
                words[i:i + got[1]] = ["#"]
            i += 1
        domains = {d for w in words if (d := _domain_of(w))}
        colors = [c for w in words if (c := _color_of(w))]
        unit_deg = any(w.startswith("laipsn") for w in words)
        unit_pct = any(w.startswith(("procent", "proc")) for w in words)
        temp_word = any(w.startswith("temperatur") for w in words)
        first = words[0]
        verbs = ON_VERBS | OFF_VERBS | OPEN_VERBS | CLOSE_VERBS | LOCK_VERBS | DIM_VERBS | BRIGHT_VERBS | SET_VERBS
        everything = any(w in ALL_WORDS for w in words)
        rest = [w for w in words if w not in verbs and w not in ALL_WORDS and w not in QUESTION_WORDS and w != "#"
                and not _domain_of(w) and not _color_of(w) and not w.startswith(UNIT_WORDS + ("temperatur", "ijungt",
                                                                                               "isjungt", "dabar"))]
        target = " ".join(rest)

        def act(action: str, domain: str = "", value: str = "", number: float = 0, tgt: str | None = None):
            return "home_assistant", {"action": action, "target": target if tgt is None else tgt, "domain": domain,
                                      "value": value, "number": number, "confirmed": False}

        try:
            # Klausimai: „kokia temperatūra namuose“, „kokios šviesos įjungtos“, „ar įjungta šviesa virtuvėje“
            if first in QUESTION_WORDS:
                if temp_word or unit_deg:
                    inside = [w for w in rest if w in INSIDE_WORDS]
                    tgt = " ".join(w for w in rest if w not in INSIDE_WORDS)
                    if not inside and not tgt and not any(w in INSIDE_WORDS for w in words):
                        return None  # „kokia temperatūra?“ – tai orai, ne namai
                    try:
                        self.temperature_text(tgt)
                    except ToolError:
                        return None
                    return act("status", "temperature", tgt=tgt)
                if "light" in domains and self.find(target, ("light",)):
                    return act("status", "light")
                return None
            # Temperatūra: „šildymas 21 laipsnis“, „nustatyk 22 laipsnius“
            if numbers and ("climate" in domains or (unit_deg and (first in SET_VERBS or temp_word))):
                if not self.find(target, ("climate", "water_heater")):
                    return None
                return act("temperature", number=numbers[0])
            if "climate" in domains and first in ON_VERBS | OFF_VERBS:
                if not self.find(target, ("climate",)):
                    return None
                return act("hvac_mode", value="off" if first in OFF_VERBS else "heat")
            if "light" in domains:
                lights = self.find(target, ("light",))
                if not lights or (not target and not everything and len(lights) > 1 and not numbers and not colors):
                    return None  # neaišku, kurią šviesą – tegul paklausia Claude
                if numbers and (unit_pct or not unit_deg):
                    return act("brightness", "light", number=numbers[0])
                if colors:
                    return act("color", "light", value=colors[0])
                if first in DIM_VERBS:
                    return act("brightness", "light", value="down")
                if first in BRIGHT_VERBS:
                    return act("brightness", "light", value="up")
                if first in ON_VERBS:
                    return act("on", "light")
                if first in OFF_VERBS:
                    return act("off", "light")
                return None
            if "cover" in domains and first in OPEN_VERBS | CLOSE_VERBS:
                covers = self.find(target, ("cover",))
                if not covers or any(e.device_class in SENSITIVE_COVERS for e in covers) and first in OPEN_VERBS:
                    return None  # vartus atidaryti – tik per Claude su patvirtinimu
                return act("open" if first in OPEN_VERBS else "close", "cover")
            if first in LOCK_VERBS:
                tgt = "" if all(w.startswith(("dur", "spyn")) for w in rest) else target
                return act("lock", "lock", tgt=tgt) if self.find(tgt, ("lock",)) else None
            # „įjunk kavos aparatą“, „išjunk ventiliatorių“, „įjunk filmų sceną“
            if first in ON_VERBS | OFF_VERBS and (rest or domains):
                domain = next(iter(domains)) if len(domains) == 1 else ""
                if domain == "lock":
                    return None
                pool = (domain,) if domain else tuple(d for d in SWITCHABLE if d not in ("cover", "climate"))
                found = self.find(target, pool) if rest or domain else []
                if not found or (len(found) > 1 and not everything and not domain):
                    return None
                if not rest and not everything and len(found) > 1:
                    return None
                return act("on" if first in ON_VERBS else "off", domain)
        except ToolError as exc:  # Home Assistant nepasiekiamas – tegul sprendžia Claude ar kitos komandos
            log.info("Home Assistant greita komanda: %s", exc)
            return None
        return None

    # ---------------- Durų skambučio nuotraukos ----------------
    def save_photo(self, jpeg: bytes) -> str | None:
        if self.photos is None:
            return None
        try:
            self.photos.mkdir(parents=True, exist_ok=True)
            name = f"doorbell-{datetime.now().strftime('%Y%m%d-%H%M%S')}.jpg"
            (self.photos / name).write_bytes(jpeg)
            old = sorted(self.photos.glob("doorbell-*.jpg"))[:-KEEP_PHOTOS]
            for p in old:
                p.unlink(missing_ok=True)
            return name
        except OSError as exc:
            log.warning("Nepavyko išsaugoti durų kameros nuotraukos: %s", exc)
            return None

    def photo_path(self, name: str) -> Path | None:
        if self.photos is None or not PHOTO_NAME.match(name):
            return None
        path = self.photos / name
        return path if path.is_file() else None


def _names(entities: list[Entity]) -> str:
    names = [e.name for e in entities]
    if len(names) > 5:
        return ", ".join(names[:5]) + f" ir dar {len(names) - 5}"
    return ", ".join(names)


def _num(v: Any) -> str:
    try:
        f = round(float(v), 1)
    except (TypeError, ValueError):
        return str(v)
    return str(int(f)) if f.is_integer() else str(f).replace(".", ",")


def _is_number(v: str) -> bool:
    try:
        float(v)
        return True
    except ValueError:
        return False


class DoorbellWatcher:
    """Fone stebi durų skambutį Home Assistant'e. Paskambinus – „Kažkas skambina į duris.“ balsu ir į telefoną,
    su durų kameros nuotrauka, jei kamera yra.

    Skambutis randamas pats: `event` įrenginys su device_class doorbell arba jutiklis, kurio pavadinime yra
    „doorbell“, „skambut“, „ding“. Galima nurodyti ir tiksliai: JARVIS_HA_DOORBELL, JARVIS_HA_DOOR_CAMERA."""

    def __init__(self, ha: HomeAssistant, announcer, doorbells: str = "", camera: str = "",
                 clock: Callable[[], float] = time.monotonic, debounce_s: float = 20):
        self.ha = ha
        self.announcer = announcer
        self.fixed = [d.strip() for d in doorbells.split(",") if d.strip()]
        self.camera_id = camera.strip()
        self.clock = clock
        self.debounce_s = debounce_s
        self.ids: list[str] = []
        self._detected_at = -1e9
        self._last: dict[str, str] = {}
        self._rang_at = -1e9
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def detect(self) -> list[str]:
        if self.fixed:
            return self.fixed
        out = []
        for e in self.ha.entities(("event", "binary_sensor")):
            text = f"{e.entity_id} {plain(e.name)}".lower()
            if e.device_class == "doorbell" or any(k in text for k in ("doorbell", "skambut", "ding", "door_bell")):
                out.append(e.entity_id)
        return out

    def door_camera(self) -> str | None:
        if self.camera_id:
            return self.camera_id
        cams = self.ha.entities(("camera",))
        for e in cams:
            text = f"{e.entity_id} {plain(e.name)}".lower()
            if any(k in text for k in ("door", "dur", "skambut", "doorbell", "laipt", "ieiga", "kiem")):
                return e.entity_id
        return cams[0].entity_id if len(cams) == 1 else None

    def tick(self) -> None:
        if not self.ha.configured:
            return
        if self.clock() - self._detected_at > 10 * 60:
            self._detected_at = self.clock()
            try:
                self.ids = self.detect()
            except ToolError as exc:
                log.debug("Home Assistant nepasiekiamas: %s", exc)
                return
        for eid in self.ids:
            try:
                st = self.ha.request("GET", f"/api/states/{eid}").json()
            except (ToolError, ValueError) as exc:
                log.debug("Durų skambutis %s: %s", eid, exc)
                continue
            state = str(st.get("state", ""))
            prev = self._last.get(eid)
            self._last[eid] = state
            if prev is None or state == prev or state in ("unavailable", "unknown", ""):
                continue
            if eid.startswith("binary_sensor.") and state != "on":
                continue
            self.ring()

    def ring(self) -> None:
        if self.clock() - self._rang_at < self.debounce_s:
            return
        self._rang_at = self.clock()
        image = None
        cam = None
        try:
            cam = self.door_camera()
        except ToolError:
            pass
        if cam:
            try:
                name = self.ha.save_photo(self.ha.snapshot(cam))
                image = f"/home/photos/{name}" if name else None
            except ToolError as exc:
                log.info("Durų kameros nuotraukos gauti nepavyko: %s", exc)
        self.announcer.add("Kažkas skambina į duris.", kind="doorbell", image=image)

    def start(self, interval: float = 2.0) -> None:
        if self._thread is not None or not self.ha.configured:
            return

        def run() -> None:
            while not self._stop.wait(interval):
                try:
                    self.tick()
                except Exception:
                    log.exception("Durų skambučio stebėjimo klaida")

        self._thread = threading.Thread(target=run, name="jarvis-doorbell", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
