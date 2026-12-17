"""Debesies serveris (JARVIS_ROLE=cloud) ir sinchronizacija su kompiuteriu."""

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from jarvis.cloud import CloudHub, CloudSync, apply_changes, diff, digest, snapshot
from jarvis.config import ConfigError, Settings, load_settings
from jarvis.memory import Memory
from jarvis.notes import Notes
from jarvis.reminders import Announcer, Reminders
from jarvis.server import create_app

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "t" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def parts(path: Path):
    return Memory(path / "memory.json"), Notes(path / "notes.json"), Reminders(path / "reminders.json", Announcer())


class Brain:
    def __init__(self):
        self.asked = []
        self.context = None

    def handle(self, text):
        from jarvis.brain import Reply as BrainReply

        self.asked.append((text, self.context() if self.context else ""))
        return BrainReply("Atsakymas iš debesies.", [])


def cloud_settings(tmp_path) -> Settings:
    return Settings(TOKEN, "api", "m", "0.0.0.0", 8080, ROOT / "config" / "apps.json", tmp_path / "a.jsonl",
                    data_dir=tmp_path / "data", humor=0, role="cloud")


def test_diff_finds_changes_made_in_cloud(tmp_path):
    mem, notes, rem = parts(tmp_path)
    mem.remember("Mėgsta Žalgirį")
    notes.add_items("pirkinių", ["pienas", "duona"])
    base = snapshot(mem, notes, rem)
    mem.remember("Vakarais žiūri krepšinį")
    mem.forget("Žalgirį")
    notes.add_items("pirkinių", ["kiaušiniai"])
    notes.apply([{"op": "list_check", "list": "pirkinių", "text": "pienas", "done": True},
                 {"op": "list_remove", "list": "pirkinių", "items": ["duona"]}])
    notes.add_note("paskambinti mamai")
    rem.add(datetime.now().astimezone() + timedelta(hours=2), "išjungti orkaitę")
    ch = diff(base, snapshot(mem, notes, rem))
    assert ch["memory"] == {"add": ["Vakarais žiūri krepšinį"], "forget": ["Mėgsta Žalgirį"]}
    ops = {o["op"] for o in ch["notes"]}
    assert {"list_add", "list_check", "list_remove", "note_add"} <= ops
    assert [r["message"] for r in ch["reminders"]["add"]] == ["išjungti orkaitę"]


def test_changes_apply_on_pc(tmp_path):
    (tmp_path / "cloud").mkdir()
    (tmp_path / "pc").mkdir()
    cm, cn, cr = parts(tmp_path / "cloud")
    pm, pn, pr = parts(tmp_path / "pc")
    pm.remember("Mėgsta Žalgirį")
    pn.add_items("pirkinių", ["pienas"])
    pn.add_note("senas užrašas")
    hub = CloudHub(tmp_path / "cloud", cm, cn, cr)
    first = hub.pull()
    assert hub.push(snapshot(pm, pn, pr), first["hash"])
    assert cm.all_facts() == ["Mėgsta Žalgirį"]
    # Telefonas be kompiuterio kalbasi su debesimi
    cm.remember("Turi šunį Reksą")
    cn.add_items("pirkinių", ["sviestas"])
    cn.apply([{"op": "note_delete", "id": cn.notes[0].id}])
    cr.add(datetime.now().astimezone() + timedelta(days=1), "nupirkti pieno")
    data = hub.pull()
    apply_changes(data["changes"], pm, pn, pr)
    assert "Turi šunį Reksą" in pm.all_facts()
    assert [i["text"] for i in pn.lists["pirkiniu"].items] == ["pienas", "sviestas"]
    assert pn.notes == []
    assert [r.message for r in pr.items] == ["nupirkti pieno"]
    assert hub.push(snapshot(pm, pn, pr), data["hash"])
    # Po sinchronizacijos abu vienodi ir naujų pakeitimų nėra
    assert digest(snapshot(cm, cn, cr)) == digest(snapshot(pm, pn, pr))
    nothing = hub.pull()["changes"]
    assert not nothing["memory"]["add"] and not nothing["notes"] and not nothing["reminders"]["add"]


