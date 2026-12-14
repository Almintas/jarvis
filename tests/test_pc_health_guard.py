from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from jarvis.guard import MAX_ALERTS, REPEAT_S, Guard
from jarvis.pc_health import GB, PcHealth, Snapshot, _lhm_temps
from jarvis.reminders import Announcer
from jarvis.server import create_app

from .test_jarvis import TOKEN, make_settings

AUTH = {"Authorization": f"Bearer {TOKEN}"}
TZ = timezone(timedelta(hours=2))


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeProbe:
    def __init__(self, snap: Snapshot | None = None, updates=None):
        self.snap = snap or healthy()
        self.upd = updates
        self.update_calls = 0

    def snapshot(self):
        return self.snap

    def updates(self):
        self.update_calls += 1
        return self.upd


def healthy() -> Snapshot:
    return Snapshot(
        disks=[{"mount": "C:\\", "free": 120 * GB, "total": 475 * GB}],
        cpu_temp=55.0, gpu_temp=None, cpu_percent=12.0, ram_percent=48.0,
        battery={"percent": 80, "plugged": True}, defender={"realtime": True, "signature_age": 0},
        disk_health=[{"name": "Samsung SSD", "status": "Healthy"}],
    )


def make_health(snap=None, updates=None, hour=12):
    clock = Clock()
    ann = Announcer(clock=clock)
    h = PcHealth(FakeProbe(snap, updates), ann, clock=clock, now=lambda: datetime(2026, 12, 14, hour, 0))
    return h, ann, clock


# ---------- kompiuterio būklė ----------

def test_healthy_report_is_spoken_lithuanian():
    h, _, _ = make_health()
    text = h.report()
    assert text.startswith("Kompiuteris tvarkingas.")
    assert "procesoriaus apkrova 12 procentų" in text.lower()
    assert "atmintis užimta 48 procentai" in text
    assert "procesorius 55 laipsniai" in text
    assert "C laisva 120 GB iš 475 GB" in text
    assert "Baterija 80 procentų, kraunasi." in text


def test_no_alerts_when_healthy():
    h, ann, _ = make_health()
    assert h.check() == []
    assert ann.since(0)["items"] == []


def test_problems_found():
    s = healthy()
    s.disks = [{"mount": "C:\\", "free": 6 * GB, "total": 475 * GB}]
    s.cpu_temp = 96
    s.battery = {"percent": 9, "plugged": False}
    s.defender = {"realtime": False, "signature_age": 0}
    s.disk_health = [{"name": "WD", "status": "Warning"}]
    h, ann, _ = make_health(s)
    keys = {p.key for p in h.check()}
    assert keys == {"disk:C", "cpu_hot", "battery", "defender", "disk_health:WD"}
    item = ann.since(0)["items"][0]
    assert item["kind"] == "pc_health"
    assert "Diske C liko tik 6 GB vietos." in item["text"]
    assert "Procesorius labai įkaitęs: 96 laipsniai." in item["text"]
    assert "Baterija beveik išsikrovė: 9 procentai." in item["text"]


def test_alert_not_repeated_until_interval():
    s = healthy()
    s.cpu_temp = 95
    h, ann, clock = make_health(s)
    assert len(h.check()) == 1
    clock.t += 60
    assert h.check() == []  # dar per anksti kartoti
    s.cpu_temp = 60
    clock.t += 30 * 60
    assert h.check() == []
    s.cpu_temp = 95  # temperatūra šokinėja: vis tiek ne dažniau nei kas pusvalandį
    assert [p.key for p in h.check()] == ["cpu_hot"]
    clock.t += 60
    assert h.check() == []
    assert ann.since(0)["last_id"] == 2


def test_non_urgent_waits_for_daytime():
    s = healthy()
    s.reboot_pending = True
    h, ann, _ = make_health(s, hour=3)
    assert h.check() == []
    h.now = lambda: datetime(2026, 12, 14, 10, 0)
    assert [p.key for p in h.check()] == ["reboot"]


def test_updates_report_and_alert():
    h, ann, _ = make_health(updates={"count": 3, "titles": ["KB1", "KB2"]})
    assert h.report("updates").startswith("Yra 3 nauji atnaujinimai. Pavyzdžiui: KB1; KB2.")
    assert [p.key for p in h.check()] == ["updates"]
    assert "Yra 3 nauji Windows atnaujinimai." in ann.since(0)["items"][0]["text"]
    h2, _, _ = make_health(updates={"count": 0})
    assert h2.report("updates") == "Naujų Windows atnaujinimų nėra."
    h3, _, _ = make_health(updates=None)
    assert h3.report("updates") == "Atnaujinimų patikrinti nepavyko."


