from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from jarvis.daily import Daily
from jarvis.dashboard import Dashboard
from jarvis.google import Event
from jarvis.notes import Notes
from jarvis.pc_health import PcHealth
from jarvis.server import create_app
from jarvis.tools.base import ToolError
from jarvis.weather import Weather

from .test_daily import fake_fetch
from .test_jarvis import TOKEN, make_settings
from .test_pc_health_guard import FakeProbe

TZ = timezone(timedelta(hours=2))
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=TZ)
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeCalendar:
    configured = True

    def __init__(self):
        self.calls = 0

    def events(self, start, end):
        self.calls += 1
        return [
            Event(NOW - timedelta(hours=2), NOW - timedelta(hours=1), "Jau praėjo"),
            Event(NOW + timedelta(days=1), NOW + timedelta(days=1, hours=1), "Dantistas", location="Žirmūnų g."),
            Event(NOW + timedelta(hours=1), NOW + timedelta(hours=2), "Susitikimas"),
            Event(NOW.replace(hour=0), NOW.replace(hour=0) + timedelta(days=1), "Gimtadienis", all_day=True),
        ]


class FakeVacuum:
    name = "Siurbikas"
    configured = True

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = 0

    def state(self):
        self.calls += 1
        if self.fail:
            raise ToolError("nepasiekiamas")
        return "valo", 76


class FakeGuard:
    def status(self):
        return {"armed": True, "events": [{"time": "10:00"}]}


def make_dash(tmp_path, vacuum=None, tv_ip="192.168.1.5", tv_on=True, calendar=None):
    weather = Weather("Vilnius", fetch=fake_fetch([]))
    google = SimpleNamespace(calendar=calendar) if calendar else None
    daily = Daily(tmp_path, weather=weather, now=lambda: NOW, google=None)
    daily.google = google
    notes = Notes(tmp_path / "notes.json", now=lambda: NOW)
    health = PcHealth(FakeProbe(), None, clock=Clock(), now=lambda: NOW.replace(tzinfo=None))
    tv = SimpleNamespace(configured=bool(tv_ip), ip=tv_ip)
    clock = Clock()
    dash = Dashboard(daily, notes, health, vacuum or FakeVacuum(), tv, FakeGuard(), clock=clock,
                     now=lambda: NOW, tv_online=lambda ip: tv_on)
    dash.test_clock = clock
    return dash


def test_snapshot_has_every_part(tmp_path):
    dash = make_dash(tmp_path, calendar=FakeCalendar())
    dash.daily.reminders.add(NOW + timedelta(minutes=30), "Paskambinti Tomui")
    dash.notes.add_note("Wi-Fi slaptažodis ant šaldytuvo")
    dash.notes.add_items("pirkinių", ["pienas", "duona"])
    data = dash.snapshot()

    assert data["weather"]["city"] == "Vilnius"
    assert data["weather"]["now"]["temp"] == -2.6 and data["weather"]["now"]["desc"] == "debesuota"
    assert [d["hi"] for d in data["weather"]["days"]] == [-1.0, 0.4, -3.0]

    titles = [e["title"] for e in data["calendar"]["events"]]
    assert titles == ["Gimtadienis", "Susitikimas", "Dantistas"]  # be praėjusių, visos dienos – pirma

    assert data["reminders"]["count"] == 1 and data["reminders"]["items"][0]["text"] == "Paskambinti Tomui"
    assert data["notes"]["notes"][0]["text"].startswith("Wi-Fi")
    assert data["notes"]["lists"][0]["items"] == ["pienas", "duona"]

    pc = data["pc"]
    assert pc["cpu"] == 12.0 and pc["ram"] == 48.0 and pc["cpu_temp"] == 55.0
    assert pc["disks"][0]["drive"] == "C" and pc["defender"] is True and pc["antivirus"] == "Defender"

    assert data["devices"]["vacuum"] == {"name": "Siurbikas", "online": True, "state": "valo", "battery": 76}
    assert data["devices"]["tv"]["online"] is True
    assert data["guard"] == {"armed": True, "events": 1}


def test_unconfigured_and_failing_parts_do_not_break_others(tmp_path):
    dash = make_dash(tmp_path, vacuum=FakeVacuum(fail=True), tv_ip="")
    data = dash.snapshot()
    assert data["calendar"] == {"configured": False, "events": []}
    assert data["devices"]["vacuum"]["online"] is False
    assert data["devices"]["tv"] == {"configured": False}
    assert data["weather"]["now"]["temp"] == -2.6