def test_push_refused_when_cloud_changed_after_pull(tmp_path):
    cm, cn, cr = parts(tmp_path)
    hub = CloudHub(tmp_path, cm, cn, cr)
    h = hub.pull()["hash"]
    cm.remember("Naujas faktas")
    assert not hub.push({"memory": [], "notes": {"notes": [], "lists": []}, "reminders": []}, h)
    assert cm.all_facts() == ["Naujas faktas"]


def test_cloud_silent_while_pc_online(tmp_path):
    now = [1000.0]
    cm, cn, cr = parts(tmp_path)
    hub = CloudHub(tmp_path, cm, cn, cr, clock=lambda: now[0])

    class Daily:
        pass

    d = Daily()
    d.reminders, d.announcer = cr, cr.announcer
    d.scheduler = type("S", (), {"morning": None})()
    hub.silence_while_pc_online(d)
    cr.items.append(replace_due(cr, -5))
    hub.pull()  # kompiuteris ką tik sinchronizavosi
    assert cr.fire_due() == []
    assert cr.items  # priminimas lieka, jį pasakys kompiuteris
    now[0] += 600  # kompiuteris išjungtas
    assert cr.fire_due()
    assert cr.announcer.since(0)["items"]


def replace_due(rem, seconds):
    from jarvis.reminders import Reminder

    at = datetime.now().astimezone() + timedelta(seconds=seconds)
    return Reminder(1, at.isoformat(timespec="seconds"), "išjungti orkaitę", False, at.isoformat(timespec="seconds"))


def test_pc_sync_client_talks_to_cloud(tmp_path):
    (tmp_path / "cloud").mkdir()
    (tmp_path / "pc").mkdir()
    app = create_app(cloud_settings(tmp_path / "cloud"), brain=Brain())
    cloud = TestClient(app)
    cloud.app.state  # noqa: B018
    pm, pn, pr = parts(tmp_path / "pc")
    pm.remember("Mėgsta Žalgirį")
    sync = CloudSync("https://debesis", TOKEN, pm, pn, pr, client=_Proxy(cloud))
    assert sync.sync_once()
    assert cloud.get("/memory", headers=AUTH).json()["facts"] == ["Mėgsta Žalgirį"]
    cloud.post("/memory", headers=AUTH, json={"add": ["Turi katę"]})
    assert sync.sync_once()
    assert "Turi katę" in pm.all_facts()


class _Proxy:
    """CloudSync klientas, siunčiantis užklausas į TestClient (su slaptažodžiu)."""

    def __init__(self, tc):
        self.tc = tc

    def get(self, url):
        return self.tc.get(url.replace("https://debesis", ""), headers=AUTH)

    def post(self, url, json):
        return self.tc.post(url.replace("https://debesis", ""), headers=AUTH, json=json)


def test_cloud_server_cannot_control_pc(tmp_path):
    brain = Brain()
    c = TestClient(create_app(cloud_settings(tmp_path), brain=brain))
    r = c.post("/command", headers=AUTH, json={"text": "kokia prasmė gyvenimo"})
    assert r.json()["reply"] == "Atsakymas iš debesies."
    assert "debesies serveryje" in brain.asked[0][1]
    assert c.get("/sync/pull", headers=AUTH).status_code == 200
    assert c.get("/sync/pull").status_code == 401
    r = c.post("/command", headers=AUTH, json={"text": "paleisk Raid"})
    assert "išjungtas" in r.json()["reply"].lower() or "nepavyko" in r.json()["reply"].lower()


def test_pc_server_has_no_sync_endpoints(tmp_path):
    s = replace(cloud_settings(tmp_path), role="pc", host="127.0.0.1")
    c = TestClient(create_app(s, brain=Brain()))
    assert c.get("/sync/pull", headers=AUTH).status_code == 404


def test_cloud_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_TOKEN", TOKEN)
    monkeypatch.setenv("JARVIS_ROLE", "cloud")
    monkeypatch.setenv("PORT", "9000")
    monkeypatch.delenv("JARVIS_HOST", raising=False)
    monkeypatch.delenv("JARVIS_PORT", raising=False)
    s = load_settings(tmp_path / "nera.env")
    assert (s.role, s.host, s.port) == ("cloud", "0.0.0.0", 9000)
    monkeypatch.setenv("JARVIS_ROLE", "pc")
    monkeypatch.setenv("JARVIS_CLOUD_URL", "http://nesaugu")
    with pytest.raises(ConfigError):
        load_settings(tmp_path / "nera.env")
