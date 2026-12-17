"""Ilgalaikė atmintis (faktų rūšys) ir iniciatyva (įpročiai, pomėgiai, gimtadieniai, svarbūs laiškai)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jarvis.automations import Automations
from jarvis.daily import Daily
from jarvis.google import Calendar, Google
from jarvis.initiative import Initiative, birthday, find_habits, mail_importance, read_entries
from jarvis.memory import Memory, classify
from jarvis.reminders import Announcer
from jarvis.server import create_app

from .test_google import make_gmail, raw_mail
from .test_jarvis import TOKEN, make_settings

AUTH = {"Authorization": f"Bearer {TOKEN}"}


def local(y, mo, d, h=0, mi=0) -> datetime:
    return datetime(y, mo, d, h, mi).astimezone()


MONDAY = local(2026, 12, 14)  # pirmadienis


# ---------------- atmintis ----------------

@pytest.mark.parametrize("fact,kind", [
    ("Mama vardu Rasa", "person"),
    ("Brolis Tomas gyvena Kaune", "person"),
    ("Vakarais žiūri Žalgirio rungtynes", "habit"),
    ("Darbo dienomis keliasi 7 valandą", "habit"),
    ("Mėgsta Imagine Dragons", "like"),
    ("Palaiko Žalgirį", "like"),
    ("Gyvena Vilniuje", "other"),
])
def test_classify(fact, kind):
    assert classify(fact) == kind


def test_memory_kinds_grouped_and_persisted(tmp_path):
    m = Memory(tmp_path / "memory.json")
    m.remember("mama vardu Rasa")
    m.remember("mėgsta Imagine Dragons")
    m.remember("Dirba programuotoju", kind="other")
    m.remember("Sesuo Ieva", kind="bad-kind")  # neteisinga rūšis -> atspėjama
    assert m.facts_of("person") == ["Mama vardu Rasa", "Sesuo Ieva"]
    assert m.grouped()["like"] == ["Mėgsta Imagine Dragons"]
    ctx = m.context()
    assert "Žmonės:\n- Mama vardu Rasa" in ctx and "Pomėgiai:\n- Mėgsta Imagine Dragons" in ctx
    again = Memory(tmp_path / "memory.json")
    assert again.kind_of("Dirba programuotoju") == "other"
    assert "Sesuo" in again.summary("person") and "Imagine" not in again.summary("person")
    assert "nieko neįsiminiau apie tavo įpročius" in again.summary("habit")
    again.forget("Rasa")
    assert plain_keys(again) == {"mėgsta imagine dragons", "dirba programuotoju", "sesuo ieva"}


def plain_keys(m: Memory) -> set[str]:
    return {f.lower() for f in m.facts}


def test_old_memory_file_without_kinds(tmp_path):
    path = tmp_path / "memory.json"
    path.write_text(json.dumps({"facts": ["Mėgsta kavą", "Tėtis Jonas"], "turns": []}), encoding="utf-8")
    m = Memory(path)
    assert m.grouped()["person"] == ["Tėtis Jonas"] and m.grouped()["like"] == ["Mėgsta kavą"]


@pytest.mark.parametrize("text,about", [
    ("Jarvis, ką žinai apie mano šeimą?", "person"),
    ("kokie mano pomėgiai", "like"),
    ("ką apie mane žinai", "all"),
])
def test_recall_quick_commands(tmp_path, text, about):
    d = Daily(tmp_path)
    assert d.match(text) == ("recall", {"about": about})


# ---------------- įpročiai ----------------

def entry(at: datetime, request: str, **call) -> dict:
    return {"time": at.astimezone(timezone.utc).isoformat(), "event": "tool_call", "request": request,
            "ok": True, "via": "router", **call}


def write_log(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def tv_evenings(days: list[datetime], minute_offsets=(0, 10, -15, 5, 20)) -> list[dict]:
    out = []
    for i, d in enumerate(days):
        at = d.replace(hour=19, minute=30) + timedelta(minutes=minute_offsets[i % len(minute_offsets)])
        out.append(entry(at, "Jarvis, įjunk televizorių.", tool="lg_tv", action="on"))
        out.append(entry(at + timedelta(minutes=2), "televizorius garsiau", tool="lg_tv", action="volume_up"))
    return out


def last_week_workdays() -> list[datetime]:
    return [MONDAY - timedelta(days=7 - i) for i in range(5)]  # praeitos savaitės pirmadienis–penktadienis


def test_find_habits_workday_tv(tmp_path):
    log = tmp_path / "actions.jsonl"
    write_log(log, tv_evenings(last_week_workdays()))
    habits = find_habits(read_entries(log, MONDAY - timedelta(days=30)), MONDAY.date())
    assert len(habits) == 1  # garso keitimas – ne įprotis
    h = habits[0]
    assert (h.tool, h.args, h.phrase, h.day_kind, h.days) == ("lg_tv", {"action": "on"}, "įjunk televizorių",
                                                              "workdays", 5)
    assert h.at_text == "19:35"


def test_rare_or_automation_actions_are_not_habits(tmp_path):
    log = tmp_path / "actions.jsonl"
    days = last_week_workdays()
    entries = tv_evenings(days[:2])  # tik dvi dienos
    for d in days:  # siurblį kasdien paleidžia automatizacija, ne žmogus
        at = d.replace(hour=9)
        entries.append({"time": at.astimezone(timezone.utc).isoformat(), "event": "automation_command",
                        "text": "įjunk siurblį"})
        entries.append(entry(at, "įjunk siurblį", tool="vacuum", action="start"))
    write_log(log, entries)
    assert find_habits(read_entries(log, MONDAY - timedelta(days=30)), MONDAY.date()) == []


class Offers:
    """Automations.propose pakaitalas."""

    def __init__(self):
        self.items = []

    def __call__(self, source, question, run, kind="suggestion", on_answer=None, command=""):
        self.items.append({"source": source, "question": question, "run": run, "on_answer": on_answer})


def make_initiative(tmp_path, at: datetime, home=None, **kw):
    clock = {"now": at}
    ran = []

    def run_tool(name, args, phrase):
        ran.append((name, args, phrase))
        write_log(tmp_path / "actions.jsonl", [entry(clock["now"], phrase, tool=name, via="initiative", **args)])
        return "Įjungiu televizorių."

    memory = kw.pop("memory", None) or Memory(tmp_path / "data" / "memory.json")
    offers = Offers()
    ann = Announcer()
    ini = Initiative(tmp_path / "data", tmp_path / "actions.jsonl", memory, propose=offers, announcer=ann,
                     run_tool=run_tool, now=lambda: clock["now"], home=lambda: home, **kw)
    return ini, offers, ran, clock, ann


def test_habit_offer_at_usual_time_once_a_day(tmp_path):
    write_log(tmp_path / "actions.jsonl", tv_evenings(last_week_workdays()))
    ini, offers, ran, clock, _ = make_initiative(tmp_path, MONDAY.replace(hour=18))
    ini.tick()
    assert offers.items == []  # dar ne laikas
    clock["now"] = MONDAY.replace(hour=19, minute=31)
    ini.tick()
    assert [o["question"] for o in offers.items] == [
        "Jau 19:31. Paprastai tokiu metu prašai „įjunk televizorių“. Padaryti?"]
    assert offers.items[0]["run"]() == "Įjungiu televizorių."
    assert ran == [("lg_tv", {"action": "on"}, "įjunk televizorių")]
    clock["now"] = MONDAY.replace(hour=19, minute=50)
    ini.tick()
    assert len(offers.items) == 1  # tą pačią dieną antrą kartą nesiūlo


def test_no_offer_when_already_done_away_or_weekend(tmp_path):
    write_log(tmp_path / "actions.jsonl", tv_evenings(last_week_workdays()))
    ini, offers, _, clock, _ = make_initiative(tmp_path, MONDAY.replace(hour=19, minute=31), home=False)
    ini.tick()
    assert offers.items == []  # ne namie
    ini.home = lambda: True
    clock["now"] = (MONDAY + timedelta(days=5)).replace(hour=19, minute=31)  # šeštadienis
    ini.tick()
    assert offers.items == []
    tuesday = MONDAY + timedelta(days=1)
    write_log(tmp_path / "actions.jsonl", [entry(tuesday.replace(hour=19, minute=0), "įjunk televizorių",
                                                 tool="lg_tv", action="on")])
    clock["now"] = tuesday.replace(hour=19, minute=31)
    ini.tick()
    assert offers.items == []  # šiandien jau įjungei


def test_two_declines_snooze_and_mute_last(tmp_path):
    write_log(tmp_path / "actions.jsonl", tv_evenings(last_week_workdays()))
    ini, offers, _, clock, _ = make_initiative(tmp_path, MONDAY.replace(hour=19, minute=31))
    ini.tick()
    assert offers.items[-1]["on_answer"](False) is None
    clock["now"] = (MONDAY + timedelta(days=1)).replace(hour=19, minute=31)
    ini.tick()
    assert offers.items[-1]["on_answer"](False) == "Gerai. Dvi savaites to nesiūlysiu."
    clock["now"] = (MONDAY + timedelta(days=2)).replace(hour=19, minute=31)
    ini.tick()
    assert len(offers.items) == 2
    assert ini.snapshot()["habits"][0]["muted"] is True
    assert ini.mute_last() == "Gerai, to daugiau nesiūlysiu."
    # Būsena išlieka perkrovus
    again = Initiative(tmp_path / "data", tmp_path / "actions.jsonl", ini.memory, now=lambda: clock["now"])
    assert next(iter(again.state["habits"].values()))["muted"] is True


def test_accepts_suggest_automation_and_off_switch(tmp_path):
    write_log(tmp_path / "actions.jsonl", tv_evenings(last_week_workdays()))
    ini, offers, _, clock, _ = make_initiative(tmp_path, MONDAY.replace(hour=19, minute=31))
    notes = []
    for day in range(3):
        clock["now"] = (MONDAY + timedelta(days=day)).replace(hour=19, minute=31)
        ini.tick()
        notes.append(offers.items[-1]["on_answer"](True))
    assert notes[:2] == [None, None]
    assert notes[2] == "Jei nori, sakyk „darbo dienomis 19:35 įjunk televizorių“, ir darysiu tai pats, neklausdamas."
    assert ini.run("off").startswith("Gerai, nieko pats nebesiūlysiu")
    clock["now"] = (MONDAY + timedelta(days=3)).replace(hour=19, minute=31)
    ini.tick()
    assert len(offers.items) == 3
    assert "Pasiūlymai dabar išjungti" in ini.habits_text()
    assert "darbo dienomis apie 19:35 prašai „įjunk televizorių“" in ini.habits_text()


def test_offer_answered_through_automations(tmp_path):
    """Tikras kelias: Automations.propose -> pranešimas su offer -> „taip“ balsu įvykdo veiksmą."""
    write_log(tmp_path / "actions.jsonl", tv_evenings(last_week_workdays()))
    ann = Announcer()
    autos = Automations(tmp_path / "data" / "automations.json", ann, config_path=None)
    ini, _, ran, _, _ = make_initiative(tmp_path, MONDAY.replace(hour=19, minute=31))
    ini.propose = autos.propose
    ini.tick()
    item = ann.since(0)["items"][-1]
    assert item["kind"] == "suggestion" and "offer" in item
    assert autos.handle_answer("taip") == "Įjungiu televizorių."
    assert ran == [("lg_tv", {"action": "on"}, "įjunk televizorių")]
    assert autos.answer_offer(item["offer"], True) == "Šis pasiūlymas jau nebegalioja."


@pytest.mark.parametrize("text,action", [
    ("Jarvis, kokie mano įpročiai?", "habits"),
    ("nesiūlyk to daugiau", "mute_last"),
    ("Jarvis, išjunk pasiūlymus", "off"),
    ("įjunk pasiūlymus", "on"),
])
def test_voice_commands(tmp_path, text, action):
    ini, *_ = make_initiative(tmp_path, MONDAY)
    assert ini.match(text) == ("initiative", {"action": action})


def test_no_voice_match_for_other_commands(tmp_path):
    ini, *_ = make_initiative(tmp_path, MONDAY)
    assert ini.match("įjunk televizorių") is None


# ---------------- pomėgiai ir kalendorius ----------------

@dataclass(frozen=True)
class Ev:
    start: datetime
    title: str

    @property
    def key(self) -> str:
        return f"{self.start.isoformat()}|{self.title}"


class FakeCalendar:
    configured = True

    def __init__(self, events):
        self.events = events

    def starting_soon(self, minutes):
        return self.events


def test_interest_event_offers_tv(tmp_path):
    now = MONDAY.replace(hour=18, minute=42)
    memory = Memory(tmp_path / "memory.json")
    memory.remember("Vakarais žiūri Žalgirio rungtynes")
    cal = FakeCalendar([Ev(now + timedelta(minutes=18), "Žalgiris – Rytas"), Ev(now, "Dantistas")])
    ini, offers, ran, _, ann = make_initiative(tmp_path, now, memory=memory, calendar=cal, tv_ready=lambda: True)
    ini.tick()
    assert [o["question"] for o in offers.items] == ["Po 18 minučių prasideda Žalgiris – Rytas. Įjungti televizorių?"]
    offers.items[0]["run"]()
    assert ran == [("lg_tv", {"action": "on"}, "įjunk televizorių")]
    ini.tick()
    assert len(offers.items) == 1  # apie tą patį įvykį – tik kartą


def test_interest_without_tv_just_announces(tmp_path):
    now = MONDAY.replace(hour=18)
    memory = Memory(tmp_path / "memory.json")
    memory.remember("Mėgsta Imagine Dragons")
    cal = FakeCalendar([Ev(now + timedelta(minutes=20), "Imagine Dragons koncertas")])
    ini, offers, _, _, ann = make_initiative(tmp_path, now, memory=memory, calendar=cal)
    ini.tick()
    assert offers.items == []
    assert [i["text"] for i in ann.since(0)["items"]] == ["Po 20 minučių prasideda Imagine Dragons koncertas."]


# ---------------- gimtadieniai ----------------

def test_birthday_parsing():
    assert birthday("Mama vardu Rasa, gimtadienis gegužės 3") == (5, 3)
    assert birthday("Brolio Tomo gimtadienis 12-24") == (12, 24)
    assert birthday("Mėgsta gegužės 3 dieną") is None


def test_birthday_reminders(tmp_path):
    memory = Memory(tmp_path / "memory.json")
    memory.remember("Mama vardu Rasa, gimtadienis gruodžio 15")
    ini, _, _, clock, ann = make_initiative(tmp_path, MONDAY.replace(hour=7), memory=memory)
    ini.tick()
    assert ann.since(0)["items"] == []  # per anksti
    clock["now"] = MONDAY.replace(hour=10)
    ini.tick()
    ini.tick()
    assert [i["text"] for i in ann.since(0)["items"]] == [
        "Rytoj gimtadienis: Mama vardu Rasa, gimtadienis gruodžio 15."]


# ---------------- svarbūs laiškai ----------------

def test_mail_importance(tmp_path):
    memory = Memory(tmp_path / "memory.json")
    memory.remember("Brolis Tomas gyvena Kaune")
    assert mail_importance(memory, "Tomas Petraitis", "Labas") == "person"
    assert mail_importance(memory, "Swedbank", "Skubu: sąskaita apmokėjimui") == "urgent"
    assert mail_importance(memory, "Kaunas Info", "Naujienlaiškis") is None


def test_google_announces_important_mail_even_without_regular_checks(tmp_path):
    memory = Memory(tmp_path / "memory.json")
    memory.remember("Brolis Tomas")
    g = make_gmail({1: raw_mail("a@b.lt", "Senas")})
    ann = Announcer()
    google = Google(Calendar([]), g, announcer=ann)  # JARVIS_GMAIL_CHECK=0
    google.important = lambda m: mail_importance(memory, m.sender, m.subject)
    google.tick()
    g.imap.mails[4] = raw_mail("Tomas <tomas@b.lt>", "Sveikas")
    g.imap.mails[5] = raw_mail("Reklama <info@b.lt>", "Akcija")
    google._last_mail_check = None
    google.tick()
    assert [(i["text"], i["kind"]) for i in ann.since(0)["items"]] == [
        ("Gavai svarbų laišką nuo Tomas: Sveikas.", "important_mail")]


# ---------------- serveris ----------------

def test_server_habits_endpoint_and_voice(tmp_path):
    client = TestClient(create_app(make_settings(tmp_path), brain=object()))
    assert client.get("/habits").status_code == 401
    assert client.get("/habits", headers=AUTH).json() == {"enabled": True, "habits": []}
    r = client.post("/command", json={"text": "Jarvis, kokie mano įpročiai?"}, headers=AUTH)
    assert r.json()["reply"].startswith("Kol kas įpročių nepastebėjau")
    r = client.post("/command", json={"text": "išjunk pasiūlymus"}, headers=AUTH)
    assert r.json()["reply"].startswith("Gerai, nieko pats nebesiūlysiu")
    assert client.get("/habits", headers=AUTH).json()["enabled"] is False