def test_temperature_without_sensors_explains():
    s = healthy()
    s.cpu_temp = None
    h, _, _ = make_health(s)
    assert "LibreHardwareMonitor" in h.report("temperature")
    assert "Temperatūra" not in h.report()


def test_lhm_parser():
    tree = {"Text": "Sensor", "Children": [{"Text": "PC", "Children": [
        {"Text": "AMD Ryzen 7", "ImageURL": "images_icon/cpu.png", "Children": [
            {"Text": "Temperatures", "Children": [{"Text": "Core (Tctl/Tdie)", "Value": "71,5 °C"}]},
            {"Text": "Load", "Children": [{"Text": "Total", "Value": "20,0 %"}]}]},
        {"Text": "NVIDIA RTX", "ImageURL": "images_icon/nvidia.png", "Children": [
            {"Text": "Temperatures", "Children": [{"Text": "GPU Core", "Value": "64.0 °C"}]}]},
    ]}]}
    assert _lhm_temps("x", fetch=lambda u: tree) == (71.5, 64.0)
    assert _lhm_temps("x", fetch=lambda u: (_ for _ in ()).throw(OSError())) == (None, None)


@pytest.mark.parametrize("text,what", [
    ("kokia kompiuterio temperatūra", "temperature"),
    ("Jarvis, kokia procesoriaus temperatūra?", "temperature"),
    ("kaip jaučiasi kompiuteris", "all"),
    ("kompiuterio būklė", "all"),
    ("kiek vietos diske", "disk"),
    ("kiek vietos liko kompiuteryje", "disk"),
    ("kiek baterijos", "battery"),
    ("ar yra atnaujinimų", "updates"),
])
def test_health_phrases(text, what):
    assert PcHealth(FakeProbe()).match(text) == ("pc_health", {"what": what})


@pytest.mark.parametrize("text", ["kiek siurblio baterijos", "kokia temperatūra", "koks oras",
                                  "primink po 5 min patikrinti kompiuterį", "paleisk Raid"])
def test_not_health(text):
    assert PcHealth(FakeProbe()).match(text) is None


# ---------- apsauga ----------

class Pc:
    """Netikras kompiuteris: paskutinė įvestis, užrakinimas, kamera."""

    def __init__(self):
        self.input = 100
        self.locked = False
        self.idle = 999.0
        self.locks = 0
        self.camera_ok = True

    def camera(self):
        if not self.camera_ok:
            raise RuntimeError("nėra kameros")
        return [b"\xff\xd8cam1", b"\xff\xd8cam2"]

    def lock(self):
        self.locks += 1
        self.locked = True


def make_guard(tmp_path, grace=30):
    pc, clock = Pc(), Clock()
    ann = Announcer(clock=clock)
    g = Guard(tmp_path, ann, grace_s=grace, camera=pc.camera, screen=lambda: b"\xff\xd8screen",
              idle_seconds=lambda: pc.idle, last_input=lambda: pc.input, is_locked=lambda: pc.locked,
              lock=pc.lock, clock_=clock, now=lambda: datetime(2026, 12, 14, 14, 5, tzinfo=TZ), background=False)
    return g, pc, clock, ann


def test_guard_waits_grace_then_alerts_with_photo(tmp_path):
    g, pc, clock, ann = make_guard(tmp_path)
    assert g.arm().startswith("Apsauga įsijungs po 30 sekundžių.")
    pc.input = 200  # savininkas dar išeina
    assert not g.tick()
    clock.t += 31
    assert not g.tick()  # pradinė būsena
    assert not g.tick()
    pc.input = 300
    assert g.tick()
    item = ann.since(0)["items"][-1]
    assert item["kind"] == "security"
    assert item["text"] == "Dėmesio! Kažkas naudoja kompiuterį (14:05). Nuotrauka pridėta."
    assert item["image"] == "/security/photos/20261214-140500-cam1.jpg"
    assert sorted(p.name for p in (tmp_path / "security").iterdir()) == [
        "20261214-140500-cam1.jpg", "20261214-140500-cam2.jpg", "20261214-140500-screen.jpg"]
    assert pc.locks == 1


def test_guard_repeats_limited(tmp_path):
    g, pc, clock, ann = make_guard(tmp_path, grace=0)
    g.arm()
    g.tick()
    alerts = 0
    for i in range(40):
        pc.input += 1
        clock.t += REPEAT_S / 4
        alerts += g.tick()
    assert alerts == MAX_ALERTS
    assert len(g.events) == MAX_ALERTS


