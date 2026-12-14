from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from jarvis.automations import LEAVE_DELAY_S, OFFER_WINDOW_S, Automations, load_rules, parse_days, parse_rule
from jarvis.reminders import Announcer
from jarvis.server import create_app

from .test_jarvis import ROOT, TOKEN, make_settings

AUTH = {"Authorization": f"Bearer {TOKEN}"}
TZ = timezone(timedelta(hours=2))
MONDAY_NOON = datetime(2026, 12, 14, 12, 0, tzinfo=TZ)


class Time:
    """Valdomas laikas: ir datetime (now), ir sekundės (clock)."""

    def __init__(self, at: datetime = MONDAY_NOON):
        self.at = at

    def now(self) -> datetime:
        return self.at

    def clock(self) -> float:
        return self.at.timestamp()

    def move(self, **kw) -> None:
        self.at += timedelta(**kw)


def make(tmp_path, rules: list[dict] | None = None, at: datetime = MONDAY_NOON):
    t = Time(at)
    config = None
    if rules is not None:
        config = tmp_path / "automations.json"
        config.write_text(json.dumps({"automations": rules}, ensure_ascii=False), encoding="utf-8")
    ann = Announcer(clock=t.clock)
    done: list[str] = []

    def execute(text: str) -> str:
        done.append(text)
        return f"Atlikta: {text}."

    a = Automations(tmp_path / "data" / "automations.json", ann, execute, config, now=t.now, clock=t.clock)
    return a, ann, done, t


VACUUM_RULE = {"id": "siurblys", "when": {"event": "leave_home"}, "do": [{"command": "įjunk siurblį"}],
               "only": {"between": ["08:00", "21:00"], "once_a_day": True}}
NIGHT_RULE = {"id": "naktis", "when": {"time": "22:00", "days": "kasdien"},
              "do": [{"ask": "Gal įjungti nakties režimą?", "command": "nakties režimas"}]}


# ---------- balso frazės ----------

@pytest.mark.parametrize("text, when, do", [
    ("Jarvis, kai išeinu iš namų, įjunk siurblį", {"event": "leave_home"}, [{"command": "įjunk siurblį"}]),
    ("kai aš išvažiuoju, išjunk televizorių", {"event": "leave_home"}, [{"command": "išjunk televizorių"}]),
    ("kai grįžtu namo įjunk televizorių", {"event": "arrive_home"}, [{"command": "įjunk televizorių"}]),
    ("kasdien 22:00 pasiūlyk nakties režimą", {"time": "22:00", "days": list(range(7))},
     [{"ask": "Gal įjungti nakties režimą?", "command": "įjunk nakties režimą"}]),
    ("kiekvieną vakarą 10 vakaro pasiūlyk įjungti nakties režimą", {"time": "22:00", "days": list(range(7))},
     [{"ask": "Gal įjungti nakties režimą?", "command": "įjunk nakties režimą"}]),
    ("kasdien 22 valandą paklausk ar išjungti televizorių", {"time": "22:00", "days": list(range(7))},
     [{"ask": "Gal išjungti televizorių?", "command": "išjunk televizorių"}]),
    ("darbo dienomis 7:30 pasakyk labas rytas", {"time": "07:30", "days": [0, 1, 2, 3, 4]}, [{"say": "Labas rytas."}]),
    ("kiekvieną penktadienį 18 val paleisk siurblį", {"time": "18:00", "days": [4]}, [{"command": "paleisk siurblį"}]),
    ("savaitgaliais 9 ryto primink išgerti vaistus", {"time": "09:00", "days": [5, 6]},
     [{"say": "Primenu: išgerti vaistus."}]),
])
def test_parse_voice_rules(text, when, do):
    spec = parse_rule(text, MONDAY_NOON)
    assert spec["when"] == when and spec["do"] == do


def test_vacuum_on_leave_runs_once_a_day_by_default():
    assert parse_rule("kai išeinu, įjunk siurblį", MONDAY_NOON)["only"] == {"once_a_day": True}
    assert "only" not in parse_rule("kai išeinu, išjunk televizorių", MONDAY_NOON)


@pytest.mark.parametrize("text", ["įjunk siurblį", "primink rytoj 9 nupirkti pieno", "kai", "kasdien",
                                  "koks oras rytoj", "kai išeinu"])
def test_not_rules(text):
    assert parse_rule(text, MONDAY_NOON) is None


