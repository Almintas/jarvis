"""Kasdienė informacija be AI: laikas, data, orai, priminimai, atmintis ir rytinė santrauka.

DailyCommands atpažįsta aiškias frazes („kiek valandų“, „koks oras rytoj“, „primink po 20 min …“,
„prisimink, kad …“, „labas rytas“) ir paverčia jas įrankio kvietimu, kaip ir quick.py.
Visa kita (pvz. „ar reikės skėčio savaitgalį“) keliauja Claude, kuris turi tuos pačius įrankius.
"""

from __future__ import annotations

import difflib
import re
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any, Callable

from .lt import clock, date_phrase, plain, tokens
from .memory import Memory
from .notes import NOTE_VERBS
from .reminders import Announcer, Reminders, Scheduler, parse_reminder
from .tools.base import Tool, ToolError, tool
from .weather import Weather

FILLER = {"jarvis", "jarvi", "prasau", "pone", "gal", "gali", "galetum", "galite", "nu", "ok", "okei", "pasakyk",
          "sakyk", "o", "a", "tai", "ar"}

TIME_PHRASES = {"kiek valandu", "kiek dabar valandu", "kiek laiko", "kiek dabar laiko", "kelinta valanda",
                "kuri valanda", "koks laikas", "kiek val", "valandos", "laikas"}
DATE_PHRASES = {"kokia diena", "kokia siandien diena", "kokia data", "kokia siandien data", "kelinta siandien",
                "kelintoji siandien", "kokia savaites diena", "kas siandien per diena", "siandien kokia diena"}
MORNING_PHRASES = {"labas rytas", "rytine santrauka", "ryto santrauka", "dienos santrauka",
                   "kas siandien", "kas siandien laukia", "ka siandien turiu", "santrauka", "geras rytas"}
LIST_REMINDERS = {"kokie priminimai", "kokie mano priminimai", "kokius turiu priminimus", "priminimai",
                  "mano priminimai", "parodyk priminimus", "kiek liko laikmaciui", "kiek liko laikmacio",
                  "kiek laiko liko", "kiek liko", "laikmatis", "ar yra priminimu", "kokius priminimus turiu"}
CANCEL_VERBS = {"atsauk", "atsaukti", "istrink", "panaikink", "isjunk", "sustabdyk", "nutrauk"}
MEMORY_LIST = {"ka apie mane zinai", "ka zinai apie mane", "ka prisimeni", "ka atsimeni", "ka esi isimines",
               "ka isiminei", "ka apie mane prisimeni"}
# „ką žinai apie mano šeimą“, „kokie mano pomėgiai“ – tik tos rūšies faktai
MEMORY_ABOUT = {
    "person": {"ka zinai apie mano seima", "ka zinai apie mano zmones", "ka zinai apie mano artimuosius",
               "ka prisimeni apie mano seima", "ka zinai apie mano draugus", "ka zinai apie mano artimus",
               "kokius mano zmones zinai", "ka zinai apie mano giminaicius"},
    "like": {"kokie mano pomegiai", "ka as megstu", "ka zinai apie mano pomegius", "ka megstu",
             "kokius mano pomegius zinai", "kas man patinka"},
}
REMEMBER_VERBS = {"prisimink", "isimink", "atsimink", "isidemek", "prisiminkite", "isiminkite"}
FORGET_VERBS = {"pamirsk", "pamirskite", "uzmirsk"}

WEATHER_WORDS = {"oras", "orai", "oru", "ora", "orus", "temperatura", "temperaturos", "laipsniu", "lauke"}
WEATHER_LEAD = {"koks", "kokie", "kokia", "kiek", "ar", "pasakyk", "kaip", "orai", "oras", "bus", "lis", "snigs"}
RAIN_WORDS = {"lis", "lyja", "snigs", "sninga", "skeci", "skecio", "lietus", "lietaus", "sniegas"}
WEATHER_DAY = {"rytoj": "tomorrow", "poryt": "day_after", "siandien": "today", "dabar": "now"}
NOT_CITY = WEATHER_WORDS | WEATHER_LEAD | RAIN_WORDS | set(WEATHER_DAY) | {
    "bus", "yra", "dabar", "lauke", "musu", "pas", "mus", "cia", "siandienai", "laukia", "kas", "per", "i", "is",
    "kaip", "temperatura", "prognoze", "prognozes", "orams", "sauleta", "salta", "silta", "reikes", "skecio",
}