def test_guard_detects_unlock_and_survives_no_camera(tmp_path):
    g, pc, clock, ann = make_guard(tmp_path, grace=0)
    pc.locked = True
    pc.camera_ok = False
    g.arm()
    g.tick()
    pc.locked = False
    assert g.tick()
    item = ann.since(0)["items"][-1]
    assert item["text"] == "Dėmesio! Kažkas atrakino kompiuterį (14:05). Nuotraukos padaryti nepavyko."
    assert "image" not in item


def test_disarm_reports_and_photographs_if_someone_at_pc(tmp_path):
    g, pc, clock, ann = make_guard(tmp_path, grace=0)
    g.arm()
    assert g.disarm() == "Apsauga išjungta. Kol jūsų nebuvo, kompiuterio niekas nelietė."
    item = ann.since(0)["items"][-1]
    assert item["kind"] == "security" and "image" not in item  # niekas prie kompiuterio
    assert g.disarm() == "Apsauga ir taip išjungta."
    g.arm()
    g.tick()
    pc.input += 1
    g.tick()
    pc.idle = 3  # kažkas ką tik naudojo kompiuterį ir išjungia apsaugą
    assert "naudotasi 1 kartą" in g.disarm()
    item = ann.since(0)["items"][-1]
    assert item["image"].endswith("-off1.jpg")


def test_guard_stays_armed_after_restart(tmp_path):
    g, *_ = make_guard(tmp_path)
    g.arm()
    g2, *_ = make_guard(tmp_path)
    assert g2.armed and g2.status_text() == "Apsauga įjungta, kompiuterio niekas nelietė."


@pytest.mark.parametrize("text,action", [
    ("Jarvis, įjunk apsaugą", "arm"),
    ("saugok kompiuterį", "arm"),
    ("apsaugos režimas", "arm"),
    ("išjunk apsaugą", "disarm"),
    ("ar įjungta apsauga", "status"),
    ("kas naudojosi kompiuteriu", "status"),
])
def test_guard_phrases(tmp_path, text, action):
    g, *_ = make_guard(tmp_path)
    assert g.match(text) == ("security_mode", {"action": action})


def test_back_home_only_when_armed(tmp_path):
    g, *_ = make_guard(tmp_path)
    assert g.match("aš grįžau") is None
    g.arm()
    assert g.match("aš grįžau") == ("security_mode", {"action": "disarm"})


def test_photo_names_are_safe(tmp_path):
    g, *_ = make_guard(tmp_path)
    assert g.photo_path("../guard.json") is None
    assert g.photo_path("20261214-140500-cam1.jpg") is None  # dar nėra


# ---------- serveris ----------

def test_server_routes_and_serves_photo(tmp_path):
    g, pc, clock, ann = make_guard(tmp_path / "data", grace=0)
    h = PcHealth(FakeProbe())
    c = TestClient(create_app(make_settings(tmp_path), guard=g, health=h))
    r = c.post("/command", json={"text": "Jarvis, įjunk apsaugą"}, headers=AUTH)
    assert r.json()["reply"].startswith("Apsauga įsijungs")
    r = c.post("/command", json={"text": "kaip jaučiasi kompiuteris"}, headers=AUTH)
    assert r.json()["reply"].startswith("Kompiuteris tvarkingas.")
    assert c.get("/pc/health", params={"what": "disk"}, headers=AUTH).json()["text"].startswith("Diske C")
    g.tick()
    pc.input += 1
    g.tick()
    status = c.get("/security", headers=AUTH).json()
    assert status["armed"] and status["events"][0]["photos"][0] == "/security/photos/20261214-140500-cam1.jpg"
    assert c.get("/security/photos/20261214-140500-cam1.jpg").status_code == 401
    r = c.get("/security/photos/20261214-140500-cam1.jpg", headers=AUTH)
    assert r.status_code == 200 and r.content == b"\xff\xd8cam1"
    assert c.get("/security/photos/..%2Fguard.json", headers=AUTH).status_code == 404
    assert c.post("/security/disarm", headers=AUTH).json()["armed"] is False


def test_other_antivirus_replaces_defender_without_alert():
    """Su AVG Defender būna išjungtas: tai ne problema, kol AVG veikia ir atnaujintas."""
    s = healthy()
    s.defender = {"realtime": False, "signature_age": 30, "other": "AVG Antivirus", "other_uptodate": True}
    h, _, _ = make_health(s)
    assert h.check() == []
    s.defender["other_uptodate"] = False
    assert [p.key for p in h.check()] == ["defender_old"]
