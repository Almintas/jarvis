"""Priminimai ir laikmačiai: „Jarvis, primink po 20 min išjungti orkaitę“, „laikmatis 5 minutėms“,
„primink 18:30 paskambinti mamai“, „primink rytoj nupirkti pieno“.

Priminimai saugomi `data/reminders.json`, todėl išlieka ir perkrovus serverį (praleisti pasakomi iškart).
Kai ateina laikas, tekstas įdedamas į pranešimų eilę (`/announcements`), o balso klientas jį ištaria.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from .lt import MONTHS_GEN, clock, duration_after, duration_label, plain, plural, read_number, tokens
from .tools.base import Tool, ToolError, tool

REMIND_VERBS = {"primink", "priminkite", "priminti", "primintum", "priminsi", "pazadink", "pazadinkite"}
TIMER_WORDS = {"laikmatis", "laikmati", "laikmacio", "laikmaciui", "taimeris", "taimeri", "taimerio", "timer"}
TIMER_VERBS = {"nustatyk", "uzvesk", "ijunk", "paleisk", "pastatyk", "uzdek", "nustatyti", "set"}
LEAD_FILLER = {"jarvis", "prasau", "gal", "gali", "galetum", "man", "mane", "kad", "jog", "apie", "tai", "nu", "ok"}
DAY_WORDS = {"siandien": 0, "rytoj": 1, "poryt": 2}
PART_OF_DAY = {"ryte": 9, "ryto": None, "vakare": 19, "vakaro": None, "dienos": None, "nakties": None,
               "popiet": 15, "pietu": None}
MAX_DELAY = timedelta(days=60)


@dataclass
class When:
    at: datetime
    relative: bool  # „po 20 min“ (True) ar „18:30“ (False)
    start: int
    end: int  # žodžių intervalas [start, end), kurį užima laiko išraiška


def _unit_seconds(word: str) -> int | None:
    if word.startswith("sek") or word == "s":
        return 1
    if word.startswith("min"):
        return 60
    if word.startswith("val") or word == "h":
        return 3600
    return None


def _duration(words: list[str], i: int) -> tuple[int, int] | None:
    """Trukmė nuo i: „20 minuciu“, „valandos“, „pusvalandzio“, „pusantros valandos“, „1 val 30 min“.
    Grąžina (sekundės, kiek žodžių)."""
    total, j = 0, i
    while j < len(words):
        w = words[j]
        if w.startswith("pusvaland"):
            total, j = total + 1800, j + 1
        elif w.startswith("pusantr") and j + 1 < len(words) and _unit_seconds(words[j + 1]):
            total, j = total + int(1.5 * _unit_seconds(words[j + 1])), j + 2
        elif _unit_seconds(w) == 3600 and w not in ("val",) and j == i:
            total, j = total + 3600, j + 1  # „po valandos“, „po valandą“
        elif w in ("minutes", "minute", "minutei") and j == i:
            total, j = total + 60, j + 1  # „po minutės“
        else:
            num = read_number(words, j)
            if num is None or num[1] + j >= len(words):
                break
            unit = _unit_seconds(words[j + num[1]])
            if unit is None:
                break
            total, j = total + num[0] * unit, j + num[1] + 1
        if j < len(words) - 1 and words[j] == "ir":
            j += 1  # „valandos ir 30 minuciu“
            continue
        if j < len(words) and (read_number(words, j) or words[j].startswith("pus")):
            continue  # „1 val 30 min“
        break
    if total == 0:
        return None
    if words[j - 1] == "ir":
        j -= 1
    return total, j - i


def _time_of_day(words: list[str], i: int, now: datetime) -> tuple[datetime, int] | None:
    """„rytoj 9 30“, „18 30“, „7 ryto“, „rytoj“, „19 val“, „siandien vakare“. Grąžina (laikas, kiek žodžių)."""
    j, day = i, None
    if j < len(words) and words[j] in DAY_WORDS:
        day, j = DAY_WORDS[words[j]], j + 1
    while j < len(words) and words[j] in ("i", "apie", "iki", "ties", "nuo"):
        j += 1
    hour = minute = None
    sure = day is not None
    num = read_number(words, j)
    if num and 0 <= num[0] <= 24:
        hour, j2 = num[0] % 24, j + num[1]
        if j2 < len(words) and words[j2].startswith("val"):
            j2, sure = j2 + 1, True
        m = read_number(words, j2)
        if m and 0 <= m[0] <= 59 and (words[j2].isdigit() and len(words[j2]) == 2 or sure):
            minute, j2, sure = m[0], j2 + m[1], True
            if j2 < len(words) and words[j2].startswith("min"):
                j2 += 1
        if j2 < len(words) and words[j2] in PART_OF_DAY:
            part, j2, sure = words[j2], j2 + 1, True
            if part in ("vakaro", "vakare", "nakties", "popiet", "pietu") and 1 <= hour < 12 and part != "nakties":
                hour += 12
            if part == "dienos" and 1 <= hour <= 6:
                hour += 12
        if sure:
            j = j2
        else:
            hour = None
    elif j < len(words) and words[j] in PART_OF_DAY and PART_OF_DAY[words[j]]:
        hour, j, sure = PART_OF_DAY[words[j]], j + 1, True
    if not sure:
        return None
    if hour is None:
        hour = 9  # „primink rytoj nupirkti pieno“ – 9 ryto
    target = now.replace(hour=hour, minute=minute or 0, second=0, microsecond=0)
    if day is not None:
        target += timedelta(days=day)
    elif target <= now:
        target += timedelta(days=1)
    return target, j - i


def find_when(words: list[str], now: datetime, bare_duration: bool = False) -> When | None:
    for i in range(len(words)):
        w = words[i]
        if w in ("po", "uz", "per") or bare_duration:
            k = i + 1 if w in ("po", "uz", "per") else i
            d = _duration(words, k)
            if d:
                return When(now + timedelta(seconds=d[0]), True, i, k + d[1])
        t = _time_of_day(words, i, now)
        if t:
            return When(t[0], False, i, i + t[1])
    return None


@dataclass
class ParsedReminder:
    at: datetime
    relative: bool
    message: str
    timer: bool


def parse_reminder(text: str, now: datetime) -> ParsedReminder | None:
    """Atpažįsta priminimo ar laikmačio komandą. None – tai ne priminimas."""
    toks = [t for t in tokens(text)]
    while toks and toks[0][1] in LEAD_FILLER:
        toks = toks[1:]
    if not toks:
        return None
    words = [t[1] for t in toks]
    first = words[0]
    timer_at = next((i for i, w in enumerate(words[:3]) if w in TIMER_WORDS), None)
    if first in REMIND_VERBS:
        rest = 1
        timer = False
    elif timer_at is not None and (timer_at == 0 or words[0] in TIMER_VERBS):
        rest = timer_at + 1
        timer = True
    else:
        return None
    when = find_when(words[rest:], now, bare_duration=timer)
    if when is None:
        return None
    start, end = when.start + rest, when.end + rest
    message_toks = toks[rest:start] + toks[end:]
    while message_toks and message_toks[0][1] in LEAD_FILLER | {"ir"}:
        message_toks = message_toks[1:]
    message = " ".join(o for o, _ in message_toks).strip(" ,.")
    if first in ("pazadink", "pazadinkite") and not message:
        message = "Laikas keltis"
    return ParsedReminder(when.at, when.relative, message, timer or not message)


# ---------- saugykla ir laikas ----------

@dataclass
class Reminder:
    id: int
    due: str  # ISO laikas
    message: str
    timer: bool
    created: str

    @property
    def due_dt(self) -> datetime:
        return datetime.fromisoformat(self.due)


class Announcer:
    """Pranešimai, kuriuos balso klientai ištaria patys (priminimai, rytinė santrauka)."""

    KEEP_S = 10 * 60

    def __init__(self, clock=time.time):
        self.clock = clock
        self._lock = threading.Lock()
        self._items: list[dict] = []
        self._next = 1
        # Kas dar gauna kiekvieną pranešimą (pvz. ntfy.sh siuntėjas telefonui); kviečiama su įrašu
        self.listeners: list[Callable[[dict], None]] = []

    def add(self, text: str, kind: str = "reminder", image: str | None = None, only: str | None = None,
            offer: int | None = None) -> dict:
        """only="pc" – pranešimas tik kompiuteriui (pvz. pasisveikinimas): telefonas ir ntfy jo negauna."""
        with self._lock:
            item = {"id": self._next, "text": text, "kind": kind, "at": self.clock()}
            if image:
                item["image"] = image
            if offer is not None:
                # Pasiūlymas („Gal įjungti nakties režimą?“): telefonas rodo mygtukus „Taip“ ir „Ne“
                item["offer"] = offer
            if only:
                item["only"] = only
            self._next += 1
            self._items = [i for i in self._items if self.clock() - i["at"] <= self.KEEP_S] + [item]
        for listener in list(self.listeners):
            try:
                listener(dict(item))
            except Exception:  # siuntėjo klaida neturi sugadinti priminimo
                import logging

                logging.getLogger("jarvis").exception("Pranešimo siuntėjo klaida")
        return item

    def since(self, after: int, source: str | None = None) -> dict:
        now = self.clock()
        with self._lock:
            items = [i for i in self._items if i["id"] > after and now - i["at"] <= self.KEEP_S
                     and (not i.get("only") or source is None or i["only"] == source)]
            return {"last_id": self._next - 1, "items": items}


class Reminders:
    def __init__(self, path: Path, announcer: Announcer, now: Callable[[], datetime] | None = None, log=None):
        self.path = path
        self.announcer = announcer
        self.now = now or (lambda: datetime.now().astimezone())
        self.log = log
        self._lock = threading.Lock()
        self.items: list[Reminder] = []
        self.state: dict = {}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for raw in data.get("reminders", []):
            try:
                r = Reminder(**raw)
                r.due_dt
            except (TypeError, ValueError):
                continue
            self.items.append(r)
        self.state = data.get("state", {}) if isinstance(data.get("state"), dict) else {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        data = {"reminders": [asdict(r) for r in self.items], "state": self.state}
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def add(self, at: datetime, message: str, timer: bool = False) -> Reminder:
        now = self.now()
        if at.tzinfo is None:
            at = at.replace(tzinfo=now.tzinfo)
        if at <= now:
            raise ToolError("Tas laikas jau praėjo.")
        if at - now > MAX_DELAY:
            raise ToolError("Galiu priminti daugiausia po 60 dienų.")
        with self._lock:
            rid = max((r.id for r in self.items), default=0) + 1
            r = Reminder(rid, at.isoformat(timespec="seconds"), message.strip(), timer, now.isoformat(timespec="seconds"))
            self.items.append(r)
            self.items.sort(key=lambda x: x.due_dt)
            self._save()
        return r

    def confirm(self, r: Reminder, relative: bool) -> str:
        now = self.now()
        due = r.due_dt
        if relative:
            when = duration_after((due - now).total_seconds())
        else:
            days = (due.date() - now.date()).days
            prefix = {0: "", 1: "rytoj ", 2: "poryt "}.get(days, f"{MONTHS_GEN[due.month - 1]} {due.day}, ")
            when = f"{prefix}{clock(due)}"
        if r.timer:
            return f"Laikmatis nustatytas, baigsis {when}."
        return f"Gerai, priminsiu {when}."

    def pending(self) -> list[Reminder]:
        with self._lock:
            return sorted(self.items, key=lambda x: x.due_dt)

    def describe(self) -> str:
        items = self.pending()
        if not items:
            return "Priminimų nėra."
        now = self.now()
        parts = []
        for r in items[:5]:
            due = r.due_dt
            if due - now < timedelta(hours=2):
                when = duration_after((due - now).total_seconds())
            elif due.date() == now.date():
                when = clock(due)
            elif (due.date() - now.date()).days == 1:
                when = f"rytoj {clock(due)}"
            else:
                when = f"{MONTHS_GEN[due.month - 1]} {due.day}, {clock(due)}"
            parts.append(f"{when} {'laikmatis' if r.timer and not r.message else r.message}".strip())
        n = len(items)
        head = f"Turi {n} {plural(n, 'priminimą', 'priminimus', 'priminimų')}"
        return f"{head}: " + "; ".join(parts) + "."

    def today(self) -> list[Reminder]:
        now = self.now()
        return [r for r in self.pending() if r.due_dt.date() == now.date()]

    def cancel(self, which: str) -> str:
        which = (which or "").strip()
        with self._lock:
            if not self.items:
                return "Priminimų ir taip nėra."
            if plain(which) in ("all", "visus", "visi", "viska"):
                n = len(self.items)
                self.items = []
                self._save()
                return f"Atšaukiau visus priminimus ({n})." if n > 1 else "Atšaukiau priminimą."
            if plain(which) in ("", "last", "paskutini", "paskutinis"):
                target = max(self.items, key=lambda r: (r.created, r.id))
            elif plain(which) in ("timer", "laikmati", "laikmatis"):
                timers = [r for r in self.items if r.timer]
                if not timers:
                    return "Laikmačių nėra."
                target = max(timers, key=lambda r: (r.created, r.id))
            else:
                q = {plain(w) for w in which.split() if len(plain(w)) > 2}
                found = [r for r in self.items if q & {plain(w) for w in r.message.split()}]
                if not found:
                    return "Tokio priminimo neradau."
                target = found[0]
            self.items = [r for r in self.items if r.id != target.id]
            self._save()
        what = "laikmatį" if target.timer and not target.message else f"priminimą „{target.message}“"
        return f"Atšaukiau {what}."

    def cancel_id(self, rid: int) -> str:
        """Telefono skydelio mygtukas „atšaukti“ prie konkretaus priminimo."""
        with self._lock:
            target = next((r for r in self.items if r.id == rid), None)
            if target is None:
                raise KeyError(rid)
            self.items = [r for r in self.items if r.id != rid]
            self._save()
        what = "laikmatį" if target.timer and not target.message else f"priminimą „{target.message}“"
        return f"Atšaukiau {what}."

    # ---- vykdymas ----
    def fire_due(self) -> list[str]:
        """Pasako visus atėjusius priminimus. Kviečiama kas sekundę."""
        now = self.now()
        with self._lock:
            due = [r for r in self.items if r.due_dt <= now]
            if not due:
                return []
            self.items = [r for r in self.items if r.due_dt > now]
            self._save()
        texts = []
        for r in due:
            late = (now - r.due_dt) > timedelta(minutes=2)
            if r.timer and not r.message:
                created = datetime.fromisoformat(r.created)
                text = f"{duration_label((r.due_dt - created).total_seconds()).capitalize()} laikmatis baigėsi."
            else:
                text = f"Primenu: {r.message}."
            if late:
                text = f"Praleistas priminimas, turėjo būti {clock(r.due_dt)}. " + text
            self.announcer.add(text)
            if self.log:
                self.log.write("reminder", text=text, due=r.due)
            texts.append(text)
        return texts

    def tools(self) -> list[Tool]:
        def set_reminder(a: dict) -> str:
            minutes = a.get("minutes_from_now") or 0
            at_text = str(a.get("at", "")).strip()
            message = str(a.get("message", "")).strip()
            now = self.now()
            if at_text:
                try:
                    if len(at_text) <= 5:
                        h, m = (int(x) for x in at_text.split(":"))
                        at = now.replace(hour=h, minute=m, second=0, microsecond=0)
                        if at <= now:
                            at += timedelta(days=1)
                    else:
                        at = datetime.fromisoformat(at_text)
                except ValueError as exc:
                    raise ToolError("Laiką nurodyk HH:MM arba YYYY-MM-DD HH:MM.") from exc
                relative = False
            elif float(minutes) > 0:
                at, relative = now + timedelta(minutes=float(minutes)), True
            else:
                raise ToolError("Nenurodytas laikas.")
            r = self.add(at, message, timer=not message)
            return self.confirm(r, relative)

        return [
            tool("set_reminder",
                 "Nustato priminimą arba laikmatį. Jarvis ištars jį balsu, kai ateis laikas. "
                 "Nurodyk arba minutes_from_now (>0), arba at (HH:MM arba YYYY-MM-DD HH:MM vietos laiku; kitam – 0 ir \"\"). "
                 "Tuščias message – paprastas laikmatis.",
                 {"message": {"type": "string", "description": "Ką priminti, pvz. „išjungti orkaitę“"},
                  "minutes_from_now": {"type": "number", "description": "Po kiek minučių (0 – jei nurodytas at)"},
                  "at": {"type": "string", "description": "HH:MM arba YYYY-MM-DD HH:MM, arba \"\""}},
                 set_reminder),
            tool("list_reminders", "Išvardija laukiančius priminimus ir laikmačius.", {},
                 lambda a: self.describe()),
            tool("cancel_reminder",
                 "Atšaukia priminimą: which = \"last\" (paskutinį), \"all\" (visus), \"timer\" arba žodžiai iš priminimo.",
                 {"which": {"type": "string"}},
                 lambda a: self.cancel(str(a.get("which", "")))),
        ]


class Scheduler:
    """Fono gija: kas sekundę pasako atėjusius priminimus ir (jei įjungta) rytinę santrauką."""

    def __init__(self, reminders: Reminders, morning: Callable[[], None] | None = None, interval: float = 1.0):
        self.reminders = reminders
        self.morning = morning
        self.interval = interval
        self.extra: list[Callable[[], None]] = []  # kiti kasdieniai darbai (pvz. vakaro komandų peržiūra)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> None:
        self.reminders.fire_due()
        if self.morning:
            self.morning()
        for job in self.extra:
            job()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="jarvis-reminders", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.tick()
            except Exception:  # viena klaida neturi sustabdyti priminimų
                import logging

                logging.getLogger("jarvis").exception("Priminimų klaida")
