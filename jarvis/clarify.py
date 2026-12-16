"""Kai komanda dviprasmiška, Jarvis pasitikslina, užuot spėjęs.

„Paleisk Samoškos naujausią video“, kai televizorius įjungtas: neaišku, kur rodyti. Jarvis klausia
„Kompiuteryje ar televizoriuje?“ ir laukia atsakymo („televizoriuje“, „per kompiuterį“). Jei televizorius
išjungtas arba komandoje jau pasakyta vieta – vykdoma iškart, kaip anksčiau."""

from __future__ import annotations

import time
from typing import Any, Callable

from .tv import _port_open, is_tv_word, plain

ASK = "Kompiuteryje ar televizoriuje?"
PENDING_S = 60.0  # tiek laiko laukiame atsakymo; vėliau klausimas pamirštamas
PC_WORDS = ("kompiuter", "kompa", "kompe", "kompu", "pc", "ekran", "monitor", "cia")
# Vaizdo įrašai: tik juos galima rodyti ir kompiuteryje, ir televizoriuje
VIDEO_TOOLS = {"youtube_play"}


def _youtube(found: tuple[str, dict[str, Any]]) -> bool:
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


class Clarifier:
    def __init__(self, tv, is_on: Callable[[], bool] | None = None, clock: Callable[[], float] = time.monotonic):
        self.tv = tv
        self._is_on = is_on or self._tv_on
        self.clock = clock
        self.pending: tuple[str, tuple[str, dict[str, Any]], float] | None = None

    def _tv_on(self) -> bool:
        ip = getattr(self.tv, "ip", "")
        # trumpas laukimas: įjungtas televizorius vietiniame tinkle atsako iškart, išjungtas – ne
        return bool(ip) and any(_port_open(ip, p, timeout=0.3) for p in (3001, 3000))

    def needs(self, text: str, found: tuple[str, dict[str, Any]] | None) -> bool:
        """Ar prieš vykdant reikia paklausti, kur rodyti."""
        if not found or not _youtube(found) or place_of(text):
            return False
        try:
            return self._is_on()
        except Exception:  # patikrinimas niekada neturi sugadinti komandos
            return False

    def ask(self, text: str, found: tuple[str, dict[str, Any]]) -> str:
        self.pending = (text, found, self.clock())
        return ASK

    def answer(self, text: str) -> tuple[str, str, tuple[str, dict[str, Any]]] | None:
        """Atsakymas į klausimą: (vieta, pradinė komanda, kompiuterio komanda) arba None. Bet kokia kita
        komanda klausimą panaikina."""
        if self.pending is None:
            return None
        original, found, at = self.pending
        self.pending = None
        if self.clock() - at > PENDING_S or len(text.split()) > 5:
            return None
        place = place_of(text)
        return (place, original, found) if place else None