def test_parse_days():
    assert parse_days("darbo dienomis") == [0, 1, 2, 3, 4]
    assert parse_days("savaitgaliais") == [5, 6]
    assert parse_days(["Pirmadienis", "penktadienis"]) == [0, 4]
    assert parse_days(None) == list(range(7))
    with pytest.raises(ValueError):
        parse_days(["kažkada"])


def test_shipped_config_is_valid():
    rules = {r.rule_id: r for r in load_rules(ROOT / "config" / "automations.json")}
    assert rules["siurblys_isejus"].trigger == {"event": "leave_home"}
    assert rules["nakties_pasiulymas"].trigger["time"] == "22:00"


@pytest.mark.parametrize("bad", [
    {"id": "x", "when": {"event": "kazkas"}, "do": [{"command": "a"}]},
    {"id": "x", "when": {"time": "25:00"}, "do": [{"command": "a"}]},
    {"id": "x", "when": {"time": "22:00"}, "do": []},
    {"id": "x", "when": {"time": "22:00"}, "do": [{"launch": "raid"}]},
    {"when": {"time": "22:00"}, "do": [{"command": "a"}]},
])
def test_bad_config_reported_not_crashing(tmp_path, bad):
    a, *_ = make(tmp_path, [bad])
    assert a.config_rules == [] and a.config_error
    assert "config/automations.json klaida" in a.listing()


# ---------- buvimas namie ----------

def test_leave_fires_after_delay_and_runs_command(tmp_path):
    a, ann, done, t = make(tmp_path, [VACUUM_RULE])
    a.report_presence(True)
    assert a.report_presence(False)["leaving"] is True
    t.move(seconds=LEAVE_DELAY_S - 10)
    a.tick()
    assert done == []
    t.move(seconds=20)
    a.tick()
    assert done == ["įjunk siurblį"]
    assert a.presence.home is False
    item = ann.since(0)["items"][-1]
    assert item["kind"] == "automation" and item["text"] == "Išėjai iš namų. Atlikta: įjunk siurblį."
    a.tick()
    assert done == ["įjunk siurblį"]


def test_short_wifi_drop_is_not_leaving(tmp_path):
    a, _, done, t = make(tmp_path, [VACUUM_RULE])
    a.report_presence(True)
    a.report_presence(False)
    t.move(seconds=60)
    a.report_presence(True)
    t.move(seconds=LEAVE_DELAY_S)
    a.tick()
    assert done == [] and a.presence.home is True


def test_first_report_away_does_not_fire(tmp_path):
    a, _, done, t = make(tmp_path, [VACUUM_RULE])
    a.report_presence(False)
    t.move(seconds=LEAVE_DELAY_S * 2)
    a.tick()
    assert done == [] and a.presence.home is False


def test_arrive_fires_immediately(tmp_path):
    a, ann, done, t = make(tmp_path, [{"id": "tv", "when": {"event": "arrive_home"}, "do": [{"command": "įjunk tv"}]}])
    a.report_presence(False)
    t.move(hours=1)
    a.report_presence(True)
    assert done == ["įjunk tv"]
    assert ann.since(0)["items"][-1]["text"].startswith("Su grįžimu.")
    a.report_presence(True)
    assert done == ["įjunk tv"]


def test_leave_respects_hours_and_once_a_day(tmp_path):
    a, _, done, t = make(tmp_path, [VACUUM_RULE])

    def leave():
        a.report_presence(True)
        a.report_presence(False)
        t.move(seconds=LEAVE_DELAY_S)
        a.tick()

    leave()
    assert done == ["įjunk siurblį"]
    t.move(hours=2)
    leave()  # antrą kartą tą pačią dieną – ne
    assert done == ["įjunk siurblį"]
    t.at = datetime(2026, 12, 15, 22, 30, tzinfo=TZ)
    leave()  # kitą dieną, bet po 21:00 – ne
    assert done == ["įjunk siurblį"]
    t.at = datetime(2026, 12, 16, 9, 0, tzinfo=TZ)
    leave()
    assert done == ["įjunk siurblį"] * 2


def test_presence_survives_restart(tmp_path):
    a, *_ = make(tmp_path, [VACUUM_RULE])
    a.report_presence(False)
    b, _, done, t = make(tmp_path, [{"id": "tv", "when": {"event": "arrive_home"}, "do": [{"command": "x"}]}])
    assert b.presence.home is False
    b.report_presence(True)
    assert done == ["x"]


# ---------- laikas ir pasiūlymai ----------

