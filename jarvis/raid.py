"""Raid: Shadow Legends pagalbininkas.

- Kasdienių užduočių sąrašas (config/raid.json): „ką liko Raide?“, „padariau areną“, „klano bosas padarytas“.
  Atliktos užduotys saugomos data/raid.json ir kasdien nusinulina per Raid dienos atstatymą (reset_utc_hour).
- Priminimas: nustatytu laiku (remind_at), jei dar kas nors liko, Jarvis pasako, ką dar reikia padaryti.
- Įjungus žaidimų režimą Jarvis primena, kas šiandien dar liko.
- Patarimai apie herojus, artefaktus, renginius ir turnyrus – per Claude su paieška internete; Claude gauna
  vartotojo aprašymą iš raid.json („about“) ir šiandienos būseną.
"""

from __future__ import annotations

import difflib
import json
import threading
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .lt import tokens
from .reminders import Announcer
from .tools.base import Tool, ToolError, tool

STATUS_PHRASES = {
    "raid uzduotys", "raido uzduotys", "raid uzduotis", "ka liko raide", "ka liko raid", "kas liko raide",
    "kas liko raid", "ka dar liko raide", "ka dar reikia padaryti raide", "ka reikia padaryti raide",
    "raid sarasas", "raid kasdienes", "raid statusas", "ka liko padaryti raide", "ka siandien raide",
    "raid siandien", "ka dar turiu padaryti raide", "kokios raid uzduotys", "kas liko padaryti raide",
}
DONE_VERBS = {"padariau", "atlikau", "baigiau", "surinkau", "ivykdziau", "praejau", "sumusiau", "nugalejau",
              "uzbaigiau", "padarem", "atlikom", "padariau jau", "isnaudojau", "atsiemiau", "pasiemiau"}
DONE_WORDS = {"padaryta", "padarytas", "padarytos", "atlikta", "atliktas", "atliktos", "baigta", "baigtas",
              "baigtos", "surinkta", "surinktos", "done"}
UNDO_VERBS = {"nepadariau", "neatlikau", "nebaigiau", "atzymek"}
NOISE = {"raid", "raide", "raido", "jau", "siandien", "visa", "visus", "as", "mano", "su", "ir", "tai", "jarvis",
         "nu", "ok", "okei", "gerai", "zaidime", "zaidimo"}
ALL_WORDS = {"viska", "viskas", "visas", "visas uzduotis", "visas raid uzduotis", "visas kasdienes", "visa"}
FILLER = {"jarvis", "jarvi", "prasau", "pone", "nu", "ok", "okei", "gerai", "o", "a", "ar", "pasakyk", "sakyk"}


@dataclass(frozen=True)
class RaidTask:
    task_id: str
    name: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class RaidConfig:
    tasks: tuple[RaidTask, ...] = ()
    remind_at: dtime | None = None
    reset_utc_hour: int = 0
    about: str = ""


def load_raid_config(path: Path | None) -> RaidConfig:
    if path is None or not path.exists():
        return RaidConfig()
    data = json.loads(path.read_text(encoding="utf-8"))
    tasks = []
    for raw in data.get("tasks") or ():
        tid = str(raw.get("id") or "").strip()
        if not tid:
            raise ValueError("Raid: kiekviena užduotis turi turėti 'id'.")
        name = str(raw.get("name") or tid)
        aliases = tuple(plain_phrase(a) for a in (raw.get("aliases") or ()) if plain_phrase(a))
        tasks.append(RaidTask(tid, name, aliases + (plain_phrase(name), plain_phrase(tid))))
    remind = str(data.get("remind_at") or "").strip()
    remind_at = None
    if remind:
        try:
            h, m = (int(x) for x in remind.split(":"))
            remind_at = dtime(h, m)
        except ValueError as exc:
            raise ValueError("Raid: 'remind_at' turi būti HH:MM, pvz. \"20:00\".") from exc
    hour = int(data.get("reset_utc_hour", 0))
    if not 0 <= hour <= 23:
        raise ValueError("Raid: 'reset_utc_hour' turi būti 0–23.")
    return RaidConfig(tuple(tasks), remind_at, hour, str(data.get("about") or "").strip())


def plain_phrase(text: str) -> str:
    return " ".join(p for _, p in tokens(str(text)))


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " ir " + items[-1]


