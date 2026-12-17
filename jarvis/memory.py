"""Jarvio atmintis: ką jis žino apie vartotoją (pageidavimai) ir paskutinis pokalbis.

Saugoma `data/memory.json` (ne GitHub'e). Faktai lieka visam laikui, kol vartotojas nepaprašo pamiršti.
Kiekvienas faktas turi rūšį: žmonės („Mama vardu Rasa“), įpročiai („Vakarais žiūri Žalgirio rungtynes“),
pomėgiai („Mėgsta Imagine Dragons“) ar kita. Rūšį nurodo Claude arba ji atspėjama pagal žodžius, todėl Jarvis
gali atsakyti „ką žinai apie mano šeimą“, o iniciatyva (initiative.py) žino, kas vartotojui aktualu.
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

# Fakto rūšys ir jų pavadinimai (balsu ir Claude'ui)
KINDS = {"person": "Žmonės", "habit": "Įpročiai", "like": "Pomėgiai", "other": "Kita"}
KIND_ASK = {"person": "apie tavo žmones", "habit": "apie tavo įpročius", "like": "apie tavo pomėgius",
            "other": "daugiau"}
PERSON_STEMS = ("mama", "mamos", "mamai", "motin", "tetis", "tecio", "teti", "tevas", "tevo", "tevai", "brol",
                "sese", "seser", "sesuo", "zmon", "vyras", "vyro", "sunus", "sunau", "dukr", "draug", "koleg",
                "senel", "mociut", "babyt", "dieduk", "gimin", "vaikas", "vaikai", "vaiku", "partner", "mergin",
                "vaikin", "kaimyn", "bosas", "boso", "vadov", "uosv", "anyt", "teta", "tetos", "dede", "dedes",
                "pusbrol", "pusseser", "krikstat", "katinas", "suniuk")
PERSON_WORDS = ("vardu", "vardas", "gimtadien", "gimes", "gimusi")
HABIT_STEMS = ("vakarais", "rytais", "kasdien", "kiekvien", "paprastai", "daznai", "savaitgal", "darbo dienom",
               "iprastai", "visada", "kas vakar", "kas ryt", "naktimis", "pietum", "kas savait", "pirmadien",
               "antradien", "treciadien", "ketvirtadien", "penktadien", "sestadien", "sekmadien", "keliasi",
               "eina miegot", "sportuoja", "treniruo")
LIKE_STEMS = ("megst", "patinka", "nemeg", "ziuri", "klauso", "sirgal", "palaiko", "domisi", "myli", "aistr",
              "zaidzia", "skaito", "fanas", "fane", "megiam")


def classify(fact: str) -> str:
    """Atspėja fakto rūšį pagal žodžius (kai Claude jos nenurodė)."""
    words = [plain(w) for w in fact.split()]
    words = [w for w in words if w]
    p = " ".join(words)
    if any(w.startswith(PERSON_STEMS) for w in words) or any(x in p for x in PERSON_WORDS):
        return "person"
    if any(x in p for x in HABIT_STEMS):
        return "habit"
    if any(w.startswith(LIKE_STEMS) for w in words):
        return "like"
    return "other"


class Memory:
    def __init__(self, path: Path, clock=time.time):
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        self.facts: list[str] = []
        self.kinds: dict[str, str] = {}  # plain(faktas) -> rūšis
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
        kinds = data.get("kinds") if isinstance(data.get("kinds"), dict) else {}
        self.kinds = {plain(f): (kinds.get(plain(f)) if kinds.get(plain(f)) in KINDS else classify(f))
                      for f in self.facts}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"facts": self.facts, "kinds": self.kinds, "turns": self.turns}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    # ---- faktai ----
    def remember(self, fact: str, kind: str = "") -> str:
        fact = " ".join(fact.split()).strip(" .")[:MAX_FACT_CHARS]
        if not fact:
            raise ToolError("Nepasakei, ką įsiminti.")
        fact = fact[0].upper() + fact[1:]
        kind = kind if kind in KINDS else classify(fact)
        with self._lock:
            if plain(fact) not in {plain(f) for f in self.facts}:
                self.facts.append(fact)
                self.facts = self.facts[-MAX_FACTS:]
            self.kinds[plain(fact)] = kind
            self._prune_kinds()
            self._save()
        return "Gerai, įsiminiau."

    def _prune_kinds(self) -> None:
        keep = {plain(f) for f in self.facts}
        self.kinds = {k: v for k, v in self.kinds.items() if k in keep}

    def kind_of(self, fact: str) -> str:
        return self.kinds.get(plain(fact)) or classify(fact)

    def facts_of(self, *kinds: str) -> list[str]:
        with self._lock:
            return [f for f in self.facts if self.kind_of(f) in kinds]

    def forget(self, fact: str, everything: bool = False) -> str:
        with self._lock:
            if everything:
                count = len(self.facts)
                self.facts = []
                self.kinds = {}
                self._save()
                return "Pamiršau viską, ką žinojau apie tave." if count else "Nieko ir nežinojau."
            gone = self._matching(fact)
            if not gone:
                return "Tokio dalyko neprisimenu."
            self.facts = [f for f in self.facts if f not in gone]
            self._prune_kinds()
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
                    self._prune_kinds()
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

    def summary(self, about: str = "all") -> str:
        if about in KINDS:
            facts = self.facts_of(about)
            if not facts:
                return f"Kol kas nieko neįsiminiau {KIND_ASK[about]}. Sakyk „Jarvis, prisimink, kad …“."
            return "Prisimenu: " + "; ".join(f.rstrip(".") for f in facts[-10:]) + "."
        with self._lock:
            facts = list(self.facts)
        if not facts:
            return "Kol kas apie tave nieko neįsiminiau. Sakyk „Jarvis, prisimink, kad …“."
        return "Prisimenu: " + "; ".join(f.rstrip(".") for f in facts[-10:]) + "."

    def grouped(self) -> dict[str, list[str]]:
        """Faktai pagal rūšį (telefonui ir HUD): {"person": [...], "habit": [...], ...}."""
        out: dict[str, list[str]] = {k: [] for k in KINDS}
        with self._lock:
            for f in self.facts:
                out[self.kind_of(f)].append(f)
        return out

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
        groups = [(KINDS[k], fs) for k, fs in self.grouped().items() if fs]
        if groups:
            lines = []
            for title, fs in groups:
                lines.append(f"{title}:")
                lines.extend(f"- {f}" for f in fs)
            parts.append("Ką žinai apie vartotoją (ilgalaikė atmintis):\n" + "\n".join(lines))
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
                 "Faktą rašyk trumpai, trečiuoju asmeniu, pvz. „Mėgsta Imagine Dragons“, „Mama vardu Rasa, "
                 "gimtadienis gegužės 3“, „Vakarais žiūri Žalgirio rungtynes“. Komandų laikų įsiminti nereikia: "
                 "pasikartojančius veiksmus Jarvis pastebi pats.",
                 {"fact": {"type": "string", "description": "Trumpas faktas lietuviškai"},
                  "kind": {"type": "string", "enum": [*KINDS, "auto"],
                           "description": "person – žmonės (šeima, draugai, vardai, gimtadieniai), habit – įpročiai "
                                          "(ką daro reguliariai), like – pomėgiai ir ką mėgsta, other – kita"}},
                 lambda a: self.remember(str(a.get("fact", "")), str(a.get("kind", "")))),
            tool("forget",
                 "Pamiršta įsimintą faktą apie vartotoją (arba visus, jei everything=true).",
                 {"fact": {"type": "string", "description": "Ką pamiršti (keli raktiniai žodžiai)"},
                  "everything": {"type": "boolean", "description": "true – pamiršti viską"}},
                 lambda a: self.forget(str(a.get("fact", "")), bool(a.get("everything")))),
        ]