def test_time_rule_asks_and_yes_runs_command(tmp_path):
    a, ann, done, t = make(tmp_path, [NIGHT_RULE], at=datetime(2026, 12, 14, 21, 59, tzinfo=TZ))
    a.tick()
    assert ann.since(0)["items"] == []
    t.move(minutes=1)
    a.tick()
    item = ann.since(0)["items"][-1]
    assert item["text"] == "Gal įjungti nakties režimą?" and item["kind"] == "automation" and item["offer"] == 1
    a.tick()
    assert len(ann.since(0)["items"]) == 1  # tą dieną – tik kartą
    assert a.handle_answer("Jarvis, taip") == "Atlikta: nakties režimas."
    assert done == ["nakties režimas"]
    assert a.handle_answer("taip") is None  # pasiūlymas jau atsakytas


def test_no_and_expired_offers(tmp_path):
    a, ann, done, t = make(tmp_path, [NIGHT_RULE], at=datetime(2026, 12, 14, 22, 0, tzinfo=TZ))
    a.tick()
    assert a.handle_answer("ne, ačiū") == "Gerai, nedarysiu."
    t.move(days=1)
    a.tick()
    offer = ann.since(0)["items"][-1]["offer"]
    t.move(seconds=OFFER_WINDOW_S + 1)
    assert a.handle_answer("taip") is None
    assert a.answer_offer(offer, True) == "Šis pasiūlymas jau nebegalioja."
    assert done == []


def test_time_rule_catches_up_after_short_downtime_and_respects_days(tmp_path):
    rule = {"id": "r", "when": {"time": "07:30", "days": "darbo dienomis"}, "do": [{"say": "Labas rytas."}]}
    a, ann, _, t = make(tmp_path, [rule], at=datetime(2026, 12, 14, 7, 50, tzinfo=TZ))  # pirmadienis
    said: list[str] = []
    ann.listeners.append(lambda item: said.append(item["text"]))
    a.tick()
    assert said == ["Labas rytas."]
    t.at = datetime(2026, 12, 15, 9, 0, tzinfo=TZ)  # per vėlu (po 30 min)
    a.tick()
    t.at = datetime(2026, 12, 19, 7, 30, tzinfo=TZ)  # šeštadienis
    a.tick()
    assert said == ["Labas rytas."]


# ---------- valdymas balsu ----------

def test_voice_create_list_disable_remove(tmp_path):
    a, *_ = make(tmp_path, [NIGHT_RULE])
    reply = a.handle("Jarvis, kai išeinu iš namų, įjunk siurblį")
    assert reply.startswith("Gerai. Kai išeisi iš namų įvykdysiu „įjunk siurblį“.")
    assert "telefone turi veikti Jarvis programėlė" in reply
    assert a.handle("kai išeinu iš namų, įjunk siurblį").startswith("Gerai.")
    assert len(a.voice_rules) == 1  # ta pati taisyklė nedubliuojama
    listing = a.handle("kokios automatizacijos")
    assert "kasdien 22:00 paklausiu „Gal įjungti nakties režimą?“" in listing
    assert "kai išeisi iš namų įvykdysiu „įjunk siurblį“" in listing
    assert a.handle("išjunk automatizaciją apie siurblį").startswith("Išjungiau")
    assert "(išjungta)" in a.listing()
    # išsaugota diske
    b, *_ = make(tmp_path, [NIGHT_RULE])
    assert [r.enabled for r in b.rules if r.source == "voice"] == [False]
    assert b.handle("įjunk automatizaciją siurblys").startswith("Įjungiau")
    assert b.handle("ištrink automatizaciją siurblys").startswith("Ištryniau automatizaciją")
    assert b.voice_rules == []
    assert "config/automations.json" in b.handle("ištrink automatizaciją nakties")
    assert b.rules[0].enabled is False


def test_disabled_rule_does_not_run(tmp_path):
    a, ann, _, t = make(tmp_path, [NIGHT_RULE], at=datetime(2026, 12, 14, 22, 0, tzinfo=TZ))
    a.handle("išjunk automatizaciją nakties režimas")
    a.tick()
    assert ann.since(0)["items"] == []


def test_presence_question(tmp_path):
    a, *_ = make(tmp_path, [])
    assert a.handle("ar aš namie").startswith("Dar nežinau")
    a.report_presence(True)
    assert a.handle("ar aš namie").startswith("Pagal telefoną tu namie")


def test_claude_tool_adds_rule(tmp_path):
    a, *_ = make(tmp_path, [])
    t = a.tool()
    out = t.run({"action": "add", "trigger": "time", "time": "18:00", "days": "penktadienis", "command": "paleisk siurblį",
                 "ask": "", "say": "", "query": ""})
    assert out == "Sukurta: kiekvieną penktadienį 18:00 įvykdysiu „paleisk siurblį“."
    out = t.run({"action": "add", "trigger": "arrive_home", "time": "", "days": "", "command": "įjunk televizorių",
                 "ask": "Gal įjungti televizorių?", "say": "", "query": ""})
    assert "paklausiu „Gal įjungti televizorių?“" in out


