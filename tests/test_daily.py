from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from jarvis.daily import Daily
from jarvis.lt import degrees, duration_after, locative, nominatives, plural
from jarvis.memory import Memory
from jarvis.reminders import Announcer, Reminders, parse_reminder
from jarvis.server import create_app
from jarvis.tools.launch_app import AppLauncher
from jarvis.weather import FORECAST_URL, GEOCODE_URL, Weather

from .test_jarvis import TOKEN, Recorder, make_settings

TZ = timezone(timedelta(hours=2))
NOW = datetime(2026, 12, 14, 9, 36, tzinfo=TZ)


class Clock:
    def __init__(self, now=NOW):
        self.value = now

    def __call__(self):
        return self.value


FORECAST = {
    "current": {"temperature_2m": -2.6, "apparent_temperature": -7.1, "weather_code": 3},
    "daily": {
        "weather_code": [3, 73, 0],
        "temperature_2m_min": [-5.2, -4.0, -8.0],
        "temperature_2m_max": [-1.0, 0.4, -3.0],
        "precipitation_probability_max": [10, 80, 0],
    },
}


def fake_fetch(calls):
    def fetch(url, params):
        calls.append((url, dict(params)))
        if url == GEOCODE_URL:
            known = {"Vilnius": (54.69, 25.28), "Kaunas": (54.9, 23.9)}
            if params["name"] in known:
                lat, lon = known[params["name"]]
                return {"results": [{"latitude": lat, "longitude": lon, "name": params["name"]}]}
            return {}
        assert url == FORECAST_URL
        return FORECAST
    return fetch


@pytest.fixture
def daily(tmp_path):
    clock = Clock()
    calls = []
    d = Daily(tmp_path, weather=Weather("Vilnius", fetch=fake_fetch(calls)), now=clock)
    d.clock_ = clock
    d.calls = calls
    return d


def run(d: Daily, text: str) -> str:
    found = d.match(text)
    assert found, text
    tools = {t.name: t for t in d.tools()}
    return tools[found[0]].run(found[1])


# ---------- lietuvių kalba ----------

def test_plural_forms():
    assert [plural(n, "a", "b", "c") for n in (1, 2, 5, 10, 11, 12, 21, 22, 25)] == list("abbcccabb")
    assert plural(1, "minutė", "minutės", "minučių") == "minutė"
    assert plural(3, "minutė", "minutės", "minučių") == "minutės"
    assert plural(15, "minutė", "minutės", "minučių") == "minučių"
    assert plural(21, "minutė", "minutės", "minučių") == "minutė"
    assert duration_after(20 * 60) == "po 20 minučių"
    assert duration_after(60) == "po 1 minutės"
    assert duration_after(90 * 60) == "po 1 valandos ir 30 minučių"
    assert duration_after(90) == "po 1 minutės ir 30 sekundžių"
    assert degrees(-2.6) == "minus 3 laipsniai"
    assert degrees(0.2) == "0 laipsnių"


def test_city_cases():
    assert locative("Vilnius") == "Vilniuje"
    assert locative("Kaunas") == "Kaune"
    assert locative("Klaipėda") == "Klaipėdoje"
    assert locative("Šiauliai") == "Šiauliuose"
    assert nominatives("Kaune")[0] == "Kaunas"
    assert nominatives("Vilniuje")[0] == "Vilnius"
    assert nominatives("Klaipėdoje")[0] == "Klaipėda"


# ---------- priminimai ----------

@pytest.mark.parametrize("text,minutes,message", [
    ("Jarvis, primink po 20 minučių išjungti orkaitę", 20, "išjungti orkaitę"),
    ("primink po 20 min išjungti orkaitę", 20, "išjungti orkaitę"),
    ("primink išjungti orkaitę po pusvalandžio", 30, "išjungti orkaitę"),
    ("primink po valandos ir 30 minučių pažiūrėti pyragą", 90, "pažiūrėti pyragą"),
    ("primink po dvidešimt penkių minučių atsikelti", 25, "atsikelti"),
    ("laikmatis 5 minutėms", 5, ""),
    ("Nustatyk laikmatį dešimčiai minučių", 10, ""),
    ("užvesk laikmatį 10 min", 10, ""),
])
def test_parse_relative(text, minutes, message):
    p = parse_reminder(text, NOW)
    assert p is not None and p.relative
    assert p.at - NOW == timedelta(minutes=minutes)
    assert p.message == message


