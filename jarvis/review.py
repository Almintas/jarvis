"""Vakaro komandų peržiūra: kas vakarą Jarvis peržiūri dienos komandas logs/actions.jsonl ir randa nepavykusias.

Nepavykusi komanda – kai įrankis grąžino klaidą, Claude neatsakė, Jarvis atsiprašė ar nesuprato, arba
vartotojas tą pačią komandą netrukus pakartojo ar pataisė („ne, ne tą“). Jos įrašomos į
data/command_review/YYYY-MM-DD.json (atvejai testams: komanda, priežastis, atsakymas), o telefonui
siunčiama trumpa santrauka. Pagal tuos failus taisomas atpažinimas ir rašomi testai
(tests/test_real_commands.py), kad ta pati klaida nesikartotų.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Callable

from .lt import plain

log = logging.getLogger("jarvis")

REVIEW_AT = dtime(22, 0)  # numatytas laikas (JARVIS_REVIEW_AT); vėliau – kitą rytą, jei kompiuteris buvo išjungtas
REPEAT_S = 90  # tiek sekundžių po komandos pakartojimas reiškia, kad pirmas kartas nepavyko
REPEAT_RATIO = 0.75
SORRY = ("atsiprašau", "nesupratau", "nepavyko", "neradau", "nežinau, ką", "nepasiekiamas")
CORRECTION = re.compile(r"^(ne|ne ne|ne tą|ne ta|ne tas|ne tai|ne taip|ne,)\b", re.IGNORECASE)
SKIP_EVENTS_TEXT = {"taip", "ne", "gerai", "ačiū", "aciu"}
SHOW = 3  # kiek nepavykusių komandų išvardinti pranešime


@dataclass
class Problem:
    time: str
    text: str
    reason: str
    reply: str = ""
    expected: str = ""  # ką Jarvis turėjo padaryti – užpildoma rašant testą


def _local(stamp: str) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp).astimezone()
    except (TypeError, ValueError):
        return None


def read_day(path: Path, day: date) -> list[dict]:
    """Dienos (vietos laiku) įrašai iš actions.jsonl; sugadintos eilutės praleidžiamos."""
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                at = _local(str(entry.get("time", "")))
                if at is not None and at.date() == day:
                    entry["_at"] = at
                    out.append(entry)
    except OSError:
        return []
    return out


def _similar(a: str, b: str) -> bool:
    a, b = plain(a), plain(b)
    return bool(a) and difflib.SequenceMatcher(None, a, b).ratio() >= REPEAT_RATIO


def find_problems(entries: list[dict]) -> tuple[int, list[Problem]]:
    """(kiek komandų, nepavykusios komandos) – viena komanda įrašoma tik kartą, su pirma priežastimi."""
    commands: list[dict] = []  # {"text", "at", "reply", "reason"}
    by_text: dict[str, dict] = {}
    for e in entries:
        event = e.get("event")
        if event == "command":
            text = str(e.get("text", "")).strip()
            if not text:
                continue
            cmd = {"text": text, "at": e["_at"], "reply": "", "reason": ""}
            prev = commands[-1] if commands else None
            if prev and (cmd["at"] - prev["at"]).total_seconds() <= REPEAT_S and not prev["reason"]:
                if plain(text) not in SKIP_EVENTS_TEXT and _similar(text, prev["text"]):
                    prev["reason"] = "pakartojo"
                elif CORRECTION.match(text.strip()):
                    prev["reason"] = "pataisė"
            commands.append(cmd)
            by_text[text] = cmd
            continue
        text = str(e.get("text") or e.get("request") or "").strip()
        cmd = by_text.get(text)
        if cmd is None:
            continue
        if event == "reply":
            cmd["reply"] = str(e.get("reply", ""))
            if not cmd["reason"] and cmd["reply"].lower().startswith(SORRY):
                cmd["reason"] = "atsiprašė"
        elif event == "tool_call" and e.get("ok") is False and not cmd["reason"]:
            cmd["reason"] = f"klaida: {e.get('tool', '')} – {str(e.get('error', ''))[:120]}".strip(" –")
        elif event == "claude_error" and not cmd["reason"]:
            cmd["reason"] = f"Claude klaida: {str(e.get('message', ''))[:120]}"
    problems = [Problem(c["at"].strftime("%H:%M:%S"), c["text"], c["reason"], c["reply"])
                for c in commands if c["reason"]]
    return len(commands), problems


def summary(total: int, problems: list[Problem]) -> str:
    if not problems:
        return f"Vakaro peržiūra: šiandien {total} komandos, visos pavyko."
    shown = "; ".join(f"„{p.text}“ ({p.reason.split(':')[0]})" for p in problems[:SHOW])
    more = f" ir dar {len(problems) - SHOW}" if len(problems) > SHOW else ""
    return (f"Vakaro peržiūra: iš {total} komandų nepavyko {len(problems)}: {shown}{more}. "
            "Užsirašiau jas taisymui.")


class CommandReview:
    """Kartą per dieną (po `at`) peržiūri dienos komandas; kviečiama iš priminimų gijos kas sekundę."""

    def __init__(self, log_path: Path, out_dir: Path, announcer=None, at: dtime = REVIEW_AT,
                 now: Callable[[], datetime] | None = None):
        self.log_path = Path(log_path)
        self.out_dir = Path(out_dir)
        self.announcer = announcer
        self.at = at
        self.now = now or (lambda: datetime.now().astimezone())
        self._last: str | None = None

    def _done_file(self) -> Path:
        return self.out_dir / "last.txt"

    def _last_day(self) -> str:
        if self._last is None:  # tikrinama kas sekundę – failas skaitomas tik kartą
            try:
                self._last = self._done_file().read_text(encoding="utf-8").strip()
            except OSError:
                self._last = ""
        return self._last

    def due_day(self) -> date | None:
        """Kuri diena dar neperžiūrėta: šiandien po `at`, arba vakar (jei vakare kompiuteris buvo išjungtas)."""
        now = self.now()
        today = now.date()
        day = today if now.time() >= self.at else today - timedelta(days=1)
        last = self._last_day()
        if last >= day.isoformat():
            return None
        if day != today and last == "":
            return None  # pirmas paleidimas – nepradedame nuo vakar
        return day

    def tick(self) -> None:
        day = self.due_day()
        if day is not None:
            self.run(day)

    def run(self, day: date, remember: bool = True) -> str:
        total, problems = find_problems(read_day(self.log_path, day))
        self.out_dir.mkdir(parents=True, exist_ok=True)
        text = summary(total, problems)
        if problems:
            data = {"day": day.isoformat(), "commands": total, "problems": [asdict(p) for p in problems]}
            (self.out_dir / f"{day.isoformat()}.json").write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if remember:  # rankinė peržiūra (python -m jarvis.review) vakarinės neatšaukia
            self._done_file().write_text(day.isoformat() + "\n", encoding="utf-8")
            self._last = day.isoformat()
        if total and self.announcer is not None:
            # tik telefonui: vakare kompiuteris neturi to garsiai skaityti
            self.announcer.add(text, kind="review", only="phone")
        log.info("%s", text)
        return text


def parse_at(value: str) -> dtime:
    m = re.match(r"^\s*(\d{1,2})[:.](\d{2})\s*$", value or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return REVIEW_AT
    return dtime(int(m.group(1)), int(m.group(2)))


def main(argv: list[str] | None = None) -> int:
    """python -m jarvis.review [YYYY-MM-DD] – peržiūrėti dieną dabar (be pranešimo telefonui)."""
    import sys

    from .config import load_settings

    args = sys.argv[1:] if argv is None else argv
    settings = load_settings()
    day = date.fromisoformat(args[0]) if args else datetime.now().astimezone().date()
    data_dir = settings.data_dir or settings.log_file.parent / "data"
    review = CommandReview(settings.log_file, data_dir / "command_review")
    print(review.run(day, remember=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