# ---------- serveris ----------

def make_app(tmp_path, rules):
    a, ann, _, t = make(tmp_path, rules)
    app = create_app(make_settings(tmp_path), automations=a)
    a.announcer = app.state.daily.announcer
    return TestClient(app), a, t


def test_server_presence_offers_and_routing(tmp_path):
    rule = {"id": "laikas", "when": {"time": "12:00"}, "do": [{"ask": "Gal pasakyti laiką?", "command": "kiek valandų"}]}
    c, a, t = make_app(tmp_path, [rule])
    assert c.post("/presence", json={"home": True}).status_code == 401
    assert c.post("/presence", json={"home": True}, headers=AUTH).json()["home"] is True
    a.tick()
    items = c.get("/announcements", headers=AUTH).json()["items"]
    offer = next(i for i in items if i["kind"] == "automation")
    assert offer["offer"] == 1
    r = c.post(f"/automations/offers/{offer['offer']}", json={"accept": True}, headers=AUTH).json()
    assert r["text"].startswith("Dabar ")
    data = c.get("/automations", headers=AUTH).json()
    assert data["rules"][0]["id"] == "laikas" and data["presence"]["home"] is True
    # balsu: taisyklė sukuriama, o ne paleidžiamas siurblys dabar
    r = c.post("/command", json={"text": "Jarvis, kai išeinu iš namų, įjunk siurblį"}, headers=AUTH).json()
    assert r["reply"].startswith("Gerai. Kai išeisi iš namų")
    assert len(a.voice_rules) == 1


def test_server_yes_answers_offer(tmp_path):
    rule = {"id": "laikas", "when": {"time": "12:00"}, "do": [{"ask": "Gal pasakyti laiką?", "command": "kiek valandų"}]}
    c, a, t = make_app(tmp_path, [rule])
    a.tick()
    assert c.post("/command", json={"text": "taip"}, headers=AUTH).json()["reply"].startswith("Dabar ")


def test_server_home_control(tmp_path):
    c, *_ = make_app(tmp_path, [])
    assert c.post("/home/fridge", json={"action": "on"}, headers=AUTH).status_code == 404
    r = c.post("/home/vacuum", json={"action": "status"}, headers=AUTH).json()
    assert r["ok"] is False and "siurbl" in r["text"].lower()


def test_server_phone_panel_toggle_run_and_cancel_reminder(tmp_path):
    rule = {"id": "laikas", "name": "Laikas pietums", "when": {"time": "12:00"}, "do": [{"say": "Pietų metas"}]}
    c, a, t = make_app(tmp_path, [rule])
    assert c.get("/panel").status_code == 401
    panel = c.get("/panel", headers=AUTH).json()
    for key in ("devices", "pc", "guard", "notes", "reminders", "automations"):
        assert key in panel
    r0 = panel["automations"]["rules"][0]
    assert r0["id"] == "laikas" and r0["enabled"] is True and "12:00" in r0["description"]

    r = c.post("/automations/laikas/enabled", json={"enabled": False}, headers=AUTH).json()
    assert r["enabled"] is False and r["text"].startswith("Išjungiau")
    assert c.get("/panel", headers=AUTH).json()["automations"]["rules"][0]["enabled"] is False
    assert a.rules[0].enabled is False
    assert c.post("/automations/nera/enabled", json={"enabled": True}, headers=AUTH).status_code == 404

    assert c.post("/automations/laikas/run", headers=AUTH).json()["text"] == "Pietų metas"
    assert c.post("/automations/nera/run", headers=AUTH).status_code == 404

    app_daily = c.app.state.daily
    rem = app_daily.reminders.add(app_daily.reminders.now() + timedelta(hours=1), "paskambinti mamai")
    items = c.get("/panel", headers=AUTH).json()["reminders"]["items"]
    assert items[0]["id"] == rem.id and items[0]["text"] == "paskambinti mamai"
    assert c.delete(f"/reminders/{rem.id}", headers=AUTH).json()["text"] == "Atšaukiau priminimą „paskambinti mamai“."
    assert c.delete(f"/reminders/{rem.id}", headers=AUTH).status_code == 404
    assert c.get("/panel", headers=AUTH).json()["reminders"]["items"] == []
