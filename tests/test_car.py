from __future__ import annotations

from fastapi.testclient import TestClient

from jarvis.car import ONLINE_S, Car
from jarvis.quick import QuickCommands
from jarvis.server import create_app

from .test_jarvis import make_settings
from .test_phone import PHONE, Clock


def test_unknown_car(tmp_path):
    car = Car(tmp_path / "car.json")
    assert car.status() == {"seen": False, "name": "Mašina"}
    assert "Android Auto" in car.describe()


def test_drive_then_park_with_location_survives_restart(tmp_path):
    clock = Clock()
    car = Car(tmp_path / "car.json", clock=clock)
    st = car.report(True, {"make": "Audi", "model": "A6", "year": 2016})
    assert st["driving"] and st["name"] == "Audi A6" and st["year"] == 2016
    clock.t += 25 * 60
    car.report(True, {"fuel_pct": 41.6, "range_km": 380, "odometer_km": 182340})
    assert "važiuojate, jau 25 min." in car.describe()
    clock.t += 60
    st = car.report(False, location={"lat": 54.687157, "lon": 25.279652, "accuracy_m": 12})
    assert not st["driving"] and st["parked"]["map"] == "https://maps.google.com/?q=54.687157,25.279652"
    clock.t += 2 * 3600
    again = Car(tmp_path / "car.json", clock=clock)
    text = again.describe()
    assert text.startswith("Audi A6 (2016 m.) pastatyta prieš 2 val.")
    assert "maps.google.com" in text and "Kuro 42 %" in text and "382" not in text
    assert "Rida 182 340 km" in text and "Paskutinė kelionė truko 26 min." in text


def test_park_without_location_uses_last_known_and_name_setting(tmp_path):
    clock = Clock()
    car = Car(None, name="Audi A6", clock=clock)
    car.report(True, {"make": "Audi", "model": "MMI"}, location={"lat": 54.9, "lon": 23.9})
    st = car.report(False)
    assert st["name"] == "Audi A6" and st["parked"]["lat"] == 54.9
    assert "nepraneša" in car.describe()  # kuro ir ridos nėra


def test_phone_goes_silent_while_driving(tmp_path):
    clock = Clock()
    car = Car(None, clock=clock)
    car.report(True)
    clock.t += ONLINE_S + 1
    st = car.status()
    assert not st["driving"] and st["stale"]
    assert "paskutinį kartą telefonas buvo mašinoje" in car.describe()


def test_quick_phrases():
    q = QuickCommands()
    for text in ("Jarvis, kur mano mašina", "kur pastačiau mašiną", "kiek kuro"):
        assert q.match(text) == ("car_status", {})


def test_car_endpoints_and_hud(tmp_path):
    settings = make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as c:
        r = c.post("/car/status", headers=PHONE, json={
            "connected": True, "info": {"make": "Audi", "model": "A6", "year": 2016, "fuel_pct": 50}})
        assert r.status_code == 200 and r.json()["driving"] is True
        r = c.post("/car/status", headers=PHONE, json={"connected": False, "location": {"lat": 54.7, "lon": 25.3}})
        assert r.json()["parked"]["lat"] == 54.7
        assert "maps.google.com" in c.get("/car", headers=PHONE).json()["text"]
        assert c.get("/hud/data", headers=PHONE).json()["car"]["name"] == "Audi A6"
        assert c.post("/car/status", headers=PHONE, json={"connected": True, "location": {"lat": 200, "lon": 0}}).status_code == 422


def test_car_image_from_data_dir(tmp_path):
    settings = make_settings(tmp_path)
    app = create_app(settings)
    data = settings.data_dir or settings.log_file.parent / "data"
    with TestClient(app) as c:
        assert c.get("/car/image", headers=PHONE).status_code == 404
        data.mkdir(parents=True, exist_ok=True)
        (data / "car.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        r = c.get("/car/image", headers=PHONE)
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert c.get("/car/image").status_code == 401  # tik su slaptažodžiu


def test_obdeleven_values(tmp_path):
    clock = Clock()
    car = Car(None, name="Audi A6", clock=clock)
    car.report(True, {"fuel_pct": 37.6, "coolant_c": 91, "voltage": 14.2, "rpm": 850, "speed_kmh": 0,
                      "ambient_c": 4, "odometer_km": 182346.4, "dtc_count": 0})
    st = car.status()
    assert st["coolant_c"] == 91 and st["rpm"] == 850 and st["dtc_count"] == 0
    text = car.describe()
    assert "variklio temperatūra 91 °C" in text and "akumuliatorius 14,2 V" in text
    assert "Variklio klaidų nėra" in text and "Kuro 38 %" in text
    car.report(False)
    st = car.status()
    assert "rpm" not in st and st["voltage"] == 14.2  # pastačius apsukos nebeaktualios


def test_obd_fields_via_api(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as c:
        r = c.post("/car/status", headers=PHONE, json={"connected": True, "info": {"coolant_c": 88, "dtc_count": 2}})
        assert r.status_code == 200 and r.json()["dtc_count"] == 2
        assert "klaidų: 2" in c.get("/car", headers=PHONE).json()["text"]
