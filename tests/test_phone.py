from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from jarvis.phone import ONLINE_S, Phone
from jarvis.quick import QuickCommands
from jarvis.reminders import Announcer
from jarvis.server import create_app

from .test_jarvis import TOKEN, make_settings

AUTH = {"Authorization": f"Bearer {TOKEN}"}
PHONE = {**AUTH, "X-Jarvis-Source": "phone"}


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_unseen_phone(tmp_path):
    phone = Phone(tmp_path / "phone.json", Announcer())
    assert phone.status() == {"seen": False, "online": False}


def test_report_then_goes_offline_and_survives_restart(tmp_path):
    clock = Clock()
    phone = Phone(tmp_path / "phone.json", Announcer(), clock=clock)
    st = phone.report(84, True, True)
    assert st["online"] and st["battery"] == 84 and st["charging"] is True and st["home"] is True
    clock.t += ONLINE_S + 1
    st = phone.status()
    assert st["seen"] and not st["online"] and st["ago_s"] == round(ONLINE_S + 1)
    # Įkrovimo pasikeitimas išsaugomas iškart: po serverio paleidimo iš naujo matome paskutinę būseną
    again = Phone(tmp_path / "phone.json", Announcer(), clock=clock)
    assert again.status()["battery"] == 84 and again.status()["seen"]


def test_ring_sends_phone_only_announcement(tmp_path):
    ann = Announcer()
    phone = Phone(None, ann)
    assert "neprisijungęs" in phone.ring()
    items = ann.since(0, "phone")["items"]
    assert items[-1]["kind"] == "find_phone" and items[-1]["only"] == "phone"
    assert ann.since(0, "pc")["items"] == []  # kompiuterio balso klientas to netaria
    phone.seen()
    assert phone.ring() == "Telefonas skamba." and phone.status()["ringing"] is True


def test_quick_phrase_finds_phone():
    q = QuickCommands()
    for text in ("Jarvis, surask telefoną", "kur mano telefonas", "paskambink į telefoną"):
        assert q.match(text) == ("find_phone", {})


def test_endpoints_and_hud_data(tmp_path):
    c = TestClient(create_app(make_settings(tmp_path), brain=SimpleNamespace(handle=None)))
    assert c.get("/hud/data", headers=AUTH).json()["phone"] == {"seen": False, "online": False}
    # Bet kuri telefono užklausa reiškia, kad programėlė gyva
    c.get("/health", headers=PHONE)
    assert c.get("/hud/data", headers=AUTH).json()["phone"]["online"] is True
    assert c.post("/phone/status", json={"battery": 150}, headers=PHONE).status_code == 422
    r = c.post("/phone/status", json={"battery": 42, "charging": False}, headers=PHONE)
    assert r.status_code == 200 and r.json()["battery"] == 42
    phone = c.get("/hud/data", headers=AUTH).json()["phone"]
    assert phone["battery"] == 42 and phone["charging"] is False
    # Neteisingas slaptažodis: telefonas nelaikomas matytu
    assert c.post("/phone/status", json={"battery": 1}, headers={"X-Jarvis-Source": "phone"}).status_code == 401

    r = c.post("/phone/ring", headers=AUTH)
    assert r.json()["text"] == "Telefonas skamba."
    items = c.get("/announcements", headers=PHONE).json()["items"]
    assert any(i["kind"] == "find_phone" for i in items)
    # HUD mygtukas siunčia komandą „surask telefoną“: ji vykdoma be AI
    out = c.post("/command", json={"text": "surask telefoną"}, headers=AUTH).json()
    assert out["reply"] == "Telefonas skamba."


def test_hud_has_phone_row(tmp_path):
    c = TestClient(create_app(make_settings(tmp_path), brain=SimpleNamespace(handle=None)))
    html = c.get("/hud").text
    assert "phoneRow(p)" in html and 'data-cmd="surask telefoną"' in html


def test_hud_shows_phone_row_without_server_data(tmp_path):
    """Senas serveris be „phone“ dalies: eilutė vis tiek matoma su patarimu paleisti iš naujo."""
    c = TestClient(create_app(make_settings(tmp_path), brain=SimpleNamespace(handle=None)))
    html = c.get("/hud").text
    assert "paleiskite Jarvis serverį iš naujo" in html
