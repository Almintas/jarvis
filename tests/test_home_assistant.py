from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from jarvis.home_assistant import DoorbellWatcher, HomeAssistant, same_word
from jarvis.server import create_app
from jarvis.tools.base import ToolError

from .test_jarvis import TOKEN, make_settings

HA_TOKEN = "ha-test-token"
JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


def st(entity_id, state, **attrs):
    return {"entity_id": entity_id, "state": state, "attributes": attrs}


class FakeHA:
    """Home Assistant REST API: būsenos, zonos (šablonas), paslaugų iškvietimai ir kamera."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.states = [
            st("light.svetaines_lubos", "off", friendly_name="Lubų šviestuvas"),
            st("light.svetaines_lempa", "on", friendly_name="Pastatoma lempa", brightness=128),
            st("light.virtuve", "off", friendly_name="Virtuvės šviesa"),
            st("light.miegamasis", "off", friendly_name="Miegamojo lempa"),
            st("switch.kavos_aparatas", "off", friendly_name="Kavos aparatas"),
            st("climate.termostatas", "heat", friendly_name="Termostatas", current_temperature=20.5, temperature=21,
               hvac_modes=["off", "heat"]),
            st("sensor.lauko_temperatura", "-3.2", friendly_name="Lauko temperatūra", device_class="temperature",
               unit_of_measurement="°C"),
            st("cover.svetaines_zaliuzes", "open", friendly_name="Svetainės žaliuzės"),
            st("cover.garazas", "closed", friendly_name="Garažo vartai", device_class="garage"),
            st("lock.lauko_durys", "locked", friendly_name="Lauko durys"),
            st("scene.filmu_vakaras", "unknown", friendly_name="Filmų vakaras"),
            st("camera.durys", "idle", friendly_name="Durų kamera"),
            st("event.durų_skambutis", "unknown", friendly_name="Durų skambutis", device_class="doorbell"),
        ]
        self.areas = {"light.svetaines_lubos": "Svetainė", "light.svetaines_lempa": "Svetainė",
                      "light.miegamasis": "Miegamasis"}
        self.requests = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        if request.headers.get("authorization") != f"Bearer {HA_TOKEN}":
            return httpx.Response(401, text="401: Unauthorized")
        path = request.url.path
        if path == "/api/":
            return httpx.Response(200, json={"message": "API running."})
        if path == "/api/states":
            return httpx.Response(200, json=self.states)
        if path.startswith("/api/states/"):
            eid = path.split("/", 3)[3]
            for s in self.states:
                if s["entity_id"] == eid:
                    return httpx.Response(200, json=s)
            return httpx.Response(404)
        if path == "/api/template":
            return httpx.Response(200, text="".join(f"{k}\t{v}\n" for k, v in self.areas.items()))
        if path.startswith("/api/services/"):
            _, _, _, domain, service = path.split("/")
            self.calls.append((f"{domain}.{service}", json.loads(request.content)))
            return httpx.Response(200, json=[])
        if path.startswith("/api/camera_proxy/"):
            return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})
        return httpx.Response(404)

    def set(self, eid, state):
        for s in self.states:
            if s["entity_id"] == eid:
                s["state"] = state


def make_ha(tmp_path=None, fake=None, token=HA_TOKEN):
    fake = fake or FakeHA()
    ha = HomeAssistant("homeassistant.local:8123", token, tmp_path, transport=httpx.MockTransport(fake))
    return ha, fake


# ---------- žodžiai ----------

@pytest.mark.parametrize("a,b", [("svetaineje", "svetaine"), ("miegamajame", "miegamasis"), ("lempa", "lempos"),
                                 ("virtuveje", "virtuves"), ("durys", "duris")])
def test_same_word_cases(a, b):
    assert same_word(a, b)


@pytest.mark.parametrize("a,b", [("sviesa", "svetaine"), ("lempa", "lauko"), ("tv", "tu")])
def test_different_words(a, b):
    assert not same_word(a, b)


# ---------- veiksmai ----------

def test_not_configured():
    ha = HomeAssistant()
    assert not ha.configured
    assert ha.match("įjunk šviesą virtuvėje") is None
    with pytest.raises(ToolError, match="JARVIS_HA_URL"):
        ha.run("list")


def test_url_gets_scheme_and_bad_token_explained():
    ha, _ = make_ha(token="blogas")
    assert ha.url == "http://homeassistant.local:8123"
    with pytest.raises(ToolError, match="JARVIS_HA_TOKEN"):
        ha.check()


def test_area_turns_on_all_lights_in_room():
    ha, fake = make_ha()
    assert ha.run("on", "svetainėje", "light") == "Įjungta: Lubų šviestuvas, Pastatoma lempa."
    assert fake.calls == [("light.turn_on", {"entity_id": "light.svetaines_lubos"}),
                          ("light.turn_on", {"entity_id": "light.svetaines_lempa"})]


def test_off_all_lights_and_switch_by_name():
    ha, fake = make_ha()
    ha.run("off", "", "light")
    assert len(fake.calls) == 4 and all(c[0] == "light.turn_off" for c in fake.calls)
    assert ha.run("on", "kavos aparatą") == "Įjungta: Kavos aparatas."
    assert fake.calls[-1] == ("switch.turn_on", {"entity_id": "switch.kavos_aparatas"})


def test_brightness_color_and_temperature():
    ha, fake = make_ha()
    assert ha.run("brightness", "virtuvė", number=40) == "Virtuvės šviesa: šviesumas 40 %."
    assert fake.calls[-1] == ("light.turn_on", {"entity_id": "light.virtuve", "brightness_pct": 40})
    ha.run("brightness", "virtuvė", value="down")
    assert fake.calls[-1][1]["brightness_step_pct"] == -30
    assert ha.run("color", "miegamajame", value="raudona") == "Miegamojo lempa: raudona spalva."
    assert fake.calls[-1] == ("light.turn_on", {"entity_id": "light.miegamasis", "color_name": "red"})
    ha.run("color", "miegamajame", value="warm")
    assert fake.calls[-1][1]["color_temp_kelvin"] == 2700
    assert ha.run("temperature", number=22) == "Termostatas: nustatyta 22 laipsniai."
    assert fake.calls[-1] == ("climate.set_temperature", {"entity_id": "climate.termostatas", "temperature": 22})
    with pytest.raises(ToolError):
        ha.run("temperature", number=60)
    assert ha.run("hvac_mode", value="off") == "Termostatas: išjungta."


def test_unlock_and_garage_need_confirmation():
    ha, fake = make_ha()
    assert "Ar tikrai" in ha.run("unlock", "lauko durys")
    assert fake.calls == []
    assert ha.run("unlock", "lauko durys", confirmed=True) == "Atrakinta: Lauko durys."
    assert fake.calls[-1] == ("lock.unlock", {"entity_id": "lock.lauko_durys"})
    with pytest.raises(ToolError, match="Ar tikrai"):
        ha.run("open", "garažo vartai")
    with pytest.raises(ToolError, match="Ar tikrai"):
        ha.run("on", "garažo vartai")
    ha.run("open", "garažo vartai", confirmed=True)
    assert fake.calls[-1][0] == "cover.open_cover"
    ha.run("close", "garažo vartai")  # uždaryti galima visada
    assert fake.calls[-1][0] == "cover.close_cover"


def test_ambiguous_target_asks():
    ha, _ = make_ha()
    with pytest.raises(ToolError, match="Radau kelis"):
        ha._one("lempa", ("light",))


def test_status_and_list():
    ha, _ = make_ha()
    text = ha.list_text()
    assert "light.svetaines_lempa: Pastatoma lempa [Svetainė] – įjungta, 50 %" in text
    assert "climate.termostatas: Termostatas – šildo, dabar 20,5 °C, nustatyta 21 °C" in text
    assert ha.status_text("", "light") == "Įjungta: Pastatoma lempa."
    assert ha.status_text("", "temperature") == "Termostatas: 20,5 °C, Lauko temperatūra: -3,2 °C."
    assert ha.status_text("lauko durys", "lock") == "Lauko durys: užrakinta."


def test_camera_returns_image():
    ha, _ = make_ha()
    out = ha.run("camera", "durų")
    assert out.image == JPEG and "Durų kamera" in out


# ---------- greitos komandos ----------

def args(action, target="", domain="", value="", number=0):
    return "home_assistant", {"action": action, "target": target, "domain": domain, "value": value,
                              "number": number, "confirmed": False}


@pytest.mark.parametrize("text,expected", [
    ("įjunk šviesą svetainėje", args("on", "svetaineje", "light")),
    ("Jarvis, išjunk visas šviesas", args("off", "", "light")),
    ("uždek šviesą virtuvėje", args("on", "virtuveje", "light")),
    ("šviesa svetainėje 40 procentų", args("brightness", "svetaineje", "light", number=40)),
    ("šviesa virtuvėje 30%", args("brightness", "virtuveje", "light", number=30)),
    ("pritemdyk šviesą miegamajame", args("brightness", "miegamajame", "light", value="down")),
    ("šviesa miegamajame raudona", args("color", "miegamajame", "light", value="red")),
    ("šildymas 21 laipsnis", args("temperature", number=21)),
    ("nustatyk dvidešimt du laipsnius", args("temperature", number=22)),
    ("išjunk šildymą", args("hvac_mode", value="off")),
    ("nuleisk žaliuzes svetainėje", args("close", "svetaineje", "cover")),
    ("užrakink duris", args("lock", "", "lock")),
    ("kokia temperatūra namuose", args("status", "", "temperature")),
    ("kokios šviesos įjungtos", args("status", "", "light")),
    ("ar įjungta šviesa virtuvėje", args("status", "virtuveje", "light")),
    ("įjunk kavos aparatą", args("on", "kavos aparata")),
    ("įjunk filmų vakarą", args("on", "filmu vakara")),
])
def test_quick_commands(text, expected):
    ha, _ = make_ha()
    assert ha.match(text) == expected


@pytest.mark.parametrize("text", [
    "įjunk šviesą",              # kelios šviesos – kurią? (paklaus Claude)
    "šviesiau",                  # ekrano ryškumas
    "užrakink kompiuterį",
    "įjunk televizorių",
    "atidaryk garažo vartus",    # tik su patvirtinimu per Claude
    "kokia temperatūra",         # orai
    "paleisk Spotify",
    "įjunk muziką",
    "įjunk naktinę šviesą",
    "kiek valandų",
])
def test_not_home_assistant(text):
    ha, _ = make_ha()
    assert ha.match(text) is None


def test_unreachable_home_assistant_does_not_break_commands():
    def down(request):
        raise httpx.ConnectError("no route")

    ha = HomeAssistant("http://10.0.0.9:8123", HA_TOKEN, transport=httpx.MockTransport(down))
    assert ha.match("įjunk šviesą virtuvėje") is None
    with pytest.raises(ToolError, match="Nepavyko prisijungti"):
        ha.run("on", "virtuvė")


def test_states_are_cached():
    t = [0.0]
    fake = FakeHA()
    ha = HomeAssistant("http://ha:8123", HA_TOKEN, transport=httpx.MockTransport(fake), clock=lambda: t[0])
    ha.match("įjunk šviesą virtuvėje")
    n = fake.requests
    ha.match("išjunk šviesą virtuvėje")
    assert fake.requests == n
    t[0] += 60
    ha.match("išjunk šviesą virtuvėje")
    assert fake.requests == n + 1


# ---------- durų skambutis ----------

class Announcer:
    def __init__(self):
        self.items = []

    def add(self, text, kind="reminder", image=None, **_):
        self.items.append((text, kind, image))


def test_doorbell_announces_with_photo(tmp_path):
    t = [0.0]
    ha, fake = make_ha(tmp_path)
    ann = Announcer()
    w = DoorbellWatcher(ha, ann, clock=lambda: t[0])
    w.tick()
    assert w.ids == ["event.durų_skambutis"] and ann.items == []
    fake.set("event.durų_skambutis", "2026-12-17T11:00:00+00:00")
    w.tick()
    assert len(ann.items) == 1
    text, kind, image = ann.items[0]
    assert text == "Kažkas skambina į duris." and kind == "doorbell"
    name = image.rsplit("/", 1)[1]
    assert ha.photo_path(name).read_bytes() == JPEG
    # Tas pats paspaudimas – nekartojama; naujas per greitai – irgi ne
    w.tick()
    fake.set("event.durų_skambutis", "2026-12-17T11:00:05+00:00")
    w.tick()
    assert len(ann.items) == 1
    t[0] += 30
    fake.set("event.durų_skambutis", "2026-12-17T11:00:40+00:00")
    w.tick()
    assert len(ann.items) == 2


def test_binary_sensor_doorbell_only_on_press(tmp_path):
    fake = FakeHA()
    fake.states.append(st("binary_sensor.doorbell", "off", friendly_name="Skambutis"))
    ha, _ = make_ha(tmp_path, fake)
    ann = Announcer()
    w = DoorbellWatcher(ha, ann, doorbells="binary_sensor.doorbell", debounce_s=0)
    w.tick()
    fake.set("binary_sensor.doorbell", "on")
    w.tick()
    fake.set("binary_sensor.doorbell", "off")
    w.tick()
    assert len(ann.items) == 1


# ---------- serveris ----------

def test_server_routes_home_commands(tmp_path):
    ha, fake = make_ha(tmp_path)
    c = TestClient(create_app(make_settings(tmp_path), home=ha))
    auth = {"Authorization": f"Bearer {TOKEN}"}
    r = c.post("/command", json={"text": "Jarvis, įjunk šviesą virtuvėje"}, headers=auth)
    assert r.json()["reply"] == "Įjungta: Virtuvės šviesa."
    assert fake.calls[-1] == ("light.turn_on", {"entity_id": "light.virtuve"})
    r = c.post("/command", json={"text": "atšauk"}, headers=auth)
    assert fake.calls[-1] == ("light.turn_off", {"entity_id": "light.virtuve"})
    assert c.get("/home/photos/../../.env", headers=auth).status_code == 404