class RaidHelper:
    def __init__(
        self,
        config: RaidConfig,
        state_path: Path,
        announcer: Announcer | None = None,
        now: Callable[[], datetime] | None = None,
    ):
        self.config = config
        self.tasks = {t.task_id: t for t in config.tasks}
        self.state_path = state_path
        self.announcer = announcer or Announcer()
        self.now = now or (lambda: datetime.now().astimezone())
        self._lock = threading.Lock()
        self.state: dict[str, Any] = {}
        self._load()

    # ---- būsena ----
    def _load(self) -> None:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.state = data if isinstance(data, dict) else {}

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.state_path)

    def raid_day(self) -> str:
        """Raid diena: keičiasi per dienos atstatymą (reset_utc_hour pagal UTC), ne vidurnaktį."""
        utc = self.now().astimezone(timezone.utc)
        return (utc - timedelta(hours=self.config.reset_utc_hour)).date().isoformat()

    def _done_today(self) -> set[str]:
        if self.state.get("day") != self.raid_day():
            return set()
        return {t for t in self.state.get("done", []) if t in self.tasks}

    def remaining(self) -> list[RaidTask]:
        done = self._done_today()
        return [t for t in self.config.tasks if t.task_id not in done]

    # ---- veiksmai ----
    def status(self) -> str:
        if not self.tasks:
            return "Raid užduočių sąrašas tuščias. Jį galima aprašyti faile config/raid.json."
        left = self.remaining()
        if not left:
            return "Visos šiandienos Raid užduotys atliktos. Puikus darbas."
        if len(left) == len(self.tasks):
            return f"Raid šiandien dar nieko nepažymėta. Laukia: {_join([t.name for t in left])}."
        return f"Raid šiandien dar liko: {_join([t.name for t in left])}."

    def mark(self, task: str, done: bool = True) -> str:
        ids = list(self.tasks) if task == "all" else [self.find(task)]
        if ids == [None]:
            names = _join([t.name for t in self.config.tasks]) if self.tasks else "nėra"
            raise ToolError(f"Tokios Raid užduoties nežinau. Sąraše: {names}.")
        with self._lock:
            day = self.raid_day()
            current = self._done_today()
            current = current | set(ids) if done else current - set(ids)
            self.state.update(day=day, done=sorted(current))
            self._save()
        if task == "all":
            return "Pažymėjau visas Raid užduotis kaip atliktas." if done else "Atžymėjau visas Raid užduotis."
        name = self.tasks[ids[0]].name
        if not done:
            return f"Atžymėjau: {name}."
        left = self.remaining()
        rest = f" Dar liko: {_join([t.name for t in left])}." if left else " Šiandien viskas padaryta!"
        return f"Pažymėjau: {name}.{rest}"

    def find(self, text: str) -> str | None:
        """Užduoties ID pagal ID, pavadinimą ar sinonimą (ir kreivai atpažintą)."""
        phrase = plain_phrase(text)
        if phrase in self.tasks:
            return phrase
        names = {a: t.task_id for t in self.config.tasks for a in t.aliases}
        if phrase in names:
            return names[phrase]
        close = difflib.get_close_matches(phrase, list(names), n=1, cutoff=0.75)
        return names[close[0]] if close else None

    # ---- priminimas ir žaidimų režimas ----
    def tick(self) -> None:
        """Kartą per dieną remind_at laiku primena, kas dar liko (jei kas nors liko)."""
        at = self.config.remind_at
        if at is None or not self.tasks:
            return
        now = self.now()
        start = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
        if not start <= now < start + timedelta(hours=2):
            return
        today = now.date().isoformat()
        if self.state.get("reminded") == today:
            return
        with self._lock:
            self.state["reminded"] = today
            self._save()
        left = self.remaining()
        if left:
            self.announcer.add(f"Raid priminimas: šiandien dar liko {_join([t.name for t in left])}.", kind="raid")

    def after_game_mode(self, args: dict[str, Any], result: str) -> str:
        if args.get("action") != "start" or not self.tasks:
            return result
        left = self.remaining()
        if not left:
            return result
        return f"{result} Raid šiandien dar liko: {_join([t.name for t in left])}."

    def context(self) -> str:
        parts = ["Vartotojas žaidžia Raid: Shadow Legends."]
        if self.config.about:
            parts.append(f"Apie jo paskyrą: {self.config.about}")
        if self.tasks:
            parts.append(self.status())
            parts.append("Raid kasdienes užduotis žymėk ir tikrink įrankiu raid_tasks.")
        parts.append(
            "Patarimams apie Raid herojus (čempionus), artefaktus, komandas, renginius, turnyrus ir fuzijas "
            "naudok paiešką internete (pvz. HellHades, AyumiLove, Plarium naujienos), nes žaidimas dažnai keičiasi. "
            "Atsakyk trumpai: 2–3 konkretūs pasiūlymai, be ilgų sąrašų."
        )
        return " ".join(parts)

    # ---- greitos komandos ----
    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        words = [p for _, p in tokens(text) if p not in FILLER]
        if not words:
            return None
        phrase = " ".join(words)
        if phrase in STATUS_PHRASES or difflib.get_close_matches(phrase, list(STATUS_PHRASES), n=1, cutoff=0.88):
            return "raid_tasks", {"action": "status", "task": ""}
        if not self.tasks:
            return None
        action = None
        rest: list[str] = []
        if words[0] in DONE_VERBS:
            action, rest = "done", words[1:]
        elif words[0] in UNDO_VERBS:
            action, rest = "undo", words[1:]
        elif words[-1] in DONE_WORDS:
            action, rest = "done", words[:-1]
        if action is None:
            return None
        rest = [w for w in rest if w not in NOISE]
        if not rest:
            return None
        task_phrase = " ".join(rest)
        if task_phrase in ALL_WORDS or (rest[0] in ("viska", "visas") and len(rest) <= 3):
            return "raid_tasks", {"action": action, "task": "all"}
        task_id = self.find(task_phrase)
        if task_id is None:
            return None  # „baigiau žaisti“ ir pan. – ne Raid užduotis
        return "raid_tasks", {"action": action, "task": task_id}

    def tools(self) -> list[Tool]:
        listing = ", ".join(f"{t.task_id} ({t.name})" for t in self.config.tasks) or "sąrašas tuščias"
        return [
            tool(
                "raid_tasks",
                "Raid: Shadow Legends kasdienės užduotys. status – kas šiandien dar liko; done – pažymėti atliktą; "
                f"undo – atžymėti. task – užduoties ID ({listing}) arba „all“ (visos); status atveju tuščias.",
                {"action": {"type": "string", "enum": ["status", "done", "undo"]}, "task": {"type": "string"}},
                lambda a: self._run(str(a.get("action", "")), str(a.get("task", ""))),
            )
        ]

    def _run(self, action: str, task: str) -> str:
        if action == "status":
            return self.status()
        if action in ("done", "undo"):
            if not task:
                raise ToolError("Nepasakei, kurią Raid užduotį.")
            return self.mark(task, done=action == "done")
        raise ToolError(f"Nežinomas veiksmas: {action}")
