"""Priminimai iš užrašų: jei užraše yra data, Jarvis pasiūlo priminimą.

„Užsirašyk, kad rytoj 18 val. susitikimas su Tomu“ -> „Užsirašiau. Priminti rytoj 17:00?“ Po „taip“ priminimas
nustatomas. Užrašams, kurie atsirado ne balsu (telefone, debesyje) arba dar prieš šią funkciją, tą patį pasiūlo
iniciatyva (initiative.py) atskiru pranešimu su mygtukais „Taip“ ir „Ne“.

Čia tik skaičiavimas: kokia data užraše, kada priminti ir ką sakyti.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .lt import MONTHS_GEN, clock, plain, read_number, tokens
from .notes import _stem_match
from .reminders import DAY_WORDS, MAX_DELAY, Reminder, _duration, _time_of_day

MONTHS = {plain(m): i for i, m in enumerate(MONTHS_GEN, 1)}
WEEKDAYS = {"pirmadieni": 0, "antradieni": 1, "treciadieni": 2, "ketvirtadieni": 3, "penktadieni": 4,
            "sestadieni": 5, "sekmadieni": 6}
DAY_MARKS = {"d", "diena", "dienai"}  # „23 d.“, „23 dieną“ (ne „23 dienos“ – tai gali būti trukmė)
NOT_A_DATE_BEFORE = {"liko", "per", "uz", "kas", "dar"}  # „liko 1 diena“
# Po valandos be „val.“: „rytoj 9 pas gydytoją“ – laikas, o „rytoj 3 kiaušiniai“ – ne
AFTER_BARE_HOUR = {"pas", "i", "su", "prie", "del", "is"}
# Į renginį reikia nuvykti, todėl primenama prieš valandą; darbą („paskambinti“) – tuo pačiu laiku
EVENT_STEMS = ("rungtyn", "varzyb", "susitik", "susirink", "vizit", "gydytoj", "odontolog", "dantist", "skryd",
               "traukin", "autobus", "koncert", "spektakl", "egzamin", "paskait", "renginys", "vestuv", "vakarel",
               "gimtadien", "treniruot", "interviu", "pokalb", "repetici", "eina", "einu", "eisi", "vaziuo", "vyksi",
               "vykst", "skrend", "pas")
LEAD = timedelta(hours=1)
SHORT_LEAD = timedelta(minutes=15)
DEFAULT_HOUR = 9
LAST_HOUR = 22  # šiandienos užrašui be laiko vėliau nebesiūlome


@dataclass
class NoteDate:
    day: date
    hour: int | None  # None – laikas nepasakytas
    minute: int
    message: str  # užrašas be datos: „einame į Žalgirio rungtynes su Valencija“
    exact: datetime | None = None  # „po 2 valandų“


@dataclass
class Plan:
    at: datetime
    message: str


def _next_date(base: date, month: int, day: int) -> date | None:
    for year in (base.year, base.year + 1):
        try:
            found = date(year, month, day)
        except ValueError:
            continue
        if found >= base:
            return found
    return None


def _next_day_of_month(base: date, day: int) -> date | None:
    for step in range(3):
        month = base.month - 1 + step
        try:
            found = date(base.year + month // 12, month % 12 + 1, day)
        except ValueError:
            continue
        if found >= base:
            return found
    return None


def _find_day(words: list[str], base: date) -> tuple[date, int, int] | None:
    """(diena, nuo kurio žodžio, iki kurio) – pirma užraše paminėta data."""
    def number(i: int) -> int | None:
        return int(words[i]) if 0 <= i < len(words) and words[i].isdigit() else None

    for i, w in enumerate(words):
        if w in DAY_WORDS:
            return base + timedelta(days=DAY_WORDS[w]), i, i + 1
        if len(w) == 8 and w.isdigit():  # „2026-12-23“ (plain pašalina brūkšnelius)
            try:
                return datetime.strptime(w, "%Y%m%d").date(), i, i + 1
            except ValueError:
                continue
        if w in MONTHS:
            num = read_number(words, i + 1)
            if num is None or not 1 <= num[0] <= 31:
                continue
            end = i + 1 + num[1]
            end += end < len(words) and words[end] in DAY_MARKS
            start = i
            year = number(i - 2) if i >= 2 and words[i - 1] in ("m", "metu") else number(i - 1)
            if year is not None and 2000 <= year <= 2100:
                start = i - 2 if words[i - 1] in ("m", "metu") else i - 1
                try:
                    return date(year, MONTHS[w], num[0]), start, end
                except ValueError:
                    continue
            day = _next_date(base, MONTHS[w], num[0])
            if day is not None:
                return day, start, end
        if w in WEEKDAYS:
            ahead = (WEEKDAYS[w] - base.weekday()) % 7 or 7
            start = i
            if i and words[i - 1] in ("kita", "si"):
                start = i - 1
                if words[i - 1] == "kita":  # kitos savaitės diena
                    ahead = 7 - base.weekday() + WEEKDAYS[w]
            return base + timedelta(days=ahead), start, i + 1
        if w == "po" and i + 1 < len(words):
            if words[i + 1] == "savaites":
                return base + timedelta(days=7), i, i + 2
            num = read_number(words, i + 1)
            if num and i + 1 + num[1] < len(words):
                unit = words[i + 1 + num[1]]
                days = 1 if unit.startswith("dien") else 7 if unit.startswith("savai") else 0
                if days and num[0] <= 366:
                    return base + timedelta(days=days * num[0]), i, i + 2 + num[1]
        num = number(i)
        if num is not None and 1 <= num <= 31 and i + 1 < len(words) and words[i + 1] in DAY_MARKS \
                and not (i and words[i - 1] in NOT_A_DATE_BEFORE):
            day = _next_day_of_month(base, num)
            if day is not None:
                return day, i, i + 2
    return None


def _find_time(words: list[str], base: datetime) -> tuple[int, int] | None:
    for i, w in enumerate(words):
        if w in DAY_WORDS:
            continue
        num = read_number(words, i)
        found = _time_of_day(words, i, base)
        if found is not None:
            hour, minute, used = found[0].hour, found[0].minute, words[i:i + found[1]]
            if num and 1 <= num[0] <= 6 and used[-1].startswith("val"):
                hour = num[0] + 12  # „3 val. susitikimas“ – popiet
            return hour, minute
        if num and i and words[i - 1] == "|" and 0 < num[0] < 24:
            after = words[i + num[1]] if i + num[1] < len(words) else ""
            if not after or after in AFTER_BARE_HOUR:
                return num[0], 0
    return None


def note_date(text: str, created: datetime) -> NoteDate | None:
    """Data užraše. created – kada užrašyta: nuo tada skaičiuojama „rytoj“, „penktadienį“, „23 dieną“."""
    raw = text.split()
    toks = [(i, p) for i, word in enumerate(raw) for _, p in tokens(word)]
    words = [p for _, p in toks]
    exact = None
    for i, w in enumerate(words):
        length = _duration(words, i + 1) if w == "po" else None
        if length:
            exact = created + timedelta(seconds=length[0])
            found = exact.date(), i, i + 1 + length[1]
            break
    else:
        hit = _find_day(words, created.date())
        if hit is None:
            return None
        found = hit
    day, start, end = found
    gone = {i for i, _ in toks[start:end]}
    message = " ".join(w for i, w in enumerate(raw) if i not in gone).strip(" ,.;:–—-")
    # „|“ vietoj datos, kad „gruodžio 23, 19 val.“ skaičiai nesusiliptų
    time = None if exact else _find_time(words[:start] + ["|"] + words[end:], created)
    return NoteDate(day, time[0] if time else None, time[1] if time else 0, message or text.strip(), exact)


def _is_event(message: str) -> bool:
    return any(p.startswith(s) if s != "pas" else p == s for _, p in tokens(message) for s in EVENT_STEMS)


def plan(text: str, created: datetime, now: datetime) -> Plan | None:
    """Kada priminti apie užrašą. None – datos nėra, ji praėjo arba dar per toli (> 60 dienų)."""
    found = note_date(text, created)
    if found is None:
        return None
    if found.exact is not None:
        at = found.exact.replace(microsecond=0)
    elif found.hour is not None:
        when = datetime(found.day.year, found.day.month, found.day.day, found.hour, found.minute).astimezone()
        at = when
        if _is_event(found.message):
            at = next((when - lead for lead in (LEAD, SHORT_LEAD) if when - lead > now), when)
    else:
        at = datetime(found.day.year, found.day.month, found.day.day, DEFAULT_HOUR).astimezone()
        if found.day == now.date() and at <= now:
            # Šiandien be laiko: artimiausia pilna valanda, bet ne anksčiau nei po pusvalandžio
            at = (now + timedelta(minutes=89)).replace(minute=0, second=0, microsecond=0)
            if at.date() != now.date() or at.hour > LAST_HOUR:
                return None
    if not now < at <= now + MAX_DELAY:
        return None
    return Plan(at, found.message)


def too_early(text: str, created: datetime, now: datetime) -> bool:
    """Data dar toliau nei leidžia priminimai: pasiūlysime, kai priartės."""
    found = note_date(text, created)
    return found is not None and found.day > (now + MAX_DELAY).date() - timedelta(days=1)


def when_text(at: datetime, now: datetime) -> str:
    days = (at.date() - now.date()).days
    day = {0: "šiandien", 1: "rytoj", 2: "poryt"}.get(days, f"{MONTHS_GEN[at.month - 1]} {at.day} d.")
    return f"{day} {clock(at)}"


def already_set(p: Plan, reminders: list[Reminder]) -> bool:
    """Ar tai dienai jau yra priminimas apie tą patį (pvz. jį ką tik nustatė Claude)."""
    mine = [w for _, w in tokens(p.message) if len(w) > 3]
    for r in reminders:
        theirs = [w for _, w in tokens(r.message) if len(w) > 3]
        if r.due_dt.astimezone().date() != p.at.date() or not theirs or not mine:
            continue
        same = sum(any(_stem_match(a, b) for b in mine) for a in theirs)
        if same * 2 >= min(len(theirs), len(mine)):
            return True
    return False