def test_slow_parts_are_cached_then_refreshed(tmp_path):
    vac = FakeVacuum()
    dash = make_dash(tmp_path, vacuum=vac)
    dash.snapshot()
    dash.snapshot()
    assert vac.calls == 1  # 30 s dar šviežia
    dash.test_clock.t += 31
    dash.snapshot()  # grąžina seną ir atnaujina fone
    dash._pool.shutdown(wait=True)
    assert vac.calls == 2


def test_expire_forces_refresh(tmp_path):
    vac = FakeVacuum()
    dash = make_dash(tmp_path, vacuum=vac)
    dash.snapshot()
    dash.expire("devices")
    dash.snapshot()
    dash._pool.shutdown(wait=True)
    assert vac.calls == 2


def test_hud_data_endpoint_needs_token_and_returns_parts(tmp_path):
    settings = make_settings(tmp_path)
    weather = Weather("Vilnius", fetch=fake_fetch([]))
    daily = Daily(tmp_path / "data", weather=weather)
    health = PcHealth(FakeProbe(), None)
    c = TestClient(create_app(settings, brain=SimpleNamespace(handle=None), daily=daily, health=health))
    assert c.get("/hud/data").status_code == 401
    r = c.get("/hud/data", headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    for key in ("weather", "calendar", "reminders", "notes", "pc", "devices", "guard"):
        assert key in body
    assert body["weather"]["now"]["temp"] == -2.6
    assert body["devices"]["vacuum"]["configured"] is False


def test_hud_page_has_panels(tmp_path):
    c = TestClient(create_app(make_settings(tmp_path), brain=SimpleNamespace(handle=None)))
    html = c.get("/hud").text
    assert "/hud/data" in html and 'id="cWeather"' in html and 'id="cPc"' in html


def test_device_buttons_are_known_commands(tmp_path):
    """Skydelio mygtukų komandos turi būti atpažįstamos be AI."""
    from jarvis.tv import LgTv
    from jarvis.vacuum import Vacuum

    vac = Vacuum("1.2.3.4", "0" * 32, data_dir=tmp_path)
    tv = LgTv("1.2.3.5", data_dir=tmp_path)
    assert vac.match("įjunk siurblį") is not None
    assert vac.match("siurbly, grįžk į bazę") is not None
    assert tv.match("įjunk televizorių") is not None
    assert tv.match("išjunk televizorių") is not None


class FlakyFetch:
    """Orų fetch, kuris lūžta, kol fail=True (pvz. AVG/SSL ar trumpas tinklo trūkis)."""

    def __init__(self):
        self.fail = False
        self.calls = 0
        self.ok = fake_fetch([])

    def __call__(self, url, params):
        self.calls += 1
        if self.fail:
            import httpx

            raise httpx.ConnectError("CERTIFICATE_VERIFY_FAILED")
        return self.ok(url, params)


def make_weather_dash(tmp_path, fetch):
    dash = make_dash(tmp_path)
    dash.daily.weather = Weather("Vilnius", fetch=fetch, clock=dash.test_clock)
    return dash


def test_weather_error_is_retried_soon_not_after_ten_minutes(tmp_path):
    fetch = FlakyFetch()
    fetch.fail = True
    dash = make_weather_dash(tmp_path, fetch)
    assert "error" in dash.snapshot()["weather"]
    fetch.fail = False
    dash.test_clock.t += 31  # ne 600 s
    dash.snapshot()  # pradeda atnaujinti fone
    dash._pool.shutdown(wait=True)
    assert dash._cache["weather"][1]["now"]["temp"] == -2.6


def test_weather_failure_keeps_last_good_data(tmp_path):
    fetch = FlakyFetch()
    dash = make_weather_dash(tmp_path, fetch)
    assert dash.snapshot()["weather"]["now"]["temp"] == -2.6
    fetch.fail = True
    dash.test_clock.t += 601
    dash.snapshot()
    dash._pool.shutdown(wait=True)
    assert dash._cache["weather"][1]["now"]["temp"] == -2.6  # rodom paskutinius gerus, ne klaidą


def test_weather_http_get_retries_transport_errors(monkeypatch):
    import httpx

    from jarvis import weather

    calls = []

    def fake_get(url, params, timeout):
        calls.append(url)
        if len(calls) < 3:
            raise httpx.ConnectError("trūkis")
        return httpx.Response(200, json={"ok": True}, request=httpx.Request("GET", url))

    monkeypatch.setattr(weather.httpx, "get", fake_get)
    assert weather._http_get("https://x", {}, pause=0) == {"ok": True}
    assert len(calls) == 3
