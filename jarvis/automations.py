"""Automatizacijos: Jarvis pats atlieka veiksmus, kai kas nors įvyksta.

Pavyzdžiai (balsu arba config/automations.json):
  „kai išeinu iš namų, įjunk siurblį“             -> išėjus (telefonas paliko namų Wi-Fi) paleidžia siurblį
  „kai grįžtu namo, įjunk televizorių“             -> grįžus
  „kasdien 22:00 pasiūlyk nakties režimą“          -> 22:00 paklausia „Gal įjungti nakties režimą?“, po „taip“ įjungia
  „darbo dienomis 7:30 pasakyk labas rytas“         -> pasako tekstą

Kada žmogus namie, praneša Jarvis telefono programėlė (POST /presence): ji tikrina, ar telefonas prisijungęs
prie namų Wi-Fi ir ar tame tinkle atsiliepia siurblys ar televizorius. Išėjimas skaičiuojamas tik tada, kai
telefonas ne namie bent kelias minutes (LEAVE_DELAY_S), kad trumpas Wi-Fi dingimas nepaleistų siurblio.

Veiksmai vykdomi tomis pačiomis komandomis kaip balsu („įjunk siurblį“, „nakties režimas“), todėl galioja tie
patys saugikliai. Rezultatas pasakomas ir parodomas telefone (pranešimų rūšis „automation“).
Balsu sukurtos taisyklės saugomos data/automations.json; failo config/automations.json taisyklės – tik skaitomos
(balsu jas galima išjungti ir vėl įjungti).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .lt import clock, plain, tokens
from .reminders import Announcer, _time_of_day
from .tools.base import Tool, ToolError, tool

log = logging.getLogger("jarvis")

EVENTS = ("leave_home", "arrive_home")
# Kuo prasideda pranešimas apie įvykdytą komandą (pvz. telefone: „Išėjai iš namų. Siurbikas pradeda valyti.“)
EVENT_PREFIX = {"leave_home": "Išėjai iš namų.", "arrive_home": "Su grįžimu."}
# Išėjimas užskaitomas, kai telefonas ne namie tiek laiko (trumpas Wi-Fi dingimas – ne išėjimas)
LEAVE_DELAY_S = 5 * 60
# Pasiūlymui („Gal įjungti nakties režimą?“) atsakyti „taip“ galima tiek laiko
OFFER_WINDOW_S = 15 * 60
# Laiko taisyklė dar įvykdoma, jei serveris buvo išjungtas ir paleistas per tiek laiko po nustatyto laiko
TIME_GRACE_S = 30 * 60

WEEKDAY_STEMS = ("pirmad", "antrad", "treciad", "ketvirtad", "penktad", "sestad", "sekmad")
WEEKDAY_ACC = ("pirmadienį", "antradienį", "trečiadienį", "ketvirtadienį", "penktadienį", "šeštadienį", "sekmadienį")
ALL_DAYS = tuple(range(7))

LEAD = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a", "tai", "nuo", "siol"}
WHEN_WORDS = {"kai", "kada", "kaskart", "kiekviena", "kiekvienakart", "jei", "jeigu", "kada", "vos", "tik", "karta",
              "kart"}
LEAVE_VERBS = {"iseinu", "iseisiu", "iseiname", "iseinam", "isvaziuoju", "isvaziuosiu", "isvaziuojam", "isvykstu",
               "isvyksiu", "palieku", "paliksiu", "isejau", "isvaziavau", "iseisim", "iseini", "isvaziuoji"}
ARRIVE_VERBS = {"griztu", "grisiu", "griztam", "grisim", "pareinu", "pareisiu", "parvaziuoju", "parvaziuosiu",
                "pareiname", "atvaziuoju", "atvaziuosiu", "grizau", "parejau", "grizti", "grizi", "pareini",
                "parvaziuoji", "ateinu", "ateisiu"}
HOME_WORDS = {"is", "namu", "namus", "namo", "i", "namie", "namuose", "buto", "buta", "nuo"}
THEN_WORDS = {"tada", "tai", "tuomet", "prasau", "jarvis", "jarvi"}
PART_WORDS = {"diena", "vakara", "ryta", "naktis", "nakti", "dienos"}
ASK_VERBS = {"pasiulyk", "pasiulyti", "siulyk", "paklausk", "paklausti", "pasiulytum"}
SAY_VERBS = {"pasakyk", "sakyk", "primink", "pranesk", "pasakyti", "priminti"}
# Bendratis -> liepiamoji nuosaka ir atvirkščiai: „pasiūlyk įjungti nakties režimą“
VERB_FORMS = {"ijungti": "įjunk", "paleisti": "paleisk", "isjungti": "išjunk", "atidaryti": "atidaryk",
              "uzdaryti": "uždaryk", "pradeti": "pradėk", "sustabdyti": "sustabdyk", "nutildyti": "nutildyk"}
IMPERATIVE_TO_INF = {"ijunk": "įjungti", "paleisk": "paleisti", "isjunk": "išjungti", "atidaryk": "atidaryti",
                     "uzdaryk": "uždaryti", "pradek": "pradėti", "sustabdyk": "sustabdyti", "nutildyk": "nutildyti"}
YES = {"taip", "jo", "aha", "gerai", "ijunk", "pirmyn", "zinoma", "galima", "darom", "darykim", "yes", "ok", "okei",
       "taip ijunk", "taip prasau", "zinoma kad taip", "zinoma ijunk", "gerai ijunk", "taip galima", "taip darom"}
NO = {"ne", "nereikia", "ne aciu", "nenoriu", "atsauk", "ne dabar", "veliau", "nebereikia", "ne nereikia", "no"}
AUTOMATION_WORDS = ("automatizacij", "automacij", "taisykl", "automatik")
DELETE_VERBS = {"istrink", "panaikink", "pasalink", "ismesk", "istrinti"}
DISABLE_VERBS = {"isjunk", "sustabdyk", "isjungti", "atjunk", "pristabdyk"}
ENABLE_VERBS = {"ijunk", "ijungti", "aktyvuok", "vel"}
LIST_PHRASES = {"kokios automatizacijos", "kokias turi automatizacijas", "mano automatizacijos", "automatizacijos",
                "kokios mano automatizacijos", "kokios taisykles", "kokias turiu automatizacijas",
                "parodyk automatizacijas", "kokios yra automatizacijos", "isvardink automatizacijas"}
PRESENCE_PHRASES = {"ar as namie", "ar esu namie", "ar mane matai namie", "kur as", "ar zinai kad as namie"}


@dataclass
class Rule:
    rule_id: str
    name: str
    trigger: dict[str, Any]  # {"event": "leave_home"} arba {"time": "22:00", "days": [0..6]}
    actions: list[dict[str, Any]]  # {"command": ...} | {"ask": ..., "command": ...} | {"say": ...}
    enabled: bool = True
    between: tuple[str, str] | None = None  # įvykiams: tik šiuo paros metu
    once_a_day: bool = False
    source: str = "config"  # config | voice

    def to_json(self) -> dict:
        out: dict[str, Any] = {"id": self.rule_id, "name": self.name, "enabled": self.enabled,
                               "when": dict(self.trigger), "do": [dict(a) for a in self.actions]}
        only: dict[str, Any] = {}
        if self.between:
            only["between"] = list(self.between)
        if self.once_a_day:
            only["once_a_day"] = True
        if only:
            out["only"] = only
        if "days" in out["when"]:
            out["when"]["days"] = [WEEKDAY_STEMS[d] + "ienis" for d in out["when"]["days"]] \
                if len(out["when"]["days"]) < 7 else "kasdien"
        return out


def _hhmm(value: Any, where: str) -> str:
    m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", str(value).strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError(f"{where}: laikas turi būti HH:MM, o ne {value!r}.")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def parse_days(value: Any) -> list[int]:
    """„kasdien“, „darbo dienomis“, „savaitgaliais“, ["pirmadienis", "penktadienis"] arba [0, 4] -> [0..6]."""
    if value in (None, "", "kasdien", "everyday", "all"):
        return list(ALL_DAYS)
    if isinstance(value, str):
        p = plain(value.replace(" ", ""))
        if p.startswith("darbo") or p == "weekdays":
            return [0, 1, 2, 3, 4]
        if p.startswith("savaitgal") or p == "weekend":
            return [5, 6]
        value = re.split(r"[,\s]+", value)
    days: set[int] = set()
    for item in value:
        if isinstance(item, int) and 0 <= item <= 6:
            days.add(item)
            continue
        p = plain(str(item))
        idx = next((i for i, s in enumerate(WEEKDAY_STEMS) if p.startswith(s[:4])), None)
        if idx is None:
            raise ValueError(f"Nežinoma savaitės diena: {item!r}.")
        days.add(idx)
    return sorted(days) or list(ALL_DAYS)


def rule_from_json(raw: dict, source: str) -> Rule:
    rid = str(raw.get("id") or "").strip()
    if not rid:
        raise ValueError("Automatizacijai trūksta 'id'.")
    when = raw.get("when") or {}
    if "event" in when:
        if when["event"] not in EVENTS:
            raise ValueError(f"Automatizacija '{rid}': įvykis turi būti {' arba '.join(EVENTS)}.")
        trigger: dict[str, Any] = {"event": when["event"]}
    elif "time" in when:
        trigger = {"time": _hhmm(when["time"], f"Automatizacija '{rid}'"), "days": parse_days(when.get("days"))}
    else:
        raise ValueError(f"Automatizacija '{rid}': 'when' turi būti {{\"event\": ...}} arba {{\"time\": \"HH:MM\"}}.")
    actions = list(raw.get("do") or [])
    if not actions:
        raise ValueError(f"Automatizacija '{rid}': nėra veiksmų ('do').")
    for a in actions:
        if not isinstance(a, dict) or not (a.get("command") or a.get("say")):
            raise ValueError(f"Automatizacija '{rid}': veiksmas {a!r} turi turėti 'command' (ir nebūtiną 'ask') arba 'say'.")
    only = raw.get("only") or {}
    between = None
    if only.get("between"):
        b = only["between"]
        between = (_hhmm(b[0], f"Automatizacija '{rid}'"), _hhmm(b[1], f"Automatizacija '{rid}'"))
    return Rule(rid, str(raw.get("name") or rid), trigger, actions, bool(raw.get("enabled", True)), between,
                bool(only.get("once_a_day", False)), source)


def load_rules(path: Path | None) -> list[Rule]:
    if path is None or not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    rules = [rule_from_json(r, "config") for r in data.get("automations") or []]
    ids = [r.rule_id for r in rules]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise ValueError(f"Automatizacijų ID kartojasi: {', '.join(sorted(dup))}.")
    return rules


# ---------- kalba ----------

def _days_phrase(days: list[int]) -> str:
    if len(days) == 7:
        return "kasdien"
    if days == [0, 1, 2, 3, 4]:
        return "darbo dienomis"
    if days == [5, 6]:
        return "savaitgaliais"
    return "kiekvieną " + ", ".join(WEEKDAY_ACC[d] for d in days)


def describe_trigger(rule: Rule) -> str:
    t = rule.trigger
    if t.get("event") == "leave_home":
        return "kai išeisi iš namų"
    if t.get("event") == "arrive_home":
        return "kai grįši namo"
    h, m = t["time"].split(":")
    return f"{_days_phrase(t['days'])} {int(h)}:{m}"


def describe_actions(rule: Rule) -> str:
    parts = []
    for a in rule.actions:
        if a.get("ask"):
            parts.append(f"paklausiu „{a['ask']}“")
        elif a.get("command"):
            parts.append(f"įvykdysiu „{a['command']}“")
        elif a.get("say"):
            parts.append(f"pasakysiu „{a['say']}“")
    return ", ".join(parts)


def _ask_parts(words: list[tuple[str, str]]) -> tuple[str, str]:
    """„nakties režimą“ -> („Gal įjungti nakties režimą?“, „įjunk nakties režimą“);
    „išjungti televizorių“ -> („Gal išjungti televizorių?“, „išjunk televizorių“)."""
    first = words[0][1]
    rest = " ".join(o for o, _ in words[1:])
    if first in VERB_FORMS:
        return f"Gal {words[0][0].lower()} {rest}?".replace(" ?", "?"), f"{VERB_FORMS[first]} {rest}".strip()
    if first in IMPERATIVE_TO_INF:
        return f"Gal {IMPERATIVE_TO_INF[first]} {rest}?".replace(" ?", "?"), " ".join(o for o, _ in words)
    obj = " ".join(o for o, _ in words)
    return f"Gal įjungti {obj}?", f"įjunk {obj}"


def parse_rule(text: str, now: datetime) -> dict | None:
    """Balso frazė -> taisyklės aprašas (kaip config faile) arba None, jei tai ne automatizacija."""
    toks = tokens(text)
    while toks and toks[0][1] in LEAD:
        toks = toks[1:]
    words = [w for _, w in toks]
    if len(words) < 3:
        return None
    trigger: dict[str, Any] | None = None
    start = 0
    # Įvykiai: „kai išeinu iš namų ...“, „kaskart kai grįžtu namo ...“
    i = 0
    while i < len(words) and words[i] in WHEN_WORDS:
        i += 1
    if i > 0 and i < len(words) and words[i] in ("as", "mes"):
        i += 1
    if i > 0 and i < len(words) and (words[i] in LEAVE_VERBS or words[i] in ARRIVE_VERBS):
        trigger = {"event": "leave_home" if words[i] in LEAVE_VERBS else "arrive_home"}
        i += 1
        while i < len(words) and words[i] in HOME_WORDS:
            i += 1
        start = i
    else:
        # Laikas: „kasdien 22:00 ...“, „kiekvieną vakarą 10 val ...“, „darbo dienomis 7 30 ...“
        days: list[int] | None = None
        j = 0
        recurring = False
        while j < len(words) and j < 6:
            w = words[j]
            if w in ("kasdien", "kasdiena", "kasvakar", "kasryt", "vakarais", "rytais"):
                recurring, j = True, j + 1
            elif w in ("kiekviena", "kas", "kiekvienu") and j + 1 < len(words) and (
                    words[j + 1] in PART_WORDS or words[j + 1].startswith(tuple(s[:4] for s in WEEKDAY_STEMS))):
                recurring = True
                nxt = words[j + 1]
                idx = next((k for k, s in enumerate(WEEKDAY_STEMS) if nxt.startswith(s[:4])), None)
                if idx is not None:
                    days = sorted(set(days or []) | {idx})
                j += 2
            elif w == "darbo" and j + 1 < len(words) and words[j + 1].startswith("dien"):
                recurring, days, j = True, [0, 1, 2, 3, 4], j + 2
            elif w.startswith("savaitgal"):
                recurring, days, j = True, [5, 6], j + 1
            elif any(w.startswith(s[:4]) and w.endswith(("ais", "iais")) for s in WEEKDAY_STEMS):
                idx = next(k for k, s in enumerate(WEEKDAY_STEMS) if w.startswith(s[:4]))
                recurring, days, j = True, sorted(set(days or []) | {idx}), j + 1  # „penktadieniais“
            elif w in ("ir", "nuo", "siol"):
                j += 1
            else:
                break
        if not recurring:
            return None
        at = None
        k = j
        while k < len(words) and words[k] in ("i", "ties", "apie", "lygiai", "valanda", "kai", "bus"):
            k += 1
        found = _time_of_day(words, k, now)
        if found is None:
            # „kiekvieną vakarą“ be valandos – 21:00; „kiekvieną rytą“ – 8:00
            part = next((words[x + 1] for x in range(j) if words[x] in ("kiekviena", "kas") and x + 1 < len(words)), "")
            default = {"vakara": 21, "ryta": 8, "nakti": 23, "diena": 12}.get(part)
            if words[0] == "vakarais":
                default = 21
            if words[0] == "rytais":
                default = 8
            if default is None:
                return None
            at, end = now.replace(hour=default, minute=0), k
        else:
            at, end = found[0], k + found[1]
        trigger = {"time": f"{at.hour:02d}:{at.minute:02d}", "days": days or list(ALL_DAYS)}
        start = end
    rest = toks[start:]
    while rest and rest[0][1] in THEN_WORDS | {"ir"}:
        rest = rest[1:]
    if not rest:
        return None
    verb = rest[0][1]
    if verb in ASK_VERBS:
        body = rest[1:]
        if body and body[0][1] in ("ar", "man", "mane", "kad"):
            body = body[1:]
        if body and body[0][1] in ("ar", "man", "mane", "kad"):
            body = body[1:]
        if not body:
            return None
        question, command = _ask_parts(body)
        actions = [{"ask": question[0].upper() + question[1:], "command": command}]
    elif verb in SAY_VERBS:
        body = rest[1:]
        while body and body[0][1] in ("kad", "jog", "man", "mane", "apie"):
            body = body[1:]
        if not body:
            return None
        phrase = " ".join(o for o, _ in body)
        phrase = phrase[0].upper() + phrase[1:]
        if verb.startswith("primin"):
            phrase = f"Primenu: {phrase[0].lower() + phrase[1:]}"
        actions = [{"say": phrase.rstrip(".") + "."}]
    else:
        actions = [{"command": " ".join(o for o, _ in rest)}]
    out: dict[str, Any] = {"when": trigger, "do": actions}
    if trigger.get("event") == "leave_home" and any("siurb" in plain(o) for o, _ in rest):
        out["only"] = {"once_a_day": True}  # siurblys – ne dažniau kaip kartą per dieną
    return out


# ---------- buvimas namie ----------

@dataclass
class Presence:
    """Ar žmogus namie (pagal telefoną). home=None – dar nežinoma."""

    home: bool | None = None
    since: float = 0.0
    away_since: float | None = None  # telefonas praneša „ne namie“, bet dar nepraėjo LEAVE_DELAY_S
    reported_at: float = 0.0


@dataclass
class Offer:
    offer_id: int
    rule_id: str
    question: str
    command: str
    at: float
    # Iniciatyvos pasiūlymams (initiative.py): ką vykdyti po „taip“ (vietoj command) ir kam pranešti atsakymą
    run: Callable[[], str] | None = None
    on_answer: Callable[[bool], str | None] | None = None


@dataclass
class Automations:
    data_path: Path
    announcer: Announcer
    execute: Callable[[str], str] = lambda text: ""  # komandos tekstas -> atsakymas (nustato serveris)
    config_path: Path | None = None
    log: Any = None
    now: Callable[[], datetime] = field(default=lambda: datetime.now().astimezone())
    clock: Callable[[], float] = time.time
    leave_delay_s: float = LEAVE_DELAY_S
    interval: float = 15.0

    def __post_init__(self):
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.presence = Presence()
        self.offers: list[Offer] = []
        self._next_offer = 1
        self.config_rules: list[Rule] = []
        self.config_error = ""
        try:
            self.config_rules = load_rules(self.config_path)
        except (OSError, ValueError) as exc:
            # Klaida faile neturi sustabdyti serverio: pasakome ją paklausus „kokios automatizacijos“
            self.config_error = str(exc)
            log.error("config/automations.json: %s", exc)
        self.voice_rules: list[Rule] = []
        self.overrides: dict[str, bool] = {}
        self.last_run: dict[str, str] = {}
        self._load()

    # ---- saugykla ----
    def _load(self) -> None:
        try:
            data = json.loads(self.data_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for raw in data.get("rules") or []:
            try:
                self.voice_rules.append(rule_from_json(raw, "voice"))
            except ValueError as exc:
                log.warning("Netinkama automatizacija %s: %s", raw, exc)
        self.overrides = {str(k): bool(v) for k, v in (data.get("enabled") or {}).items()}
        self.last_run = {str(k): str(v) for k, v in (data.get("last_run") or {}).items()}
        p = data.get("presence") or {}
        if isinstance(p.get("home"), bool):
            self.presence.home = p["home"]
            self.presence.since = float(p.get("since") or 0)

    def _save(self) -> None:
        self.data_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.data_path.with_suffix(".tmp")
        data = {
            "rules": [r.to_json() for r in self.voice_rules],
            "enabled": self.overrides,
            "last_run": self.last_run,
            "presence": {"home": self.presence.home, "since": self.presence.since},
        }
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.data_path)

    @property
    def rules(self) -> list[Rule]:
        out = []
        for r in self.config_rules + self.voice_rules:
            if r.rule_id in self.overrides:
                r.enabled = self.overrides[r.rule_id]
            out.append(r)
        return out

    def _write(self, event: str, **fields) -> None:
        if self.log is not None:
            self.log.write(event, **fields)

    # ---- taisyklių valdymas ----
    def add(self, spec: dict) -> Rule:
        with self._lock:
            n = 1 + max((int(r.rule_id[1:]) for r in self.voice_rules if r.rule_id[1:].isdigit()), default=0)
            spec = {"id": f"v{n}", **spec}
            rule = rule_from_json(spec, "voice")
            if not spec.get("name"):
                a = rule.actions[0]
                rule.name = f"{describe_trigger(rule).capitalize()}: {a.get('ask') or a.get('command') or a.get('say')}"
            same = [r for r in self.voice_rules if r.trigger == rule.trigger and r.actions == rule.actions]
            if same:
                return same[0]
            self.voice_rules.append(rule)
            self._save()
        self._write("automation_added", rule=rule.to_json())
        return rule

    def find(self, query: str) -> list[Rule]:
        q = {plain(w) for w in query.split() if len(plain(w)) > 2}
        if not q:
            return []
        found = []
        for r in self.rules:
            text = " ".join([r.rule_id, r.name, describe_trigger(r), json.dumps(r.actions, ensure_ascii=False)])
            words = {plain(w) for w in re.split(r"[\s„“\"':,.{}\[\]]+", text) if w}
            if q & words or any(w.startswith(x[:5]) for x in q for w in words if len(x) >= 5):
                found.append(r)
        return found

    def remove(self, query: str) -> str:
        with self._lock:
            if plain(query) in ("visas", "visa", "visus", "all", "viska"):
                n = len(self.voice_rules)
                self.voice_rules = []
                self._save()
                return f"Ištryniau balsu sukurtas automatizacijas ({n})." if n else "Balsu sukurtų automatizacijų nėra."
            if plain(query) in ("", "paskutine", "paskutini", "last"):
                if not self.voice_rules:
                    return "Balsu sukurtų automatizacijų nėra."
                target = self.voice_rules[-1]
            else:
                found = self.find(query)
                if not found:
                    return "Tokios automatizacijos neradau."
                target = found[0]
            if target.source == "config":
                self.overrides[target.rule_id] = False
                self._save()
                return f"„{target.name}“ aprašyta config/automations.json, todėl ją išjungiau."
            self.voice_rules = [r for r in self.voice_rules if r.rule_id != target.rule_id]
            self._save()
        self._write("automation_removed", rule=target.rule_id)
        return f"Ištryniau automatizaciją: {target.name}."

    def set_enabled(self, query: str, enabled: bool) -> str:
        with self._lock:
            found = self.find(query) if query.strip() else []
            if not found:
                return "Tokios automatizacijos neradau. Paklausk „kokios automatizacijos“."
            for r in found:
                self.overrides[r.rule_id] = enabled
            self._save()
        names = ", ".join(r.name for r in found)
        return f"{'Įjungiau' if enabled else 'Išjungiau'}: {names}."

    def set_enabled_id(self, rule_id: str, enabled: bool) -> Rule:
        """Telefono skydelio jungiklis: įjungia ar išjungia vieną automatizaciją pagal id."""
        with self._lock:
            rule = next((r for r in self.rules if r.rule_id == rule_id), None)
            if rule is None:
                raise KeyError(rule_id)
            self.overrides[rule_id] = enabled
            rule.enabled = enabled
            self._save()
        self._write("automation_enabled", rule=rule_id, enabled=enabled)
        return rule

    def get(self, rule_id: str) -> Rule | None:
        return next((r for r in self.rules if r.rule_id == rule_id), None)

    def describe(self, rule: Rule) -> str:
        return f"{describe_trigger(rule)} {describe_actions(rule)}".strip()

    def listing(self) -> str:
        rules = self.rules
        parts = []
        for r in rules:
            state = "" if r.enabled else " (išjungta)"
            parts.append(f"{describe_trigger(r)} {describe_actions(r)}{state}")
        text = ("Automatizacijos: " + "; ".join(parts) + ".") if parts else (
            "Automatizacijų dar nėra. Pasakyk, pavyzdžiui, „kai išeinu iš namų, įjunk siurblį“.")
        if self.config_error:
            text += f" Faile config/automations.json klaida: {self.config_error}"
        return text

    def presence_text(self) -> str:
        p = self.presence
        if p.home is None:
            return ("Dar nežinau, ar esi namie: telefono programėlė turi būti įjungta ir prijungtas siurblys "
                    "arba televizorius, kad telefonas atpažintų namų tinklą.")
        if p.home and p.away_since is not None:
            return "Telefonas ką tik atsijungė nuo namų Wi-Fi, laukiu, ar tikrai išėjai."
        since = datetime.fromtimestamp(p.since, self.now().tzinfo) if p.since else None
        when = f" nuo {clock(since)}" if since and since.date() == self.now().date() else ""
        return f"Pagal telefoną tu namie{when}." if p.home else f"Pagal telefoną tu ne namie{when}."

    # ---- buvimas namie ----
    def report_presence(self, home: bool) -> dict:
        """Telefonas praneša, ar jis namų tinkle. Grąžina dabartinę būseną."""
        now = self.clock()
        fire = None
        with self._lock:
            p = self.presence
            p.reported_at = now
            if home:
                p.away_since = None
                if p.home is False:
                    fire = "arrive_home"
                if p.home is not True:
                    p.home, p.since = True, now
                    self._save()
            elif p.home is None:
                # Pirmas pranešimas „ne namie“: išėjimo nematėme, todėl nieko nevykdome
                p.home, p.since = False, now
                self._save()
            elif p.home and p.away_since is None:
                p.away_since = now
        if fire:
            self._write("presence", home=True)
            self.fire_event(fire)
        self.tick_presence()
        return self.presence_state()

    def presence_state(self) -> dict:
        p = self.presence
        return {"home": p.home, "since": p.since, "leaving": p.away_since is not None}

    def tick_presence(self) -> None:
        with self._lock:
            p = self.presence
            if not (p.home and p.away_since is not None and self.clock() - p.away_since >= self.leave_delay_s):
                return
            p.home, p.since, p.away_since = False, p.away_since, None
            self._save()
        self._write("presence", home=False)
        self.fire_event("leave_home")

    # ---- vykdymas ----
    def fire_event(self, event: str) -> list[str]:
        out = []
        for r in self.rules:
            if r.enabled and r.trigger.get("event") == event and self._allowed(r):
                out.append(self.run_rule(r, EVENT_PREFIX[event]))
        return out

    def _allowed(self, r: Rule) -> bool:
        now = self.now()
        if r.between:
            start, end = r.between
            hm = f"{now.hour:02d}:{now.minute:02d}"
            inside = start <= hm < end if start <= end else (hm >= start or hm < end)
            if not inside:
                self._write("automation_skipped", rule=r.rule_id, reason="laikas")
                return False
        if r.once_a_day and self.last_run.get(r.rule_id, "")[:10] == now.date().isoformat():
            self._write("automation_skipped", rule=r.rule_id, reason="jau šiandien")
            return False
        return True

    def tick_time(self) -> list[str]:
        now = self.now()
        out = []
        for r in self.rules:
            t = r.trigger
            if not r.enabled or "time" not in t:
                continue
            h, m = (int(x) for x in t["time"].split(":"))
            due = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if not (due <= now < due + timedelta(seconds=TIME_GRACE_S)) or now.weekday() not in t["days"]:
                continue
            if self.last_run.get(r.rule_id, "")[:10] == now.date().isoformat():
                continue
            out.append(self.run_rule(r))
        return out

    def run_rule(self, r: Rule, prefix: str = "") -> str:
        with self._lock:
            self.last_run[r.rule_id] = self.now().isoformat(timespec="seconds")
            self._save()
        replies: list[str] = []
        for a in r.actions:
            if a.get("ask"):
                offer = self._offer(r, str(a["ask"]), str(a["command"]))
                self.announcer.add(offer.question, kind="automation", offer=offer.offer_id)
                replies.append(offer.question)
                continue
            if a.get("say"):
                self.announcer.add(str(a["say"]), kind="automation")
                replies.append(str(a["say"]))
                continue
            try:
                reply = self.execute(str(a["command"])) or "Atlikta."
            except Exception as exc:  # viena klaida neturi sustabdyti kitų veiksmų
                log.exception("Automatizacijos %s klaida", r.rule_id)
                reply = f"Nepavyko „{a['command']}“: {exc}"
            self.announcer.add(f"{prefix} {reply}".strip(), kind="automation")
            replies.append(reply)
        self._write("automation_run", rule=r.rule_id, replies=replies)
        return " ".join(replies)

    def _offer(self, r: Rule, question: str, command: str) -> Offer:
        with self._lock:
            offer = Offer(self._next_offer, r.rule_id, question, command, self.clock())
            self._next_offer += 1
            now = self.clock()
            self.offers = [o for o in self.offers if now - o.at <= OFFER_WINDOW_S] + [offer]
            return offer

    def propose(self, source: str, question: str, run: Callable[[], str], kind: str = "suggestion",
                on_answer: Callable[[bool], str | None] | None = None, command: str = "",
                announce: bool = True) -> Offer:
        """Pasiūlymas ne iš taisyklės (pvz. iniciatyva: „Paprastai tokiu metu įjungi televizorių. Įjungti?“).
        Atsakoma taip pat: balsu „taip“ / „ne“ arba telefono mygtukais.
        announce=False – klausimas jau yra atsakyme į komandą, todėl atskirai nepranešamas."""
        with self._lock:
            now = self.clock()
            offer = Offer(self._next_offer, source, question, command or question, now, run=run, on_answer=on_answer)
            self._next_offer += 1
            self.offers = [o for o in self.offers if now - o.at <= OFFER_WINDOW_S] + [offer]
        if announce:
            self.announcer.add(question, kind=kind, offer=offer.offer_id)
        return offer

    def pending_offer(self) -> Offer | None:
        now = self.clock()
        with self._lock:
            live = [o for o in self.offers if now - o.at <= OFFER_WINDOW_S]
            return live[-1] if live else None

    def answer_offer(self, offer_id: int | None, accept: bool) -> str:
        """Atsakymas į pasiūlymą: offer_id – iš pranešimo telefone, None – paskutinis galiojantis."""
        with self._lock:
            if offer_id is None:
                offer = self.pending_offer()
            else:
                offer = next((o for o in self.offers if o.offer_id == offer_id), None)
            if offer is None or self.clock() - offer.at > OFFER_WINDOW_S:
                return "Šis pasiūlymas jau nebegalioja."
            self.offers = [o for o in self.offers if o.offer_id != offer.offer_id]
        self._write("automation_offer", rule=offer.rule_id, accept=accept)
        note = None
        if offer.on_answer is not None:
            try:
                note = offer.on_answer(accept)
            except Exception:
                log.exception("Pasiūlymo %s atsakymo klaida", offer.rule_id)
        if not accept:
            return note or "Gerai, nedarysiu."
        try:
            reply = (offer.run() if offer.run is not None else self.execute(offer.command)) or "Atlikta."
        except Exception as exc:
            log.exception("Pasiūlymo %s klaida", offer.rule_id)
            return f"Nepavyko „{offer.command}“: {exc}"
        return f"{reply} {note}" if note else reply

    # ---- balso komandos ----
    def handle(self, text: str) -> str | None:
        """Taisyklių kūrimas ir valdymas balsu. None – tai ne automatizacijų komanda."""
        words = [w for _, w in tokens(text) if w not in LEAD]
        phrase = " ".join(words)
        if not words:
            return None
        if phrase in LIST_PHRASES or (len(words) <= 4 and words[0] in ("kokios", "kokias", "parodyk") and any(
                w.startswith(AUTOMATION_WORDS) for w in words)):
            return self.listing()
        if phrase in PRESENCE_PHRASES:
            return self.presence_text()
        auto_at = next((i for i, w in enumerate(words) if w.startswith(AUTOMATION_WORDS)), None)
        if auto_at is not None and auto_at <= 2:
            query = " ".join(o for o, w in tokens(text)[0:] if w not in LEAD and not w.startswith(AUTOMATION_WORDS)
                             and w not in DELETE_VERBS | DISABLE_VERBS | ENABLE_VERBS | {"apie", "su", "kuri", "kur"})
            if words[0] in DELETE_VERBS:
                return self.remove(query)
            if words[0] in DISABLE_VERBS:
                return self.set_enabled(query, False)
            if words[0] in ENABLE_VERBS:
                return self.set_enabled(query, True)
        spec = parse_rule(text, self.now())
        if spec is None:
            return None
        rule = self.add(spec)
        reply = f"Gerai. {describe_trigger(rule).capitalize()} {describe_actions(rule)}."
        if "event" in rule.trigger and self.presence.home is None:
            reply += (" Kad žinočiau, kada išeini ir grįžti, telefone turi veikti Jarvis programėlė,"
                      " o kompiuteryje būti prijungtas siurblys arba televizorius.")
        return reply

    def handle_answer(self, text: str) -> str | None:
        """„Taip“ / „ne“ į paskutinį pasiūlymą („Gal įjungti nakties režimą?“). None – pasiūlymo nėra."""
        phrase = " ".join(w for _, w in tokens(text) if w not in LEAD)
        if phrase not in YES and phrase not in NO:
            return None
        offer = self.pending_offer()
        if offer is None:
            return None
        return self.answer_offer(offer.offer_id, phrase in YES)

    # ---- įrankis Claude'ui ----
    def tool(self) -> Tool:
        def run(a: dict) -> str:
            action = a.get("action")
            if action == "list":
                return self.listing()
            if action == "presence":
                return self.presence_text()
            if action in ("remove", "disable", "enable"):
                q = str(a.get("query") or "")
                return self.remove(q) if action == "remove" else self.set_enabled(q, action == "enable")
            if action != "add":
                raise ToolError("Nežinomas veiksmas.")
            trigger = a.get("trigger")
            if trigger in EVENTS:
                when: dict[str, Any] = {"event": trigger}
            elif trigger == "time":
                when = {"time": str(a.get("time") or ""), "days": a.get("days") or "kasdien"}
            else:
                raise ToolError("trigger: leave_home, arrive_home arba time.")
            command = str(a.get("command") or "").strip()
            say = str(a.get("say") or "").strip()
            ask = str(a.get("ask") or "").strip()
            if command:
                do = [{"ask": ask, "command": command} if ask else {"command": command}]
            elif say:
                do = [{"say": say}]
            else:
                raise ToolError("Reikia command arba say.")
            try:
                once = trigger == "leave_home" and "siurb" in plain(command.replace(" ", ""))
                rule = self.add({"when": when, "do": do, **({"only": {"once_a_day": True}} if once else {})})
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            return f"Sukurta: {describe_trigger(rule)} {describe_actions(rule)}."

        return tool(
            "automation",
            "Automatizacijos: Jarvis pats atlieka komandą, kai vartotojas išeina iš namų (leave_home), grįžta "
            "(arrive_home) arba nustatytu laiku (time, HH:MM, days: kasdien / darbo dienomis / savaitgaliais / "
            "savaitės dienos per kablelį). command – Jarvio komanda lietuviškai, kaip ją sakytų vartotojas "
            "(„įjunk siurblį“, „nakties režimas“). Jei ask netuščias, Jarvis pirma paklausia (ask – klausimas) ir "
            "vykdo tik po „taip“. say – tik pasakyti tekstą. action: add, list, remove/disable/enable (query – "
            "žodžiai iš taisyklės), presence – ar vartotojas namie. Nenaudotų laukų reikšmė – tuščia eilutė.",
            {"action": {"type": "string", "enum": ["add", "list", "remove", "disable", "enable", "presence"]},
             "trigger": {"type": "string", "enum": ["leave_home", "arrive_home", "time", ""]},
             "time": {"type": "string"}, "days": {"type": "string"},
             "command": {"type": "string"}, "ask": {"type": "string"}, "say": {"type": "string"},
             "query": {"type": "string"}},
            run,
        )

    # ---- fono gija ----
    def tick(self) -> None:
        self.tick_presence()
        self.tick_time()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="jarvis-automations", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.tick()
            except Exception:
                log.exception("Automatizacijų klaida")
