"""Priminimai iš užrašų: data užraše -> „Priminti rytoj 9:00?“."""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from jarvis.automations import Automations
from jarvis.daily import Daily
from jarvis.initiative import Initiative
from jarvis.note_reminders import plan
from jarvis.notes import Notes
from jarvis.server import create_app

from .test_jarvis import TOKEN, make_settings

AUTH = {"Authorization": f"Bearer {TOKEN}"}


def local(*a) -> datetime:
    return datetime(*a).astimezone()


NOW = local(2026, 12, 16, 14, 10)  # trečiadienis


@pytest.mark.parametrize("text,at,message", [
    ("Gruodžio 23 d. – einame į Žalgirio rungtynes su Valencija", (2026, 12, 23, 9, 0),
     "einame į Žalgirio rungtynes su Valencija"),
    ("23 dieną eisim į rungtynes 20:00", (2026, 12, 23, 19, 0), "eisim į rungtynes 20:00"),
    ("rytoj skambinti Tomui", (2026, 12, 17, 9, 0), "skambinti Tomui"),
    ("rytoj 18:30 paskambinti Tomui", (2026, 12, 17, 18, 30), "18:30 paskambinti Tomui"),
    ("rytoj 9 pas gydytoją", (2026, 12, 17, 8, 0), "9 pas gydytoją"),
    ("rytoj 3 kiaušiniai pyragui", (2026, 12, 17, 9, 0), "3 kiaušiniai pyragui"),
    ("penktadienį 3 val. susitikimas", (2026, 12, 18, 14, 0), "3 val. susitikimas"),
    ("kitą pirmadienį grąžinti knygą", (2026, 12, 21, 9, 0), "grąžinti knygą"),
    ("trečiadienį išnešti šiukšles", (2026, 12, 23, 9, 0), "išnešti šiukšles"),
    ("2027-01-05 mokėti už internetą", (2027, 1, 5, 9, 0), "mokėti už internetą"),
    ("2027 m. sausio 5 d. mokėti už internetą", (2027, 1, 5, 9, 0), "mokėti už internetą"),
    ("sausio penktą vakare vakarėlis", (2027, 1, 5, 18, 0), "vakare vakarėlis"),
    ("po 3 dienų patikrinti paštą", (2026, 12, 19, 9, 0), "patikrinti paštą"),
    ("po 2 valandų išimti skalbinius", (2026, 12, 16, 16, 10), "išimti skalbinius"),
    ("šiandien nupirkti gėlių", (2026, 12, 16, 15, 0), "nupirkti gėlių"),
])
def test_plan(text, at, message):
    p = plan(text, NOW, NOW)
    assert p is not None and (p.at, p.message) == (local(*at), message)


@pytest.mark.parametrize("text", [
    "nupirkti pieno", "wifi slaptažodis 20262612", "liko 1 diena", "gruodžio 10 buvo gražu", "vakar skambino Tomas",
    "penktadieniais treniruotė", "gegužės 3 mamos gimtadienis", "šiandien 10:00 susitikimas", "gruodžio 45",
    "kambarys 12, 3 aukštas",
])
def test_no_plan(text):
    assert plan(text, NOW, NOW) is None


def test_relative_words_count_from_when_the_note_was_written():
    assert plan("rytoj skambinti Tomui", NOW, local(2026, 12, 18, 10)) is None
    assert plan("Gruodžio 23 d. rungtynės", NOW, local(2026, 12, 23, 15, 22)).at == local(2026, 12, 23, 16)
    assert plan("Gruodžio 23 d. rungtynės", NOW, local(2026, 12, 23, 22, 30)) is None


# ---------------- iniciatyva ----------------