@pytest.mark.parametrize("text,at,message", [
    ("Primink 18:30 paskambinti mamai", datetime(2026, 12, 14, 18, 30, tzinfo=TZ), "paskambinti mamai"),
    ("primink rytoj nupirkti pieno", datetime(2026, 12, 15, 9, 0, tzinfo=TZ), "nupirkti pieno"),
    ("primink rytoj 9 val. nuvežti mašiną", datetime(2026, 12, 15, 9, 0, tzinfo=TZ), "nuvežti mašiną"),
    ("primink 7 vakaro treniruotę", datetime(2026, 12, 14, 19, 0, tzinfo=TZ), "treniruotę"),
    ("pažadink mane 7 ryto", datetime(2026, 12, 15, 7, 0, tzinfo=TZ), "Laikas keltis"),
    ("primink 8:15 išgerti vaistus", datetime(2026, 12, 15, 8, 15, tzinfo=TZ), "išgerti vaistus"),  # jau praėjo
])
def test_parse_absolute(text, at, message):
    p = parse_reminder(text, NOW)
    assert p is not None and not p.relative
    assert p.at == at
    assert p.message == message


@pytest.mark.parametrize("text", ["primink kas yra Raid", "paleisk Raid", "kita daina", "laikmatis", "primink"])
def test_not_a_reminder(text):
    assert parse_reminder(text, NOW) is None


def test_reminder_fires_and_survives_restart(tmp_path):
    clock = Clock()
    ann = Announcer()
    r = Reminders(tmp_path / "r.json", ann, clock)
    r.add(NOW + timedelta(minutes=20), "išjungti orkaitę")
    r.add(NOW + timedelta(minutes=5), "", timer=True)

    # perkrautas serveris – priminimai išlieka
    clock.value = NOW + timedelta(minutes=6)
    r2 = Reminders(tmp_path / "r.json", ann, clock)
    assert r2.fire_due() == ["5 minučių laikmatis baigėsi."]
    assert r2.fire_due() == []
    clock.value = NOW + timedelta(minutes=20, seconds=1)
    assert r2.fire_due() == ["Primenu: išjungti orkaitę."]
    assert [i["text"] for i in ann.since(0)["items"]] == ["5 minučių laikmatis baigėsi.", "Primenu: išjungti orkaitę."]
    assert ann.since(1)["items"][0]["id"] == 2
    assert ann.since(2) == {"last_id": 2, "items": []}


def test_missed_reminder_says_so(tmp_path):
    clock = Clock()
    r = Reminders(tmp_path / "r.json", Announcer(), clock)
    r.add(NOW + timedelta(minutes=10), "paskambinti")
    clock.value = NOW + timedelta(hours=1)
    assert r.fire_due() == ["Praleistas priminimas, turėjo būti 9:46. Primenu: paskambinti."]


def test_voice_reminder_flow(daily):
    assert run(daily, "Jarvis, primink po 20 minučių išjungti orkaitę") == "Gerai, priminsiu po 20 minučių."
    assert run(daily, "Primink 18:30 paskambinti mamai") == "Gerai, priminsiu 18:30."
    assert run(daily, "primink rytoj nupirkti pieno") == "Gerai, priminsiu rytoj 9:00."
    assert run(daily, "laikmatis 5 minutėms") == "Laikmatis nustatytas, baigsis po 5 minučių."
    assert run(daily, "kokie mano priminimai").startswith("Turi 4 priminimus: po 5 minučių laikmatis; po 20 minučių")
    assert run(daily, "atšauk laikmatį") == "Atšaukiau laikmatį."
    assert run(daily, "atšauk priminimą") == "Atšaukiau priminimą „nupirkti pieno“."
    assert run(daily, "atšauk visus priminimus") == "Atšaukiau visus priminimus (2)."
    assert run(daily, "kokie priminimai") == "Priminimų nėra."


def test_reminder_tool_for_claude(daily):
    tools = {t.name: t for t in daily.tools()}
    assert tools["set_reminder"].definition["strict"] is True
    assert tools["set_reminder"].run({"message": "", "minutes_from_now": 3, "at": ""}).endswith("po 3 minučių.")
    assert tools["set_reminder"].run({"message": "susitikimas", "minutes_from_now": 0, "at": "2026-12-20 10:00"}) \
        == "Gerai, priminsiu gruodžio 20, 10:00."
    with pytest.raises(Exception):
        tools["set_reminder"].run({"message": "x", "minutes_from_now": 0, "at": ""})


# ---------- laikas, orai, santrauka ----------

def test_time_and_date(daily):
    assert run(daily, "Jarvis, kiek valandų?") == "Dabar 9:36."
    assert run(daily, "Kokia šiandien diena?") == "Šiandien pirmadienis, gruodžio 14 diena."


def test_weather_now_and_tomorrow(daily):
    assert run(daily, "Koks oras?") == ("Vilniuje dabar minus 3 laipsniai, jaučiasi kaip minus 7, debesuota. "
                                        "Šiandien nuo minus 5 iki minus 1 laipsnis, kritulių tikimybė 10 procentų.")
    assert run(daily, "Kokie orai rytoj?") == "Rytoj Vilniuje nuo minus 4 iki 0 laipsnių, sninga, kritulių tikimybė 80 procentų."
    assert run(daily, "Ar lis rytoj?").startswith("Rytoj Vilniuje")
    assert run(daily, "Koks oras Kaune?").startswith("Kaune dabar")
    # prognozė atsimenama 10 min, miestas – visam laikui
    assert sum(1 for u, _ in daily.calls if u == FORECAST_URL) == 2


