from __future__ import annotations

import base64
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jarvis.files import FileFinder
from jarvis.jobs import JobWatcher
from jarvis.notes import Notes
from jarvis.push import Ntfy, _rfc2047
from jarvis.reminders import Announcer
from jarvis.server import create_app
from jarvis.vacuum import VacuumWatcher

from .test_jarvis import TOKEN, make_settings

AUTH = {"Authorization": f"Bearer {TOKEN}"}


def run(notes: Notes, text: str) -> str:
    found = notes.match(text)
    assert found, text
    name, args = found
    return {t.name: t for t in notes.tools()}[name].run(args)


# ---------- užrašai ir sąrašai ----------

@pytest.fixture
def notes(tmp_path):
    return Notes(tmp_path / "notes.json")


@pytest.mark.parametrize("text, expected", [
    ("Jarvis, užsirašyk, kad rytoj skambinti Tomui", ("note_add", {"text": "rytoj skambinti Tomui"})),
    ("kokie mano užrašai", ("notes_read", {"query": ""})),
    ("ištrink paskutinį užrašą", ("note_delete", {"which": "last"})),
    ("ištrink visus užrašus", ("note_delete", {"which": "all"})),
    ("sukurk pirkinių sąrašą", ("list_create", {"list": "pirkinių"})),
    ("pridėk pieną ir duoną į pirkinių sąrašą", ("list_add", {"list": "pirkinių", "items": ["pieną", "duoną"]})),
    ("į pirkinių sąrašą įdėk sūrį, kiaušinius ir obuolius",
     ("list_add", {"list": "pirkinių", "items": ["sūrį", "kiaušinius", "obuolius"]})),
    ("kas pirkinių sąraše", ("list_show", {"list": "pirkinių"})),
    ("išbrauk pieną iš pirkinių sąrašo", ("list_remove", {"list": "pirkinių", "items": ["pieną"]})),
    ("išvalyk pirkinių sąrašą", ("list_clear", {"list": "pirkinių"})),
    ("reikia nupirkti bananų", ("list_add", {"list": "pirkinių", "items": ["bananų"]})),
    ("ką reikia nupirkti", ("list_show", {"list": "pirkinių"})),
    ("įrašyk Matricą į filmų sąrašą", ("list_add", {"list": "filmų", "items": ["Matricą"]})),
    ("kokie mano sąrašai", ("list_show", {"list": ""})),
])
def test_notes_phrases(notes, text, expected):
    assert notes.match(text) == expected


@pytest.mark.parametrize("text", ["paleisk Raid", "kas yra sąrašas Python kalboje", "koks oras", "prisimink, kad mėgstu kavą"])
def test_not_notes(notes, text):
    assert notes.match(text) is None


def test_shopping_list_flow(notes, tmp_path):
    assert run(notes, "pridėk pieną ir duoną į pirkinių sąrašą") == "Įrašiau į pirkinių sąrašą: pieną ir duoną."
    assert run(notes, "pridėk pieną į pirkinių sąrašą") == "Tai jau yra pirkinių sąraše."
    assert run(notes, "nupirkau pieno") == "Išbraukiau: pieną."
    assert run(notes, "kas pirkinių sąraše") == "Pirkinių sąraše: duoną."
    # Išlieka perkrovus serverį
    again = Notes(tmp_path / "notes.json")
    assert again.show_list("pirkinių") == "Pirkinių sąraše: duoną."
    assert run(again, "išvalyk pirkinių sąrašą") == "Išvaliau pirkinių sąrašą."
    assert again.show_list("pirkinių") == "Pirkinių sąrašas tuščias."


def test_notes_flow(notes):
    assert run(notes, "užsirašyk pirkti dovaną mamai") == "Užsirašiau."
    run(notes, "užsirašyk paskambinti santechnikui")
    assert run(notes, "kokie mano užrašai") == "Turi 2 užrašus: Paskambinti santechnikui; Pirkti dovaną mamai."
    assert run(notes, "ištrink užrašą apie dovaną") == "Ištryniau užrašą „Pirkti dovaną mamai“."
    assert notes.read_notes("dovaną") == "Tokio užrašo neradau."


def test_phone_ops(notes):
    notes.add_items("pirkinių", ["pienas", "duona"])
    state = notes.apply([
        {"op": "list_check", "list": "pirkinių", "text": "pienas", "done": True},
        {"op": "note_add", "text": "iš telefono"},
        {"op": "nesąmonė"},
        {"op": "list_add", "list": "pirkinių"},  # be items – praleidžiama
    ])
    assert state["lists"][0]["items"] == [{"text": "pienas", "done": True}, {"text": "duona", "done": False}]
    assert state["notes"][0]["text"] == "Iš telefono"
    assert notes.show_list("pirkinių") == "Pirkinių sąraše: duona."
    state = notes.apply([{"op": "list_clear_done", "list": "pirkinių"}])
    assert state["lists"][0]["items"] == [{"text": "duona", "done": False}]


