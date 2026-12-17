"""Vakaro komandų peržiūra: kas vakarą Jarvis peržiūri dienos komandas logs/actions.jsonl ir randa nepavykusias.

Nepavykusi komanda – kai įrankis grąžino klaidą, Claude neatsakė, Jarvis atsiprašė ar nesuprato, arba
vartotojas tą pačią komandą netrukus pakartojo ar pataisė („ne, ne tą“). Jos įrašomos į
data/command_review/YYYY-MM-DD.json (komanda, priežastis, atsakymas), o telefonui siunčiama trumpa santrauka.

Iš klaidų mokomasi automatiškai:
- Jei po nepavykusios komandos vartotojas ją pakartojo ar pataisė ir tada pavyko, tas pavykęs veiksmas yra tai,
  ko jis norėjo (expected). Nepavykusi frazė išmokstama (learned.py): saugūs veiksmai kitą kartą vykdomi iškart,
  kiti – paklausus „Ar turėjai omeny „...“?“.
- Kiekvienas toks atvejis tampa regresijos testu data/command_review/cases.json: kas vakarą visi atvejai
  patikrinami iš naujo (ką Jarvis darytų su ta fraze dabar, nieko nevykdant). Jei anksčiau veikęs atvejis
  sugedo (pvz. po atnaujinimo), tai pasakoma santraukoje. Neištaisytus atvejus perkeliame į
  tests/test_real_commands.py ir pataisome atpažinimą kode: python -m jarvis.review --cases.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from dataclasses import asdict, dataclass, field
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
FIX_WITHIN_S = 2 * REPEAT_S  # per tiek laiko po nepavykusios komandos ieškome pavykusio pakartojimo
SORRY_SIMILAR = 0.5  # po „atsiprašau“ kita komanda laikoma pakartojimu, jei bent tiek panaši
NOT_ARGS = {"tool", "ok", "via", "error", "request", "time", "event", "_at"}


@dataclass
class Problem:
    time: str
    text: str
    reason: str
    reply: str = ""
    expected: dict = field(default_factory=dict)  # ką Jarvis turėjo padaryti: {"tool": ..., argumentai}
    said: str = ""  # kaip vartotojas pasakė, kai pavyko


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


def _similar(a: str, b: str, ratio: float = REPEAT_RATIO) -> bool:
    a, b = plain(a), plain(b)
    return bool(a) and difflib.SequenceMatcher(None, a, b).ratio() >= ratio


def _action(entry: dict) -> dict:
    return {"tool": entry.get("tool"), **{k: v for k, v in entry.items() if k not in NOT_ARGS}}


def _expected(commands: list[dict], i: int) -> tuple[dict, str] | None:
    """Ko vartotojas norėjo nepavykusia komanda i: vienintelis pavykęs veiksmas pirmos netrukus po jos sekusios
    pavykusios komandos (pakartojimo ar pataisymo)."""
    failed = commands[i]
    if failed["reason"] not in ("pakartojo", "pataisė", "atsiprašė"):
        return None  # įrankio ar Claude klaida – atpažinta teisingai, tiesiog nepavyko
    for nxt in commands[i + 1:i + 4]:
        if (nxt["at"] - failed["at"]).total_seconds() > FIX_WITHIN_S:
            return None
        if failed["reason"] == "atsiprašė" and not _similar(nxt["text"], failed["text"], SORRY_SIMILAR):
            return None
        if CORRECTION.match(nxt["text"]) and not nxt["actions"]:
            continue  # „ne, ne tą“ – žiūrime, ką pasakė po to
        if nxt["reason"]:
            continue  # ir pakartojimas nepavyko – gal pavyko trečias kartas
        if len(nxt["actions"]) != 1:
            return None
        action = _action(nxt["actions"][0])
        if action in [_action(a) for a in failed["actions"]]:
            return None  # tas pats veiksmas – atpažinimas buvo teisingas
        return action, nxt["text"]
    return None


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
            cmd = {"text": text, "at": e["_at"], "reply": "", "reason": "", "actions": []}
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
        elif event == "tool_call" and e.get("ok") and e.get("tool") != "clarify":
            cmd["actions"].append(e)
        elif event == "tool_call" and e.get("ok") is False and not cmd["reason"]:
            cmd["reason"] = f"klaida: {e.get('tool', '')} – {str(e.get('error', ''))[:120]}".strip(" –")
        elif event == "claude_error" and not cmd["reason"]:
            cmd["reason"] = f"Claude klaida: {str(e.get('message', ''))[:120]}"
    problems = []
    for i, c in enumerate(commands):
        if not c["reason"]:
            continue
        expected, said = _expected(commands, i) or ({}, "")
        problems.append(Problem(c["at"].strftime("%H:%M:%S"), c["text"], c["reason"], c["reply"], expected, said))
    return len(commands), problems


def summary(total: int, problems: list[Problem], learned: int = 0, broken: list[str] | None = None) -> str:
    if not problems:
        text = f"Vakaro peržiūra: šiandien {total} komandos, visos pavyko."
    else:
        shown = "; ".join(f"„{p.text}“ ({p.reason.split(':')[0]})" for p in problems[:SHOW])
        more = f" ir dar {len(problems) - SHOW}" if len(problems) > SHOW else ""
        text = (f"Vakaro peržiūra: iš {total} komandų nepavyko {len(problems)}: {shown}{more}. "
                "Užsirašiau jas taisymui.")
        if learned:
            text += f" Iš pakartojimų išmokau {learned}: kitą kartą suprasiu iš karto arba pasitikslinsiu."
    if broken:
        text += " Vėl nebeatpažįstu: " + "; ".join(f"„{t}“" for t in broken[:SHOW]) + "."
    return text


def _same(found: tuple[str, dict] | None, expected: dict) -> bool:
    if not found or found[0] != expected.get("tool"):
        return False
    return all(found[1].get(k) == v for k, v in expected.items() if k != "tool")


class Cases:
    """Regresijos atvejai: frazė, kuri kartą nepavyko, ir ką Jarvis su ja turi daryti (cases.json).

    status: „veikia“ – atpažįstama teisingai; „klausia“ – Jarvis paklausia „Ar turėjai omeny ...?“;
    „neištaisyta“ – dar reikia taisyti kodą; „sugedo“ – anksčiau veikė, dabar nebe (regresija)."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [c for c in data.get("cases", []) if isinstance(c, dict) and c.get("text") and c.get("expected")]

    def save(self, cases: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"cases": cases}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def add(cases: list[dict], day: date, problems: list[Problem], learned: dict[str, str]) -> None:
        index = {plain(c["text"]): c for c in cases}
        for p in problems:
            if not p.expected:
                continue
            case = {"text": p.text, "expected": p.expected, "said": p.said, "day": day.isoformat(),
                    "reason": p.reason, "learned": learned.get(p.text, ""), "status": "neištaisyta"}
            if plain(p.text) in index:
                index[plain(p.text)].update(case)
            else:
                cases.append(case)
                index[plain(p.text)] = case

    @staticmethod
    def check(cases: list[dict], recognize, suggest=None) -> list[str]:
        """Patikrina visus atvejus iš naujo; grąžina sugedusių (anksčiau veikusių) frazes."""
        broken = []
        for case in cases:
            try:
                found = recognize(case["text"])
            except Exception:  # vienas atvejis neturi sugadinti peržiūros
                found = None
            if _same(found, case["expected"]):
                status = "veikia"
            elif suggest is not None and suggest(case["text"]):
                status = "klausia"
            elif case.get("status") in ("veikia", "sugedo"):
                status = "sugedo"
                broken.append(case["text"])
            else:
                status = "neištaisyta"
            case["status"] = status
        return broken


