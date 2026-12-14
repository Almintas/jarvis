"""Patvirtinimai pavojingiems veiksmams: failo ištrynimas, priverstinis programos uždarymas ir pan.

Įrankis, norintis atlikti nebeatšaukiamą veiksmą, kviečia Confirmations.ask(): veiksmas neatliekamas, o
Jarvis paklausia „Ar tikrai ...? Pasakyk „taip“.“. Vartotojui atsakius „taip“ per CONFIRM_WINDOW_S sekundžių,
veiksmas įvykdomas (greita komanda be AI arba Claude per confirm_action). „Ne“ arba tyla – veiksmas pamirštamas.
"""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable

from .base import Tool, ToolError, tool

CONFIRM_WINDOW_S = 60.0
YES = {"taip", "jo", "aha", "yes", "patvirtinu", "tikrai", "taip tikrai", "taip istrink", "taip uzdaryk",
       "istrink", "gerai", "daryk", "vykdyk", "taip daryk", "taip vykdyk", "galima", "pirmyn"}
NO = {"ne", "no", "nereikia", "atsauk", "nedaryk", "nevykdyk", "ne nereikia", "palik", "neistrink", "stop"}
_FILLER = {"jarvis", "jarvi", "prasau", "nu", "na", "tai"}


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(w for w in re.sub(r"[^a-z0-9]+", " ", text).split() if w not in _FILLER)


@dataclass
class Pending:
    question: str
    run: Callable[[], str]
    asked_at: float


class Confirmations:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self.pending: Pending | None = None

    def ask(self, what: str, run: Callable[[], str]) -> str:
        """Įsimena veiksmą ir grąžina klausimą vartotojui. Veiksmas atliekamas tik po confirm()."""
        self.pending = Pending(what, run, self._clock())
        return f"Ar tikrai {what}? Pasakyk „taip“ arba „ne“."

    def active(self) -> Pending | None:
        if self.pending and self._clock() - self.pending.asked_at > CONFIRM_WINDOW_S:
            self.pending = None
        return self.pending

    def confirm(self) -> str:
        pending = self.active()
        if pending is None:
            raise ToolError("Nėra ko patvirtinti.")
        self.pending = None
        return pending.run()

    def cancel(self) -> str:
        had = self.active() is not None
        self.pending = None
        return "Gerai, nieko nedarau." if had else "Nėra ko atšaukti."

    # ---------- greita komanda be AI: „taip“ / „ne“ ----------

    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        if self.active() is None:
            return None
        phrase = _norm(text)
        if phrase in YES:
            return "confirm_action", {"action": "confirm"}
        if phrase in NO:
            return "confirm_action", {"action": "cancel"}
        return None

    def tool(self) -> Tool:
        return tool(
            "confirm_action",
            "Patvirtina (confirm) arba atšaukia (cancel) veiksmą, dėl kurio Jarvis ką tik paklausė „Ar tikrai?“ "
            "(failo ištrynimas, priverstinis programos uždarymas). confirm kviesk TIK kai vartotojas aiškiai "
            "atsakė „taip“ į tą klausimą.",
            {"action": {"type": "string", "enum": ["confirm", "cancel"]}},
            lambda a: self.confirm() if a.get("action") == "confirm" else self.cancel(),
        )