@pytest.mark.parametrize("text", ["kokie orai buvo vakar", "koks oras bus savaitgalį", "ar reikės skėčio",
                                  "paleisk Raid", "koks Raid geriausias čempionas"])
def test_weather_left_to_claude(daily, text):
    assert daily.match(text) is None


def test_morning_summary(daily):
    run(daily, "primink 18:30 paskambinti mamai")
    text = run(daily, "labas rytas")
    assert text.startswith("Labas rytas. Šiandien pirmadienis, gruodžio 14 diena. Vilniuje dabar")
    assert text.endswith("Šiandienos priminimai: 18:30 paskambinti mamai.")


def test_scheduled_morning_once_a_day(tmp_path):
    clock = Clock(NOW.replace(hour=7, minute=59))
    d = Daily(tmp_path, morning_at="08:00", weather=Weather("Vilnius", fetch=fake_fetch([])), now=clock)
    d.scheduler.tick()
    assert d.announcer.since(0)["items"] == []
    clock.value = NOW.replace(hour=8, minute=0, second=3)
    d.scheduler.tick()
    d.scheduler.tick()
    items = d.announcer.since(0)["items"]
    assert len(items) == 1 and items[0]["kind"] == "morning"
    # perkrovus serverį tą pačią dieną nekartojama
    d2 = Daily(tmp_path, morning_at="08:00", weather=Weather("Vilnius", fetch=fake_fetch([])), now=clock)
    d2.scheduler.tick()
    assert d2.announcer.since(0)["items"] == []


# ---------- atmintis ----------

def test_memory_remember_recall_forget(daily):
    assert run(daily, "Prisimink, kad mano mėgstama grupė Imagine Dragons") == "Gerai, įsiminiau."
    assert run(daily, "įsimink: Raid žaidžiu vakarais") == "Gerai, įsiminiau."
    assert run(daily, "ką apie mane žinai") == "Prisimenu: Mano mėgstama grupė Imagine Dragons; Raid žaidžiu vakarais."
    assert "Imagine Dragons" in daily.context()
    assert run(daily, "pamiršk Imagine Dragons") == "Gerai, pamiršau."
    assert "Imagine Dragons" not in daily.context()
    assert run(daily, "pamiršk viską") == "Pamiršau viską, ką žinojau apie tave."


def test_memory_turns_expire(tmp_path):
    t = [1000.0]
    m = Memory(tmp_path / "m.json", clock=lambda: t[0])
    m.add_turn("paleisk YouTube Believer", "Paleidžiu.")
    assert "paleisk YouTube Believer" in m.context()
    assert "paleisk YouTube Believer" in Memory(tmp_path / "m.json", clock=lambda: t[0]).context()
    t[0] += 31 * 60
    assert m.context() == ""


# ---------- serveris ----------

class ContextBrain:
    def __init__(self):
        self.context = None
        self.seen = []

    def handle(self, text):
        from jarvis.brain import Reply

        self.seen.append(self.context())
        return Reply("Atsakymas.")


def test_server_memory_reminders_and_announcements(tmp_path, apps):
    brain = ContextBrain()
    clock = Clock()
    d = Daily(tmp_path / "data", weather=Weather("Vilnius", fetch=fake_fetch([])), now=clock)
    app = create_app(make_settings(tmp_path), brain=brain, launcher=Recorder().launcher(apps), daily=d)
    c = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})

    r = c.post("/command", json={"text": "Jarvis, primink po 20 minučių išjungti orkaitę"})
    assert r.json()["reply"] == "Gerai, priminsiu po 20 minučių."
    assert r.json()["actions"][0]["tool"] == "set_reminder"

    # Claude mato paskutinį pokalbį ir kasdienius įrankius
    c.post("/command", json={"text": "papasakok anekdotą"})
    assert "primink po 20 minučių" in brain.seen[0] and "set_reminder" in brain.seen[0]

    assert c.get("/announcements").json() == {"last_id": 0, "items": []}
    clock.value = NOW + timedelta(minutes=21)
    d.scheduler.tick()
    items = c.get("/announcements", params={"after": 0}).json()["items"]
    assert [i["text"] for i in items] == ["Primenu: išjungti orkaitę."]
    assert c.get("/announcements", params={"after": items[0]["id"]}).json()["items"] == []
    assert TestClient(app).get("/announcements").status_code == 401


def test_claude_gets_daily_tools(tmp_path, apps):
    d = Daily(tmp_path / "data", weather=Weather("Vilnius", fetch=fake_fetch([])), now=Clock())
    app = create_app(make_settings(tmp_path), brain=ContextBrain(), launcher=Recorder().launcher(apps), daily=d)
    assert app.state.daily is d
    c = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    r = c.post("/command", json={"text": "Jarvis, kiek valandų?"}).json()
    assert r["reply"] == "Dabar 9:36." and r["actions"][0]["via"] == "router"