class CommandReview:
    """Kartą per dieną (po `at`) peržiūri dienos komandas; kviečiama iš priminimų gijos kas sekundę."""

    def __init__(self, log_path: Path, out_dir: Path, announcer=None, at: dtime = REVIEW_AT,
                 now: Callable[[], datetime] | None = None, learned=None,
                 recognize: Callable[[str], tuple[str, dict] | None] | None = None):
        self.log_path = Path(log_path)
        self.out_dir = Path(out_dir)
        self.learned = learned  # LearnedCommands: nepavykusios frazės išmokstamos
        self.recognize = recognize  # CommandRouter.recognize: regresijos atvejų patikra
        self.cases = Cases(self.out_dir / "cases.json")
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

    def learn(self, problems: list[Problem]) -> dict[str, str]:
        """Nepavykusi frazė -> pavykęs veiksmas (learned.py). Grąžina {frazė: „run“ arba „ask“}."""
        out: dict[str, str] = {}
        if self.learned is None:
            return out
        for p in problems:
            if not p.expected:
                continue
            args = {k: v for k, v in p.expected.items() if k != "tool"}
            try:
                how = self.learned.teach(p.text, p.expected["tool"], args, p.said)
            except Exception:  # mokymasis neturi sugadinti peržiūros
                log.exception("Nepavyko išmokti „%s“", p.text)
                how = None
            if how:
                out[p.text] = how
        return out

    def run(self, day: date, remember: bool = True) -> str:
        total, problems = find_problems(read_day(self.log_path, day))
        self.out_dir.mkdir(parents=True, exist_ok=True)
        learned = self.learn(problems) if remember else {}
        cases = self.cases.load()
        Cases.add(cases, day, problems, learned)
        broken = []
        if self.recognize is not None:
            broken = Cases.check(cases, self.recognize, getattr(self.learned, "suggest", None))
        if cases:
            self.cases.save(cases)
        text = summary(total, problems, len(learned), broken)
        if problems:
            data = {"day": day.isoformat(), "commands": total, "problems": [asdict(p) for p in problems]}
            (self.out_dir / f"{day.isoformat()}.json").write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if remember:  # rankinė peržiūra (python -m jarvis.review) vakarinės neatšaukia
            self._done_file().write_text(day.isoformat() + "\n", encoding="utf-8")
            self._last = day.isoformat()
        if (total or broken) and self.announcer is not None:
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
    """python -m jarvis.review [YYYY-MM-DD] – peržiūrėti dieną dabar (be pranešimo telefonui ir be mokymosi).
    python -m jarvis.review --cases – regresijos atvejai: kurie veikia, kurie dar laukia taisymo."""
    import sys

    from .config import load_settings

    args = sys.argv[1:] if argv is None else argv
    settings = load_settings()
    data_dir = settings.data_dir or settings.log_file.parent / "data"
    if args and args[0] == "--cases":
        cases = Cases(data_dir / "command_review" / "cases.json").load()
        if not cases:
            print("Regresijos atvejų dar nėra.")
        for c in cases:
            print(f"[{c.get('status', '?')}] „{c['text']}“ -> {json.dumps(c['expected'], ensure_ascii=False)}"
                  f" (pavyko: „{c.get('said', '')}“, {c.get('day', '')})")
        return 0
    day = date.fromisoformat(args[0]) if args else datetime.now().astimezone().date()
    review = CommandReview(settings.log_file, data_dir / "command_review")
    print(review.run(day, remember=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
