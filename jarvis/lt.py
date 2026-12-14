"""Lietuvių kalbos pagalbininkai: žodžių normalizavimas, skaičiai žodžiais ir linksniai po skaičių."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

WEEKDAYS = ("pirmadienis", "antradienis", "trečiadienis", "ketvirtadienis", "penktadienis", "šeštadienis", "sekmadienis")
MONTHS_GEN = ("sausio", "vasario", "kovo", "balandžio", "gegužės", "birželio", "liepos", "rugpjūčio",
              "rugsėjo", "spalio", "lapkričio", "gruodžio")


def plain(word: str) -> str:
    """Mažosios raidės, be lietuviškų ženklų ir skyrybos: „Minučių,“ -> „minuciu“."""
    word = unicodedata.normalize("NFKD", word.lower())
    return "".join(c for c in word if c.isalnum() and not unicodedata.combining(c))


def tokens(text: str) -> list[tuple[str, str]]:
    """Frazė -> [(originalus žodis, normalizuotas žodis)]. „18:30“ -> 18 30, „20min“ -> 20 min."""
    text = re.sub(r"(\d)[:.](\d\d)\b", r"\1 \2", text)
    text = re.sub(r"(\d)([^\W\d_])", r"\1 \2", text)
    out = []
    for word in text.split():
        p = plain(word)
        if p:
            out.append((word.strip(" ,.!?;:–-„“\"'()"), p))
    return out


def plural(n: int, one: str, few: str, many: str) -> str:
    """1 minutė, 2 minutės, 10 minučių, 21 minutė."""
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 9 and not 12 <= n % 100 <= 19:
        return few
    return many


def gen(n: int, one: str, many: str) -> str:
    """Kilmininkas po „po“: po 1 minutės, po 5 minučių."""
    return one if n % 10 == 1 and n % 100 != 11 else many


def duration_after(seconds: int) -> str:
    """„po 20 minučių“, „po 1 valandos ir 30 minučių“, „po 45 sekundžių“."""
    seconds = max(int(round(seconds)), 1)
    if seconds < 60:
        return f"po {seconds} {gen(seconds, 'sekundės', 'sekundžių')}"
    secs = seconds % 60 if seconds < 300 else 0  # „po 1 minutės ir 30 sekundžių“
    minutes = seconds // 60 if secs else round(seconds / 60)
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} {gen(hours, 'valandos', 'valandų')}")
    if minutes:
        parts.append(f"{minutes} {gen(minutes, 'minutės', 'minučių')}")
    if secs:
        parts.append(f"{secs} {gen(secs, 'sekundės', 'sekundžių')}")
    return "po " + " ir ".join(parts)


def duration_label(seconds: int) -> str:
    """Laikmačio pavadinimas: „5 minučių“, „1 valandos“ (kilmininkas)."""
    return duration_after(seconds)[3:]


def clock(dt: datetime) -> str:
    return f"{dt.hour}:{dt.minute:02d}"


def date_phrase(dt: datetime) -> str:
    """„pirmadienis, gruodžio 14 diena“."""
    return f"{WEEKDAYS[dt.weekday()]}, {MONTHS_GEN[dt.month - 1]} {dt.day} diena"


def degrees(t: float) -> str:
    """-3.4 -> „minus 3 laipsniai“, 0 -> „0 laipsnių“."""
    n = int(round(t))
    sign = "minus " if n < 0 else ""
    return f"{sign}{abs(n)} {plural(n, 'laipsnis', 'laipsniai', 'laipsnių')}"


def temp(t: float) -> str:
    n = int(round(t))
    return f"minus {abs(n)}" if n < 0 else str(n)


# Skaičiai žodžiais (be diakritikų). Ilgesni kamienai tikrinami pirmiau („penkiolika“ prieš „penki“).
_NUM_STEMS = (
    ("vienuolik", 11), ("dvylik", 12), ("trylik", 13), ("keturiolik", 14), ("penkiolik", 15),
    ("sesiolik", 16), ("septyniolik", 17), ("astuoniolik", 18), ("devyniolik", 19),
    ("dvidesimt", 20), ("trisdesimt", 30), ("keturiasdesimt", 40), ("penkiasdesimt", 50),
    ("sesiasdesimt", 60), ("dvidesimc", 20), ("trisdesimc", 30), ("desimt", 10), ("desimc", 10),
    ("vien", 1), ("ketur", 4), ("penk", 5), ("sesi", 6), ("ses", 6), ("septyn", 7), ("astuon", 8), ("devyn", 9),
)
_TWO = {"du", "dvi", "dvieju", "dviem", "dvejas", "dvejoms"}
_THREE = {"trys", "tris", "triju", "trims", "trejas"}
_SPECIAL = {"pusvalandzio": 30 * 60, "pusvalandi": 30 * 60, "pusvalandis": 30 * 60}


def word_number(word: str) -> int | None:
    """„20“, „dvidesimt“, „penkias“ -> skaičius (tik vienas žodis)."""
    if word.isdigit():
        return int(word)
    if word in _TWO:
        return 2
    if word in _THREE:
        return 3
    for stem, value in _NUM_STEMS:
        if word.startswith(stem) and len(word) <= len(stem) + 5:
            return value
    return None


def read_number(words: list[str], i: int) -> tuple[int, int] | None:
    """Skaičius nuo i-tojo žodžio: (reikšmė, kiek žodžių). „dvidesimt penkias“ -> (25, 2)."""
    if i >= len(words):
        return None
    value = word_number(words[i])
    if value is None:
        return None
    if value in (20, 30, 40, 50, 60) and not words[i].isdigit() and i + 1 < len(words):
        unit = word_number(words[i + 1])
        if unit is not None and 1 <= unit <= 9 and not words[i + 1].isdigit():
            return value + unit, 2
    return value, 1


def locative(city: str) -> str:
    """Vilnius -> Vilniuje, Kaunas -> Kaune, Klaipėda -> Klaipėdoje, Šiauliai -> Šiauliuose."""
    for end, repl in (("ius", "iuje"), ("us", "uje"), ("as", "e"), ("ys", "yje"), ("is", "yje"),
                      ("iai", "iuose"), ("ai", "uose"), ("ė", "ėje"), ("a", "oje")):
        if city.endswith(end):
            return city[: -len(end)] + repl
    return city


def nominatives(word: str) -> list[str]:
    """Spėjami vardininkai iš vietininko: Kaune -> [Kaunas, ...], Vilniuje -> [Vilnius], Londone -> [Londonas, London]."""
    out = []
    for end, repls in (("iuose", ("iai",)), ("uose", ("ai",)), ("iuje", ("ius",)), ("uje", ("us",)),
                       ("ėje", ("ė",)), ("oje", ("a",)), ("yje", ("ys", "is")), ("e", ("as", "is", ""))):
        if word.endswith(end):
            out.extend(word[: -len(end)] + r for r in repls)
            break
    out.append(word)
    return [w for i, w in enumerate(out) if w and w not in out[:i]]