def _phrase(text: str) -> tuple[str, list[tuple[str, str]]]:
    toks = [t for t in tokens(text) if t[1] not in FILLER]
    return " ".join(w for _, w in toks), toks


def _close(phrase: str, options: set[str], cutoff: float = 0.85) -> bool:
    return phrase in options or bool(difflib.get_close_matches(phrase, list(options), n=1, cutoff=cutoff))


class Daily:
    """Laikas, orai, priminimai ir atmintis kartu: įrankiai Claude'ui ir greitos komandos be AI."""

    def __init__(
        self,
        data_dir: Path,
        city: str = "Vilnius",
        morning_at: str = "",
        weather: Weather | None = None,
        now: Callable[[], datetime] | None = None,
        log=None,
        announcer: Announcer | None = None,
        google=None,
    ):
        self.now = now or (lambda: datetime.now().astimezone())
        self.announcer = announcer or Announcer()
        # Google kalendorius ir Gmail (jarvis/google.py); None – neprijungta
        self.google = google
        if google is not None and google.announcer is None:
            google.announcer = self.announcer
        self.memory = Memory(Path(data_dir) / "memory.json")
        self.reminders = Reminders(Path(data_dir) / "reminders.json", self.announcer, self.now, log)
        self.weather = weather or Weather(city)
        self.log = log
        self.morning_at = _parse_hhmm(morning_at)
        self.scheduler = Scheduler(self.reminders, self.morning_tick if self.morning_at else None)

    # ---- laikas ir santrauka ----
    def clock_text(self, what: str) -> str:
        now = self.now()
        if what == "date":
            return f"Šiandien {date_phrase(now)}."
        return f"Dabar {clock(now)}."

    def morning_summary(self) -> str:
        now = self.now()
        greet = "Labas rytas" if now.hour < 12 else ("Laba diena" if now.hour < 18 else "Labas vakaras")
        parts = [f"{greet}. Šiandien {date_phrase(now)}."]
        try:
            parts.append(self.weather.report("", "now"))
        except ToolError:
            parts.append("Orų gauti nepavyko.")
        today = self.reminders.today()
        if today:
            items = "; ".join(f"{clock(r.due_dt)} {r.message or 'laikmatis'}" for r in today[:4])
            parts.append(f"Šiandienos priminimai: {items}.")
        if self.google is not None:
            parts.extend(self.google.morning_parts())
        return " ".join(parts)

    def morning_tick(self) -> None:
        """Kartą per dieną nustatytu laiku (JARVIS_MORNING) pasako rytinę santrauką."""
        now = self.now()
        start = now.replace(hour=self.morning_at.hour, minute=self.morning_at.minute, second=0, microsecond=0)
        if not start <= now < start + timedelta(hours=2):
            return
        today = now.date().isoformat()
        if self.reminders.state.get("morning_done") == today:
            return
        self.reminders.state["morning_done"] = today
        self.reminders._save()
        self.announcer.add(self.morning_summary(), kind="morning")

    def context(self) -> str:
        """Papildomi nurodymai Claude'ui: atmintis ir kasdieniai įrankiai."""
        guide = ("Vartotojo miestas orams: " + self.weather.default_city + ". Orams naudok weather (ne paiešką), "
                 "priminimams ir laikmačiams – set_reminder, list_reminders, cancel_reminder. "
                 "Kai vartotojas pasako ką nors apie save, ką verta žinoti ateityje, arba prašo įsiminti – remember.")
        if self.google is not None and self.google.configured:
            guide += " " + self.google.context()
        mem = self.memory.context()
        return guide + ("\n\n" + mem if mem else "")

    def tools(self) -> list[Tool]:
        return [
            tool("clock", "Dabartinis laikas (time) arba data (date).",
                 {"what": {"type": "string", "enum": ["time", "date"]}},
                 lambda a: self.clock_text(str(a.get("what", "time")))),
            tool("morning_summary", "Rytinė santrauka: data, orai, šiandienos priminimai, kalendorius ir nauji laiškai.", {},
                 lambda a: self.morning_summary()),
            self.weather.tool(),
            *self.reminders.tools(),
            *self.memory.tools(),
            tool("recall", "Ką Jarvis prisimena apie vartotoją: viską arba tik žmones (person), įpročius (habit), "
                           "pomėgius (like).",
                 {"about": {"type": "string", "enum": ["all", "person", "habit", "like", "other"]}},
                 lambda a: self.memory.summary(str(a.get("about", "all")))),
            *(self.google.tools() if self.google is not None else []),
        ]

    # ---- greitos komandos ----
    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        phrase, toks = _phrase(text)
        if not phrase:
            return None
        words = phrase.split()

        if _close(phrase, TIME_PHRASES):
            return "clock", {"what": "time"}
        if _close(phrase, DATE_PHRASES):
            return "clock", {"what": "date"}
        if _close(phrase, MORNING_PHRASES, 0.9):
            return "morning_summary", {}
        for about, phrases in MEMORY_ABOUT.items():
            if _close(phrase, phrases, 0.9):
                return "recall", {"about": about}
        if _close(phrase, MEMORY_LIST):
            return "recall", {"about": "all"}

        # Atmintis: „prisimink, kad mano mėgstama grupė Imagine Dragons“
        if words[0] in REMEMBER_VERBS and len(words) >= 2:
            fact_toks = toks[1:]
            while fact_toks and fact_toks[0][1] in ("kad", "jog", "man", "tai"):
                fact_toks = fact_toks[1:]
            fact = " ".join(o for o, _ in fact_toks).strip(" ,.")
            if fact:
                return "remember", {"fact": fact}
        if words[0] in FORGET_VERBS and len(words) >= 2:
            rest = " ".join(o for o, _ in toks[1:]).strip(" ,.")
            everything = plain(rest) in ("viska", "viskas", "viska apie mane")
            return "forget", {"fact": "" if everything else re.sub(r"^(kad|jog)\s+", "", rest), "everything": everything}

        # Priminimai
        if _close(phrase, LIST_REMINDERS):
            return "list_reminders", {}
        if words[0] in CANCEL_VERBS and len(words) >= 2 and any(w.startswith(("primin", "laikmat", "taimer")) for w in words[1:3]):
            if "visus" in words or "visi" in words:
                return "cancel_reminder", {"which": "all"}
            if any(w.startswith(("laikmat", "taimer")) for w in words):
                return "cancel_reminder", {"which": "timer"}
            return "cancel_reminder", {"which": "last"}
        parsed = parse_reminder(text, self.now())
        if parsed:
            mins = (parsed.at - self.now()).total_seconds() / 60
            if parsed.relative:
                return "set_reminder", {"message": parsed.message, "minutes_from_now": round(mins, 2), "at": ""}
            return "set_reminder", {"message": parsed.message, "minutes_from_now": 0,
                                    "at": parsed.at.strftime("%Y-%m-%d %H:%M")}

        # „užsirašyk, kad rytoj susitikimas“ – tai užrašas, ne klausimas apie kalendorių, paštą ar orus
        if words[0] in NOTE_VERBS:
            return None
        if self.google is not None:
            found = self.google.match(text)
            if found:
                return found
        return self._weather(words, toks)

    def _weather(self, words: list[str], toks: list[tuple[str, str]]) -> tuple[str, dict[str, Any]] | None:
        has_weather = any(w in WEATHER_WORDS for w in words)
        rain_q = words[0] in ("ar", "lis", "snigs") or any(w in RAIN_WORDS for w in words)
        if not (has_weather or rain_q) or len(words) > 6:
            return None
        if not has_weather and not any(w in ("lis", "snigs", "lyja", "sninga") for w in words):
            return None
        day = "now"
        for w in words:
            if w in WEATHER_DAY:
                day = WEATHER_DAY[w]
        # Miestas: likęs žodis, prasidedantis didžiąja raide arba po „i“/„in“, pvz. „koks oras Kaune“
        if "vakar" in words or "savaitgali" in words or "savaite" in words:
            return None  # praeitis ar ilga prognozė – tegul atsako Claude
        city_toks = [o for o, p in toks if p not in NOT_CITY and not p.isdigit()]
        if len(city_toks) > 2 or any(not o[:1].isupper() for o in city_toks):
            return None  # nežinomi žodžiai, ne miesto pavadinimas – tegul supranta Claude
        city = " ".join(city_toks).strip(" ,.?")
        return "weather", {"city": city, "day": day}


def _parse_hhmm(value: str) -> dtime | None:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", value or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return dtime(int(m.group(1)), int(m.group(2)))
