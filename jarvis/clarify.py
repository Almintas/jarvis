"""Kai Jarvis nėra tikras, ką vartotojas turėjo omeny, jis pasitikslina, užuot spėjęs.

Klausimų rūšys:
- vieta: „Paleisk Samoškos naujausią video“, kai televizorius įjungtas – „Kompiuteryje ar televizoriuje?“
  (atsakymas „televizoriuje“, „per kompiuterį“). Jei televizorius išjungtas arba vieta pasakyta – vykdoma iškart;
  jei televizorius naudotas per paskutines 15 min. – rodoma jame, neklausiant.
- patvirtinimas: kreivai išgirsta programa („paleisk Raidas Šedou“) – „Ar norėjai paleisti Raid?“; frazė, kuri
  anksčiau nepavyko ir buvo išmokta iš vakaro peržiūros – „Ar turėjai omeny „...“?“. Atsakymas „taip“ / „ne“.
- pasirinkimas: du panašūs pavadinimai – „Raid ar Rider?“; atsakoma vienu iš jų.

Atsakymo laukiama PENDING_S sekundžių; bet kokia kita komanda klausimą panaikina ir vykdoma kaip įprasta."""

from __future__ import annotations

import difflib
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .tv import _port_open, is_tv_word, plain

ASK = "Kompiuteryje ar televizoriuje?"
PENDING_S = 60.0  # tiek laiko laukiame atsakymo; vėliau klausimas pamirštamas
RECENT_TV_S = 15 * 60  # televizorius ką tik naudotas – video rodome jame, neklausdami „Kompiuteryje ar televizoriuje?“
MAX_ANSWER_WORDS = 5
PC_WORDS = ("kompiuter", "kompa", "kompe", "kompu", "pc", "ekran", "monitor", "cia")
YES = {"taip", "jo", "aha", "taigi", "teisingai", "tiksliai", "butent", "gerai", "yes", "ok", "okei", "ta", "tas",
       "zinoma", "vykdyk", "pirmyn", "darom", "darykim", "teip", "tep"}
NO = {"ne", "nereikia", "nieko", "atsaukti", "atsauk", "no", "nea", "neee", "nenorejau", "kita", "kitka"}
NOT_NOW = "Gerai, nedarau. Pasakyk kitais žodžiais."
# Vaizdo įrašai: tik juos galima rodyti ir kompiuteryje, ir televizoriuje
VIDEO_TOOLS = {"youtube_play"}

Found = tuple[str, dict[str, Any]]


@dataclass
class Question:
    kind: str  # "place", "confirm" arba "choice"
    original: str  # ką vartotojas pasakė
    found: Found | None  # ką vykdyti („place“ – kompiuteryje, „confirm“ – patvirtinus)
    at: float
    choices: dict[str, Found] = field(default_factory=dict)  # „choice“: pavadinimas -> veiksmas
    on_answer: Callable[[bool], None] | None = None  # „confirm“: pranešti, ką atsakė (išmoktoms frazėms)


@dataclass
class Answer:
    kind: str
    original: str
    found: Found | None = None  # ką vykdyti; None – atsakė „ne“
    place: str | None = None


def _youtube(found: Found) -> bool:
    name, args = found
    if name in VIDEO_TOOLS:
        return True
    if name == "web_search" and args.get("engine") == "youtube":
        return True
    return name == "open_website" and str(args.get("target", "")).lower() == "youtube"


def place_of(text: str) -> str | None:
    """„tv“, jei paminėtas televizorius, „pc“ – jei kompiuteris, kitaip None."""
    words = [plain(w) for w in text.split()]
    if any(is_tv_word(w) or w in ("tv", "lg") for w in words):
        return "tv"
    if any(w.startswith(PC_WORDS) for w in words if w):
        return "pc"
    return None


def yes_no(text: str) -> bool | None:
    """True – „taip“, False – „ne“, None – nei tas, nei tas (nauja komanda)."""
    words = [plain(w) for w in text.split()]
    words = [w for w in words if w and w not in ("jarvis", "jarvi", "pone", "prasau")]
    if not words or len(words) > 3:
        return None
    if words[0] in NO:
        return False
    if words[0] in YES:
        return True
    return None


class Clarifier:
    def __init__(self, tv=None, is_on: Callable[[], bool] | None = None, clock: Callable[[], float] = time.monotonic):
        self.tv = tv
        self._is_on = is_on or self._tv_on
        self.clock = clock
        self.pending: Question | None = None
        self.last_tv = 0.0  # kada paskutinį kartą komanda buvo televizoriui

    def used(self, place: str) -> None:
        """Komanda įvykdyta televizoriuje („tv“) arba vartotojas pasirinko kompiuterį („pc“)."""
        self.last_tv = self.clock() if place == "tv" else 0.0

    def tv_recent(self) -> bool:
        """Televizorius naudotas per paskutines 15 min. (įjungtas, YouTube jame, atsakyta „televizoriuje“)."""
        return bool(self.last_tv) and self.clock() - self.last_tv < RECENT_TV_S

    def _tv_on(self) -> bool:
        ip = getattr(self.tv, "ip", "") if self.tv is not None else ""
        # trumpas laukimas: įjungtas televizorius vietiniame tinkle atsako iškart, išjungtas – ne
        return bool(ip) and any(_port_open(ip, p, timeout=0.3) for p in (3001, 3000))

    def needs(self, text: str, found: Found | None) -> bool:
        """Ar prieš vykdant reikia paklausti, kur rodyti."""
        if self.tv is None and self._is_on == self._tv_on:
            return False
        if not found or not _youtube(found) or place_of(text):
            return False
        try:
            return self._is_on()
        except Exception:  # patikrinimas niekada neturi sugadinti komandos
            return False

    def ask(self, text: str, found: Found) -> str:
        self.pending = Question("place", text, found, self.clock())
        return ASK

    def confirm(self, text: str, found: Found, question: str,
                on_answer: Callable[[bool], None] | None = None) -> str:
        self.pending = Question("confirm", text, found, self.clock(), on_answer=on_answer)
        return question

    def choose(self, text: str, choices: dict[str, Found]) -> str:
        self.pending = Question("choice", text, None, self.clock(), choices=dict(choices))
        names = list(choices)
        return (", ".join(names[:-1]) + " ar " + names[-1] + "?") if len(names) > 1 else f"{names[0]}?"

    def answer(self, text: str) -> Answer | None:
        """Atsakymas į paskutinį klausimą arba None (klausimo nebuvo, jis paseno, ar pasakyta kita komanda –
        tada klausimas panaikinamas)."""
        q = self.pending
        if q is None:
            return None
        self.pending = None
        if self.clock() - q.at > PENDING_S or len(text.split()) > MAX_ANSWER_WORDS:
            return None
        if q.kind == "place":
            place = place_of(text)
            return Answer("place", q.original, q.found, place) if place else None
        if q.kind == "confirm":
            yes = yes_no(text)
            if yes is None:
                return None
            if q.on_answer is not None:
                try:
                    q.on_answer(yes)
                except Exception:  # mokymasis neturi sugadinti atsakymo
                    pass
            return Answer("confirm", q.original, q.found if yes else None)
        words = [plain(w) for w in text.split()]
        if yes_no(text) is False:
            return Answer("choice", q.original, None)
        by_plain = {plain(name): name for name in q.choices}
        for word in ["".join(words), *words]:
            hit = difflib.get_close_matches(word, list(by_plain), n=1, cutoff=0.7)
            if hit:
                return Answer("choice", q.original, q.choices[by_plain[hit[0]]])
        return None