def test_notes_endpoints_and_voice(tmp_path):
    client = TestClient(create_app(make_settings(tmp_path), brain=object()))
    r = client.post("/command", json={"text": "Jarvis, pridėk pieną į pirkinių sąrašą"}, headers=AUTH)
    assert r.json()["reply"] == "Įrašiau į pirkinių sąrašą: pieną."
    r = client.post("/notes/ops", json={"ops": [{"op": "list_add", "list": "pirkinių", "items": ["duona"]}]},
                    headers=AUTH)
    assert [i["text"] for i in r.json()["lists"][0]["items"]] == ["pieną", "duona"]
    assert client.get("/notes", headers=AUTH).json()["version"] == r.json()["version"]
    assert client.get("/notes").status_code == 401


# ---------- failai ----------

@pytest.fixture
def finder(tmp_path):
    for f in ["Documents/Ataskaita_2026.pdf", "Downloads/CV Almintas.pdf", "Pictures/Palanga/IMG_1.jpg",
              "Desktop/raid.exe", "Documents/Draudimas/sutartis.pdf", "Documents/node_modules/ataskaita.txt"]:
        p = tmp_path / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    os.utime(tmp_path / "Documents/Ataskaita_2026.pdf", (time.time() - 86400 * 400,) * 2)
    f = FileFinder([tmp_path / d for d in ("Desktop", "Documents", "Downloads", "Pictures")])
    f.opened, f.shown = [], []
    f.opener, f.revealer = f.opened.append, f.shown.append
    return f


def test_find_file(finder):
    found = finder.match("Jarvis, rask failą ataskaitą")
    assert found == ("find_file", {"query": "ataskaitą", "action": "show", "kind": ""})
    reply = finder.find(**found[1])
    assert reply.startswith("Radau „Ataskaita_2026.pdf“ dokumentuose")
    assert [p.name for p in finder.shown] == ["Ataskaita_2026.pdf"]  # node_modules praleidžiama


def test_open_file_never_runs_programs(finder):
    assert "Atidarau „CV Almintas.pdf“" in finder.find("CV", "open")
    assert "Programų nepaleidžiu" in finder.find("raid", "open")
    assert [p.name for p in finder.opened] == ["CV Almintas.pdf"]


def test_find_by_folder_and_kind(finder):
    assert "IMG_1.jpg" in finder.find("nuotrauką Palanga", "none")
    assert "„Draudimas“" in finder.find("draudimas", "none", "aplankas")
    assert finder.find("kažkas", "none") == "Neradau failo „kažkas“."


@pytest.mark.parametrize("text", ["kur yra mano CV", "paleisk Raid", "rask Delfi"])
def test_not_file_command(finder, text):
    assert finder.match(text) is None


# ---------- pranešimai ----------

def test_announcer_image_and_listeners():
    a = Announcer()
    got = []
    a.listeners.append(got.append)
    a.listeners.append(lambda item: 1 / 0)  # sugedęs siuntėjas netrukdo
    item = a.add("Kažkas naudoja kompiuterį!", kind="security", image="/security/photos/x.jpg")
    assert item["image"] == "/security/photos/x.jpg"
    assert "image" not in a.add("Primenu.")
    assert [g["kind"] for g in got] == ["security", "reminder"]


def test_ntfy_sends_lithuanian_title():
    calls = []
    n = Ntfy("jarvis-abc", post=lambda url, **kw: calls.append((url, kw)), background=False, kinds={"vacuum"})
    n({"text": "Siurbikas baigė valyti.", "kind": "vacuum"})
    n({"text": "Labas rytas", "kind": "morning"})  # ne ta rūšis
    assert len(calls) == 1
    url, kw = calls[0]
    assert url == "https://ntfy.sh/jarvis-abc"
    assert kw["content"].decode() == "Siurbikas baigė valyti."
    assert kw["headers"]["Title"] == "Jarvis: Siurblys"
    assert _rfc2047("Rytinė santrauka") == "=?UTF-8?B?" + base64.b64encode("Rytinė santrauka".encode()).decode() + "?="