@pytest.fixture()
def setup(tmp_path):
    clock = {"now": NOW}
    now = lambda: clock["now"]  # noqa: E731
    daily = Daily(tmp_path, now=now)
    autos = Automations(tmp_path / "auto.json", daily.announcer, now=now)
    notes = Notes(tmp_path / "notes.json", now=now)

    def build() -> Initiative:
        init = Initiative(tmp_path, tmp_path / "log.jsonl", daily.memory, propose=autos.propose,
                          announcer=daily.announcer, now=now, notes=notes, reminders=daily.reminders)
        notes.offer_reminder = init.offer_note
        return init

    return clock, daily, autos, notes, build


def test_old_note_offered_once_even_after_restart(setup):
    clock, daily, autos, notes, build = setup
    notes.add_note("Gruodžio 23 d. – einame į Žalgirio rungtynes su Valencija")
    init = build()
    assert init.tick_notes() is None  # ką tik įrašytas: gal klausimas užduodamas pokalbyje
    clock["now"] = local(2026, 12, 23, 15, 22)
    q = init.tick_notes()
    assert q == "Užrašuose yra: „Gruodžio 23 d. – einame į Žalgirio rungtynes su Valencija“. Priminti šiandien 16:00?"
    item = daily.announcer.since(0)["items"][-1]
    assert item["text"] == q
    assert autos.answer_offer(item["offer"], True) == "Gerai, priminsiu 16:00."
    assert daily.reminders.pending()[0].message == "einame į Žalgirio rungtynes su Valencija"
    clock["now"] = local(2026, 12, 23, 17)
    assert build().tick_notes() is None


def test_far_note_waits_until_reminders_allow_it(setup):
    clock, _, _, notes, build = setup
    init = build()
    assert notes.add_and_offer("kovo 20 d. pakeisti padangas") == "Užsirašiau."
    clock["now"] = local(2027, 3, 1, 12)
    assert init.tick_notes().endswith("Priminti kovo 20 d. 9:00?")


def test_no_offer_at_night_when_muted_or_already_set(setup):
    clock, daily, _, notes, build = setup
    init = build()
    notes.add_note("gruodžio 23 d. rungtynės su Valencija")
    clock["now"] = local(2026, 12, 17, 3)
    assert init.tick_notes() is None
    clock["now"] = local(2026, 12, 17, 12)
    daily.reminders.add(local(2026, 12, 23, 18), "Žalgirio rungtynės su Valencija")
    assert init.tick_notes() is None
    assert notes.add_and_offer("rytoj skambinti Tomui").endswith("Priminti rytoj 9:00?")
    init.mute_last()
    assert notes.add_and_offer("rytoj skambinti Rasai") == "Užsirašiau."
    init.set_enabled(True)
    assert "Priminti" in notes.add_and_offer("rytoj skambinti Ievai")
    init.set_enabled(False)
    assert notes.add_and_offer("rytoj skambinti Onai") == "Užsirašiau."


# ---------------- serveris ----------------

@pytest.mark.parametrize("role", ["pc", "cloud"])
def test_voice_note_then_yes(tmp_path, monkeypatch, role):
    from dataclasses import replace

    settings = make_settings(tmp_path)
    if role == "cloud":
        settings = replace(settings, role="cloud")
    daily = Daily(tmp_path, now=lambda: NOW)
    app = create_app(settings, daily=daily, notes=Notes(tmp_path / "notes.json", now=lambda: NOW), brain=object())
    client = TestClient(app)

    def say(text: str) -> str:
        return client.post("/command", json={"text": text}, headers=AUTH).json()["reply"]

    assert say("Užsirašyk, kad rytoj 18 val. susitikimas su Tomu") == "Užsirašiau. Priminti rytoj 17:00?"
    assert not [i for i in daily.announcer.since(0)["items"] if "Priminti" in i["text"]]  # nekartojama atskirai
    assert say("taip") == "Gerai, priminsiu rytoj 17:00."
    assert [r.message for r in daily.reminders.pending()] == ["18 val susitikimas su Tomu"]
    assert say("Užsirašyk, kad poryt nunešti batus") == "Užsirašiau. Priminti poryt 9:00?"
    assert say("ne") == "Gerai, nepriminsiu."
    assert len(daily.reminders.pending()) == 1
