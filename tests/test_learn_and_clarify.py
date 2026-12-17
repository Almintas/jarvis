"""Jarvis mokosi iš nepavykusių komandų (vakaro peržiūra -> išmoktos frazės -> regresijos atvejai)
ir pasitikslina, kai nėra tikras, ką vartotojas turėjo omeny."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from jarvis.clarify import NOT_NOW, Clarifier, yes_no
from jarvis.learned import LearnedCommands
from jarvis.quick import QuickCommands
from jarvis.reminders import Announcer
from jarvis.review import CommandReview, find_problems, read_day
from jarvis.router import CommandRouter
from jarvis.tools.base import Toolbox
from jarvis.tools.launch_app import load_allowlist
from jarvis.tools.media import MediaControl

from .test_control import CHROME_OTHER, FakeDesktop, chrome, sites  # noqa: F401  (fixture)
from .test_jarvis import Recorder

TZ = datetime.now().astimezone().tzinfo
DAY = datetime(2026, 12, 16, tzinfo=TZ)


def at(h, m, s=0):
    return DAY.replace(hour=h, minute=m, second=s).astimezone(timezone.utc).isoformat()


def write_log(path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


ROWS = [
    # Claude neatpažino kreivai išgirstos frazės, vartotojas pakartojo – pavyko (saugus veiksmas)
    {"time": at(18, 0), "event": "command", "text": "Palaesku diskordą programą"},
    {"time": at(18, 0, 6), "event": "reply", "text": "Palaesku diskordą programą", "reply": "Atsiprašau, nesupratau."},
    {"time": at(18, 0, 20), "event": "command", "text": "paleisk diskordą"},
    {"time": at(18, 0, 21), "event": "tool_call", "request": "paleisk diskordą", "tool": "launch_app",
     "app_id": "discord", "ok": True, "via": "router"},
    {"time": at(18, 0, 21), "event": "reply", "text": "paleisk diskordą", "reply": "Paleidžiu Discord."},
    # YouTube: paleido ne tą, vartotojas pataisė („ne, ne tą“) ir pasakė aiškiau
    {"time": at(19, 0), "event": "command", "text": "palės samoškos naujausią"},
    {"time": at(19, 0, 3), "event": "tool_call", "request": "palės samoškos naujausią", "tool": "web_search",
     "query": "samoškos naujausią", "ok": True, "via": "pro"},
    {"time": at(19, 0, 30), "event": "command", "text": "ne, ne tą"},
    {"time": at(19, 0, 31), "event": "reply", "text": "ne, ne tą", "reply": "Ką paleisti?"},
    {"time": at(19, 0, 40), "event": "command", "text": "paleisk YouTube samoškos naujausią video"},
    {"time": at(19, 0, 42), "event": "tool_call", "request": "paleisk YouTube samoškos naujausią video",
     "tool": "youtube_play", "query": "samoskos naujausia video", "ok": True, "via": "router"},
    # siurblys nepasiekiamas – atpažinta teisingai, mokytis nėra ko
    {"time": at(20, 0), "event": "command", "text": "įjunk siurblį"},
    {"time": at(20, 0, 5), "event": "tool_call", "request": "įjunk siurblį", "tool": "vacuum", "ok": False,
     "error": "Siurblys nepasiekiamas"},
    {"time": at(20, 0, 30), "event": "command", "text": "įjunk siurblį"},
    {"time": at(20, 0, 35), "event": "tool_call", "request": "įjunk siurblį", "tool": "vacuum", "action": "start",
     "ok": True},
]


def make_router(apps, log, tmp_path, sites, learned=None):
    d = FakeDesktop([CHROME_OTHER])
    rec = Recorder()
    c, opened, _ = chrome(d, sites)
    launcher = rec.launcher(apps)
    tb = Toolbox(launcher, c.tools() + [MediaControl(d).tool()], sites)
    router = CommandRouter(launcher, log, tb, QuickCommands(sites))
    router.clarifier = Clarifier()
    if learned is not None:
        router.learned = learned
        router.early.append(learned)
    return router, rec, opened


def test_review_finds_what_user_meant_from_the_repeat(tmp_path):
    path = tmp_path / "actions.jsonl"
    write_log(path, ROWS)
    _, problems = find_problems(read_day(path, DAY.date()))
    by_text = {p.text: p for p in problems}
    sorry = by_text["Palaesku diskordą programą"]
    assert sorry.reason == "atsiprašė"
    assert sorry.expected == {"tool": "launch_app", "app_id": "discord"} and sorry.said == "paleisk diskordą"
    wrong = by_text["palės samoškos naujausią"]
    assert wrong.reason == "pataisė"
    assert wrong.expected == {"tool": "youtube_play", "query": "samoskos naujausia video"}
    assert by_text["įjunk siurblį"].expected == {}  # įrankio klaida, ne atpažinimo


def test_nightly_review_learns_and_keeps_regression_cases(apps, log, tmp_path, sites):
    path = tmp_path / "actions.jsonl"
    write_log(path, ROWS)
    learned = LearnedCommands(tmp_path / "learned.json")
    router, rec, opened = make_router(apps, log, tmp_path, sites, learned)
    announcer = Announcer()
    review = CommandReview(path, tmp_path / "review", announcer, now=lambda: DAY.replace(hour=22, minute=1),
                           learned=learned, recognize=router.recognize)
    text = review.run(DAY.date())
    assert "Iš pakartojimų išmokau 2" in text

    # saugus veiksmas – kitą kartą vykdomas iškart, be Claude
    reply = router.handle("Palaesku diskordą programą")
    assert reply.actions[0]["tool"] == "launch_app" and reply.actions[0]["app_id"] == "discord"
    assert rec.spawned or rec.opened

    # YouTube – pirma paklausia, „taip“ vykdo, „ne“ pamiršta
    reply = router.handle("palės samoškos naujausią")
    assert reply.text == "Ar turėjai omeny „paleisk YouTube samoškos naujausią video“?" and not opened
    reply = router.handle("taip")
    assert reply.actions[0] == {"tool": "youtube_play", "query": "samoskos naujausia video", "ok": True,
                                "via": "router"}
    assert router.handle("palės samoškos naujausią").text.startswith("Ar turėjai omeny")
    assert router.handle("ne").text == NOT_NOW
    assert router.handle("palės samoškos naujausią") is None  # pamiršta – sprendžia Claude

    cases = {c["text"]: c for c in json.loads((tmp_path / "review" / "cases.json").read_text("utf-8"))["cases"]}
    assert set(cases) == {"Palaesku diskordą programą", "palės samoškos naujausią"}
    assert cases["Palaesku diskordą programą"]["status"] == "veikia"
    assert cases["palės samoškos naujausią"]["status"] == "klausia"

    # Regresija: išmoktos frazės dingo (pvz. „pamiršk išmoktas komandas“) – kitą vakarą tai pasakoma
    learned.forget()
    announcer2 = Announcer()
    review2 = CommandReview(path, tmp_path / "review", announcer2, learned=learned, recognize=router.recognize)
    text = review2.run(DAY.date() + timedelta(days=1))
    assert "Vėl nebeatpažįstu: „Palaesku diskordą programą“" in text
    cases = {c["text"]: c for c in json.loads((tmp_path / "review" / "cases.json").read_text("utf-8"))["cases"]}
    assert cases["Palaesku diskordą programą"]["status"] == "sugedo"
    assert cases["palės samoškos naujausią"]["status"] == "neištaisyta"


def test_learned_teach_only_known_tools(tmp_path):
    lc = LearnedCommands(tmp_path / "l.json")
    assert lc.teach("išjunk kompą dabar", "power_control", {"action": "shutdown"}) is None
    assert lc.teach("Atidaryk.", "launch_app", {"app_id": "raid"}) is None  # per trumpa
    assert lc.teach("palaesku raid", "launch_app", {"app_id": "raid"}) == "run"
    assert lc.match("palaesku raid") == ("launch_app", {"app_id": "raid"})
    assert lc.teach("palės believer", "youtube_play", {"query": "believer"}, "paleisk believer") == "ask"
    assert lc.match("palės believer") is None
    key, said, found = lc.suggest("palės believer")
    assert said == "paleisk believer" and found == ("youtube_play", {"query": "believer"})
    lc.answered(key, True)
    assert lc.suggest("palės believer") is not None  # vieno „taip“ dar neužtenka
    lc.answered(key, True)
    assert lc.suggest("palės believer") is None and lc.match("palės believer") == ("youtube_play", {"query": "believer"})


def test_router_asks_when_app_name_is_only_similar(apps, log, tmp_path, sites):
    router, rec, _ = make_router(apps, log, tmp_path, sites)
    reply = router.handle("paleisk dyskordinį")
    assert reply.text == "Ar norėjai paleisti Discord?" and not rec.spawned and not rec.opened
    reply = router.handle("taip")
    assert reply.actions[0]["tool"] == "launch_app" and reply.actions[0]["app_id"] == "discord"

    assert router.handle("paleisk dyskordinį").text == "Ar norėjai paleisti Discord?"
    assert router.handle("ne").text == NOT_NOW
    # kita komanda vietoj atsakymo – klausimas pamirštamas
    assert router.handle("paleisk dyskordinį").text.startswith("Ar norėjai")
    assert router.handle("pauzė").text == "Sustabdžiau."
    assert router.clarifier.pending is None
    # visai nepanaši – klausimo nėra, sprendžia Claude
    assert router.handle("paleisk kažkokį žaidimą") is None


def test_router_offers_choice_between_two_similar_apps(log, tmp_path, sites):
    p = tmp_path / "apps.json"
    p.write_text(json.dumps({"apps": {
        "raid": {"name": "Raid", "command": ["raid.exe"], "aliases": ["raid"]},
        "rider": {"name": "Rider", "command": ["rider.exe"], "aliases": ["rider"]},
    }}), encoding="utf-8")
    router, rec, _ = make_router(load_allowlist(p), log, tmp_path, sites)
    reply = router.handle("paleisk raidr")
    assert reply.text in ("Raid ar Rider?", "Rider ar Raid?")
    reply = router.handle("rider")
    assert reply.actions[0]["app_id"] == "rider" and rec.spawned == [["rider.exe"]]


def test_yes_no():
    assert yes_no("Taip.") is True and yes_no("jo, jo") is True and yes_no("ne") is False
    assert yes_no("Ne, ne tą") is False and yes_no("paleisk raid") is None and yes_no("") is None