def test_notify_endpoint(tmp_path):
    client = TestClient(create_app(make_settings(tmp_path), brain=object()))
    assert client.post("/notify", json={"text": "Build baigtas."}, headers=AUTH).status_code == 200
    items = client.get("/announcements", headers=AUTH).json()["items"]
    assert items[-1]["text"] == "Build baigtas." and items[-1]["kind"] == "job"


class FakeVacuum:
    configured = True
    waiting = searching = False
    name = "Siurbikas"

    def __init__(self):
        self.states = []

    def state(self):
        return self.states.pop(0)


def test_vacuum_watcher_reports_finish():
    a, v, t = Announcer(), FakeVacuum(), [0.0]
    w = VacuumWatcher(v, a, clock=lambda: t[0])
    v.states = [("kraunasi bazėje", 100), ("valo", 80), ("valo", 60), ("grįžta į bazę", 40), ("kraunasi bazėje", 39)]
    for _ in range(5):
        w.tick()
        t[0] += 400
    texts = [i["text"] for i in a.since(0)["items"]]
    assert texts == ["Siurbikas baigė valyti ir grįžo į bazę. Baterija 39 %."]


def test_vacuum_watcher_reports_error():
    a, v, t = Announcer(), FakeVacuum(), [0.0]
    w = VacuumWatcher(v, a, clock=lambda: t[0])
    v.states = [("valo", 80), ("turi klaidą", 70)]
    w.tick()
    t[0] += 100
    w.tick()
    assert a.since(0)["items"][0]["kind"] == "vacuum"


def test_job_watcher_downloads(tmp_path):
    a = Announcer()
    part = tmp_path / "filmas.mkv.crdownload"
    part.write_text("x")
    jobs = JobWatcher(a, downloads=tmp_path, processes=set)
    assert jobs.match("Jarvis, pranešk, kai baigsis siuntimas") == ("notify_when_done", {"what": "downloads", "name": ""})
    assert jobs.watch("downloads") == "Gerai, pranešiu, kai baigsis siuntimas (1 failas)."
    jobs.tick()
    assert a.since(0)["items"] == []
    part.unlink()
    jobs.tick()
    assert a.since(0)["items"][0]["text"].startswith("Siuntimas baigtas: filmas.mkv")
    assert jobs.describe() == "Nieko nestebiu."


def test_job_watcher_process():
    a = Announcer()
    running = {"blender.exe", "explorer.exe"}
    jobs = JobWatcher(a, downloads=Path("/nera"), processes=lambda: set(running))
    found = jobs.match("pranešk, kai Blenderis baigs darbą")
    assert found == ("notify_when_done", {"what": "process", "name": "Blenderis"})
    assert jobs.watch(**found[1]) == "Gerai, pranešiu, kai Blenderis baigs darbą."
    jobs.tick()
    running.discard("blender.exe")
    jobs.tick()
    assert a.since(0)["items"][0]["text"].startswith("Blenderis baigė darbą")
    with pytest.raises(Exception):
        jobs.watch("process", "Photoshop")


@pytest.mark.parametrize("text", [
    "Jarvis, užsirašyk, kad rytoj susitikimas",
    "užsirašyk susitikimą su Jonu rytoj",
    "užsirašyk, kad paštas atėjo",
    "pasižymėk, kad kalendorius sugedęs",
])
def test_note_verbs_beat_calendar_and_mail(tmp_path, text):
    # „užsirašyk ... susitikimas“ anksčiau perskaitydavo kalendorių vietoj to, kad užrašytų
    client = TestClient(create_app(make_settings(tmp_path), brain=object()))
    r = client.post("/command", json={"text": text}, headers=AUTH)
    assert r.json()["actions"][0]["tool"] == "note_add"


def test_memory_endpoints_for_phone(tmp_path):
    client = TestClient(create_app(make_settings(tmp_path), brain=object()))
    assert client.get("/memory").status_code == 401
    assert client.get("/memory", headers=AUTH).json()["facts"] == []
    r = client.post("/memory", json={"add": ["mėgsta Imagine Dragons", "Šuo vardu Reksas"]}, headers=AUTH)
    assert r.json()["facts"] == ["Mėgsta Imagine Dragons", "Šuo vardu Reksas"]
    # Pamiršti – tik tiksliai tas faktas (telefonas siunčia tą patį tekstą)
    r = client.post("/memory", json={"forget": ["Mėgsta Imagine Dragons", "nėra tokio"]}, headers=AUTH)
    assert r.json()["facts"] == ["Šuo vardu Reksas"]
    assert client.get("/memory", headers=AUTH).json()["facts"] == ["Šuo vardu Reksas"]
    assert client.get("/memory", headers=AUTH).json()["groups"]["person"] == ["Šuo vardu Reksas"]
