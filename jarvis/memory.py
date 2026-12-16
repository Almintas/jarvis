"""Jarvio atmintis: ką jis žino apie vartotoją (pageidavimai) ir paskutinis pokalbis.

Saugoma `data/memory.json` (ne GitHub'e). Faktai lieka visam laikui, kol vartotojas nepaprašo pamiršti.
Pokalbis – paskutiniai keli klausimai ir atsakymai; senesni nei pusvalandis Claude'ui nerodomi,
kad sena tema neklaidintų naujo klausimo.
"""

from __future__ import annotations

import difflib
import json
import threading
import time
from pathlib import Path

from .lt import plain
from .tools.base import Tool, ToolError, tool

MAX_FACTS = 100
MAX_TURNS = 8
TURN_TTL_S = 30 * 60
MAX_FACT_CHARS = 300


class Memory:
    def __init__(self, path: Path, clock=time.time):
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        self.facts: list[str] = []
        self.turns: list[dict] = []
        self._load()

    # ---- failas ----
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.facts = [str(f) for f in data.get("facts", []) if str(f).strip()][:MAX_FACTS]
        self.turns = [t for t in data.get("turns", []) if isinstance(t, dict)][-MAX_TURNS:]

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"facts": self.facts, "turns": self.turns}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    # ---- faktai ----
    def remember(self, fact: str) -> str:
        fact = " ".join(fact.split()).strip(" .")[:MAX_FACT_CHARS]
        if not fact:
            raise ToolError("Nepasakei, ką įsiminti.")
        fact = fact[0].upper() + fact[1:]
        with self._lock:
            if plain(fact) not in {plain(f) for f in self.facts}:
                self.facts.append(fact)
                self.facts = self.facts[-MAX_FACTS:]
                self._save()
        return "Gerai, įsiminiau."

    def forget(self, fact: str, everything: bool = False) -> str:
        with self._lock:
            if everything:
                count = len(self.facts)
                self.facts = []
                self._save()
                return "Pamiršau viską, ką žinojau apie tave." if count else "Nieko ir nežinojau."
            gone = self._matching(fact)
            if not gone:
                return "Tokio dalyko neprisimenu."
            self.facts = [f for f in self.facts if f not in gone]
            self._save()
        return "Gerai, pamiršau."

    def all_facts(self) -> list[str]:
        with self._lock:
            return list(self.facts)

    def sync(self, add: list[str], forget: list[str]) -> list[str]:
        """Telefono be kompiuterio padaryti pakeitimai: įsiminti faktai ir tiksliai įvardinti pamiršti."""
        for fact in add:
            if str(fact).strip():
                self.remember(str(fact))
        gone = {plain(str(f)) for f in forget if str(f).strip()}
        if gone:
            with self._lock:
                left = [f for f in self.facts if plain(f) not in gone]
                if len(left) != len(self.facts):
                    self.facts = left
                    self._save()
        return self.all_facts()

    def _matching(self, query: str) -> list[str]:
        """Faktai, kuriuose yra bent pusė užklausos žodžių (ir kreivai atpažintų)."""
        words = {plain(w) for w in query.split() if len(plain(w)) > 2}
        if not words:
            return []
        out = []
        for f in self.facts:
            fw = [plain(w) for w in f.split()]
            hits = sum(1 for w in words if w in fw or difflib.get_close_matches(w, fw, n=1, cutoff=0.75))
            if hits >= max(1, (len(words) + 1) // 2):
                out.append(f)
        return out

    def summary(self) -> str:
        with self._lock:
            facts = list(self.facts)
        if not facts:
            return "Kol kas apie tave nieko neįsiminiau. Sakyk „Jarvis, prisimink, kad …“."
        return "Prisimenu: " + "; ".join(f.rstrip(".") for f in facts[-10:]) + "."

    # ---- pokalbis ----
    def add_turn(self, user: str, reply: str) -> None:
        with self._lock:
            self.turns.append({"at": self.clock(), "user": user[:500], "jarvis": reply[:500]})
            self.turns = self.turns[-MAX_TURNS:]
            self._save()

    def recent_turns(self) -> list[dict]:
        now = self.clock()
        with self._lock:
            return [t for t in self.turns if now - float(t.get("at", 0)) <= TURN_TTL_S]

    def context(self) -> str:
        """Tekstas Claude'o sistemos nurodymams."""
        parts = []
        with self._lock:
            facts = list(self.facts)
        if facts:
            parts.append("Ką žinai apie vartotoją (jo paties prašymu įsiminta):\n" + "\n".join(f"- {f}" for f in facts))
        turns = self.recent_turns()
        if turns:
            lines = [f"Vartotojas: {t['user']}\nJarvis: {t['jarvis']}" for t in turns]
            parts.append("Paskutinis pokalbis (seniausias pirmas), kad suprastum „jį“, „dar kartą“ ir pan.:\n"
                         + "\n".join(lines))
        return "\n\n".join(parts)

    def tools(self) -> list[Tool]:
        return [
            tool("remember",
                 "Įsimena faktą apie vartotoją visam laikui (pageidavimai, vardai, mėgstama muzika, įpročiai). "
                 "Naudok, kai vartotojas prašo įsiminti arba aiškiai pasako apie save tai, ką verta žinoti ateityje. "
                 "Faktą rašyk trumpai, trečiuoju asmeniu, pvz. „Mėgsta Imagine Dragons“.",
                 {"fact": {"type": "string", "description": "Trumpas faktas lietuviškai"}},
                 lambda a: self.remember(str(a.get("fact", "")))),
            tool("forget",
                 "Pamiršta įsimintą faktą apie vartotoją (arba visus, jei everything=true).",
                 {"fact": {"type": "string", "description": "Ką pamiršti (keli raktiniai žodžiai)"},
                  "everything": {"type": "boolean", "description": "true – pamiršti viską"}},
                 lambda a: self.forget(str(a.get("fact", "")), bool(a.get("everything")))),
        ]
