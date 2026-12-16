from __future__ import annotations

import json
from datetime import datetime, time as dtime, timedelta, timezone

from jarvis.reminders import Announcer
from jarvis.review import CommandReview, find_problems, parse_at, read_day

TZ = datetime.now().astimezone().tzinfo  # diena skaičiuojama vietos laiku
DAY = datetime(2026, 12, 16, tzinfo=TZ)


def at(h, m, s=0):
    return DAY.replace(hour=h, minute=m, second=s).astimezone(timezone.utc).isoformat()


def write_log(path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\nsugadinta\n", encoding="utf-8")


ROWS = [
    # pavyko
    {"time": at(18, 0), "event": "command", "text": "paleisk raid"},
    {"time": at(18, 0, 1), "event": "reply", "text": "paleisk raid", "reply": "Paleidžiu Raid."},
    # įrankio klaida
    {"time": at(18, 10), "event": "command", "text": "įjunk siurblį"},
    {"time": at(18, 10, 5), "event": "tool_call", "request": "įjunk siurblį", "tool": "vacuum", "ok": False,
     "error": "Siurblys nepasiekiamas"},
    # pakartojo beveik tą pačią komandą
    {"time": at(19, 0), "event": "command", "text": "paleisk Samoškos naujausią video"},
    {"time": at(19, 0, 4), "event": "reply", "text": "paleisk Samoškos naujausią video", "reply": "Leidžiu kažką."},
    {"time": at(19, 0, 30), "event": "command", "text": "paleisk Samoškos naujausią vaizdo įrašą"},
    # pataisė
    {"time": at(19, 5), "event": "command", "text": "atidaryk gmail"},
    {"time": at(19, 5, 20), "event": "command", "text": "ne, ne tą"},
    # atsiprašė
    {"time": at(20, 0), "event": "command", "text": "kas naujo"},
    {"time": at(20, 0, 9), "event": "reply", "text": "kas naujo", "reply": "Atsiprašau, nepavyko."},
    # kita diena – neskaičiuojama
    {"time": (DAY + timedelta(days=1)).isoformat(), "event": "command", "text": "rytojaus"},
]


def test_find_problems_detects_errors_repeats_corrections_and_apologies(tmp_path):
    log = tmp_path / "actions.jsonl"
    write_log(log, ROWS)
    total, problems = find_problems(read_day(log, DAY.date()))
    assert total == 7
    reasons = {p.text: p.reason for p in problems}
    assert reasons["įjunk siurblį"].startswith("klaida: vacuum")
    assert reasons["paleisk Samoškos naujausią video"] == "pakartojo"
    assert reasons["atidaryk gmail"] == "pataisė"
    assert reasons["kas naujo"] == "atsiprašė"
    assert "paleisk raid" not in reasons


def test_review_runs_once_in_the_evening_and_notifies_phone(tmp_path):
    log = tmp_path / "actions.jsonl"
    write_log(log, ROWS)
    now = [DAY.replace(hour=21, minute=59)]
    announcer = Announcer()
    review = CommandReview(log, tmp_path / "review", announcer, dtime(22, 0), now=lambda: now[0])
    review.tick()
    assert not announcer.since(0)["items"]  # dar ne laikas, o vakar – pirmas paleidimas
    now[0] = DAY.replace(hour=22, minute=0, second=1)
    review.tick()
    review.tick()
    items = announcer.since(0)["items"]
    assert len(items) == 1 and items[0]["only"] == "phone" and items[0]["kind"] == "review"
    assert "nepavyko 4" in items[0]["text"] and "ir dar 1" in items[0]["text"]
    assert not announcer.since(0, source="pc")["items"]  # kompiuteris vakare garsiai neskaito
    saved = json.loads((tmp_path / "review" / "2026-12-16.json").read_text(encoding="utf-8"))
    assert len(saved["problems"]) == 4 and saved["problems"][0]["expected"] == ""

    # kompiuteris vakare buvo išjungtas – vakarykštė diena peržiūrima kitą rytą
    review2 = CommandReview(log, tmp_path / "review", announcer, dtime(22, 0),
                            now=lambda: DAY.replace(hour=9) + timedelta(days=2))
    assert review2.due_day() == (DAY + timedelta(days=1)).date()  # 12-18 rytas: neperžiūrėta 12-17


def test_parse_review_time():
    assert parse_at("21:30") == dtime(21, 30) and parse_at("bla") == dtime(22, 0) and parse_at("25:00") == dtime(22, 0)
