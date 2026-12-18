from __future__ import annotations

import json
import struct

import pytest
from fastapi.testclient import TestClient

from jarvis.server import create_app
from jarvis.tools.base import ToolError
from jarvis.vacuum import DEFAULT_SPEC, Miio, Vacuum, parse_spec

from .test_jarvis import TOKEN, make_settings

DEVICE_TOKEN = "00112233445566778899aabbccddeeff"

# Sutrumpinta tikra MIoT specifikacija (xiaomi.vacuum.*)
SPEC = {
    "services": [
        {"iid": 1, "type": "urn:miot-spec-v2:service:device-information:00007801:x:1", "properties": []},
        {
            "iid": 2, "type": "urn:miot-spec-v2:service:vacuum:00007810:x:1",
            "properties": [{
                "iid": 1, "type": "urn:miot-spec-v2:property:status:00000007:x:1",
                "value-list": [{"value": 1, "description": "Sweeping"}, {"value": 2, "description": "Idle"},
                               {"value": 5, "description": "Go Charging"}, {"value": 6, "description": "Charging"}],
            }],
            "actions": [
                {"iid": 1, "type": "urn:miot-spec-v2:action:start-sweep:00002804:x:1"},
                {"iid": 2, "type": "urn:miot-spec-v2:action:stop-sweeping:00002805:x:1"},
            ],
        },
        {
            "iid": 3, "type": "urn:miot-spec-v2:service:battery:00007805:x:1",
            "properties": [{"iid": 1, "type": "urn:miot-spec-v2:property:battery-level:00000014:x:1"}],
            "actions": [{"iid": 1, "type": "urn:miot-spec-v2:action:start-charge:00002802:x:1"}],
        },
    ]
}


class FakeDevice:
    """Siurblys tinkle: tikras miio šifravimas, atsakymai pagal metodą."""

    def __init__(self, model="xiaomi.vacuum.c102gl", token=DEVICE_TOKEN):
        self.dev = Miio("192.168.1.50", token)
        self.model = model
        self.calls = []
        self.status = 6
        self.battery = 100

    def __call__(self, packet: bytes) -> bytes:
        if packet[4:] == b"\xff" * 28:  # hello
            return struct.pack(">HHIII", 0x2131, 32, 0, 0x1234, 1000) + b"\xff" * 16
        did, stamp, body = self.dev.parse(packet)
        assert did == 0x1234 and stamp > 1000
        msg = json.loads(body)
        self.calls.append((msg["method"], msg["params"]))
        result = self.answer(msg["method"], msg["params"])
        out = json.dumps({"id": msg["id"], "result": result}).encode()
        return self.dev.packet(out, did, stamp)

    def answer(self, method, params):
        if method == "miIO.info":
            return {"model": self.model}
        if method == "action":
            return {"did": params["did"], "code": 0}
        if method == "get_properties":
            vals = {(2, 1): self.status, (3, 1): self.battery}
            return [{"did": p["did"], "siid": p["siid"], "piid": p["piid"], "code": 0,
                     "value": vals[(p["siid"], p["piid"])]} for p in params]
        if method == "get_status":
            return [{"state": 8, "battery": 77}]
        return ["ok"]


def make_vacuum(tmp_path, device=None, fetched=None):
    device = device or FakeDevice()
    fetched = fetched if fetched is not None else []

    def spec_fetch(model):
        fetched.append(model)
        return parse_spec(SPEC)

    v = Vacuum("192.168.1.50", DEVICE_TOKEN, "Siurbikas", tmp_path,
               client=Miio("192.168.1.50", DEVICE_TOKEN, transport=device), spec_fetch=spec_fetch)
    return v, device


def test_parse_spec():
    spec = parse_spec(SPEC)
    assert spec.start == (2, 1) and spec.stop == (2, 2) and spec.dock == (3, 1)
    assert spec.battery == (3, 1) and spec.status == (2, 1)
    assert spec.status_names[5] == "Go Charging"


def test_miot_commands(tmp_path):
    fetched = []
    v, dev = make_vacuum(tmp_path, fetched=fetched)
    assert v.run("start") == "Siurbikas pradeda valyti."
    assert dev.calls[-1] == ("action", {"did": "jarvis", "siid": 2, "aiid": 1, "in": []})
    assert v.run("stop") == "Siurbikas sustabdytas."
    assert dev.calls[-1][1]["aiid"] == 2
    assert v.run("dock") == "Siurbikas grįžta į bazę."
    assert dev.calls[-1][1] == {"did": "jarvis", "siid": 3, "aiid": 1, "in": []}
    dev.status, dev.battery = 1, 64
    assert v.run("status") == "Siurbikas valo, baterija 64 procentai."
    assert fetched == ["xiaomi.vacuum.c102gl"]
    # Specifikacija išsaugota: naujas paleidimas jos nebesiunčia
    fetched2 = []
    v2, _ = make_vacuum(tmp_path, fetched=fetched2)
    v2.run("start")
    assert fetched2 == []


def test_spec_unavailable_uses_default(tmp_path):
    dev = FakeDevice()

    def broken(model):
        raise OSError("no internet")

    v = Vacuum("1.2.3.4", DEVICE_TOKEN, client=Miio("1.2.3.4", DEVICE_TOKEN, transport=dev), spec_fetch=broken)
    assert v.spec() == DEFAULT_SPEC
    v.run("start")
    assert dev.calls[-1][1]["siid"] == 2


def test_roborock_uses_legacy_commands(tmp_path):
    v, dev = make_vacuum(tmp_path, FakeDevice(model="roborock.vacuum.s5"))
    v.run("start")
    assert dev.calls[-1] == ("app_start", [])
    v.run("dock")
    assert [c[0] for c in dev.calls[-2:]] == ["app_stop", "app_charge"]
    assert v.run("status") == "Siurbikas kraunasi bazėje, baterija 77 procentai."


def test_wrong_token_is_explained(tmp_path):
    dev = FakeDevice(token="ffeeddccbbaa99887766554433221100")
    v = Vacuum("1.2.3.4", DEVICE_TOKEN, client=Miio("1.2.3.4", DEVICE_TOKEN, transport=dev), model="x.vacuum.y")
    with pytest.raises(ToolError, match="tokenas"):
        v._action((2, 1))


def test_not_configured_and_bad_token():
    with pytest.raises(ToolError, match="JARVIS_VACUUM_IP"):
        Vacuum().run("start")
    with pytest.raises(ToolError, match="32"):
        Miio("1.2.3.4", "abc")


@pytest.mark.parametrize("text,action", [
    ("Jarvis, įjunk siurblį", "start"),
    ("paleisk siurblį", "start"),
    ("išsiurbk namus", "start"),
    ("siurbikas, pradėk valyti", "start"),
    ("sustabdyk siurblį", "stop"),
    ("išjunk siurblį", "stop"),
    ("siurbly, grįžk į bazę", "dock"),
    ("grąžink siurblį į bazę", "dock"),
    ("siurblį namo", "dock"),
    ("kiek siurblio baterijos", "status"),
    ("ką veikia siurblys", "status"),
    ("pristabdyk siurblį", "pause"),
])
def test_quick_commands(text, action):
    assert Vacuum(name="Siurbikas").match(text) == ("vacuum", {"action": action})


@pytest.mark.parametrize("text", ["paleisk Spotify", "sustabdyk", "kas šiandien kalendoriuje"])
def test_not_vacuum(text):
    assert Vacuum().match(text) is None


def test_server_runs_vacuum_without_claude(tmp_path):
    v, dev = make_vacuum(tmp_path)
    c = TestClient(create_app(make_settings(tmp_path), vacuum=v))
    r = c.post("/command", json={"text": "Jarvis, įjunk siurblį"}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert r.json()["reply"] == "Siurbikas pradeda valyti."
    assert dev.calls[-1][0] == "action"


@pytest.mark.parametrize("text,reply", [
    ("sustabdyk siurblį", "Siurbikas sustabdytas."),
    ("išjunk siurblį", "Siurbikas sustabdytas."),
    ("siurbly, grįžk į bazę", "Siurbikas grįžta į bazę."),
    ("kiek siurblio baterijos", "Siurbikas kraunasi bazėje, baterija 100 procentų."),
])
def test_server_routes_vacuum_phrases(tmp_path, text, reply):
    v, _ = make_vacuum(tmp_path)
    c = TestClient(create_app(make_settings(tmp_path), vacuum=v))
    r = c.post("/command", json={"text": text}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.json()["reply"] == reply


def test_status_lt_xiaomi_c108_names():
    """xiaomi.vacuum.c108 būsenos (Idle, Sweeping, Paused, Error, Charging, Go Charging, Charge Done)."""
    from jarvis.vacuum import status_lt

    assert status_lt("Charge Done") == "stovi bazėje, pilnai įkrautas"
    assert status_lt("Go Charging") == "grįžta į bazę"
    assert status_lt("Charging") == "kraunasi bazėje"
    assert status_lt("Sweeping") == "valo"


def test_vacuum_found_again_when_router_gives_new_ip(tmp_path):
    """Logai: nuo gruodžio 16 d. siurblys nepasiekiamas 192.168.1.3 – maršrutizatorius davė kitą IP."""
    import socket

    from jarvis.vacuum import Unreachable, hello_targets

    real = FakeDevice()
    other = FakeDevice(token="ffeeddccbbaa99887766554433221100")  # kitas Xiaomi įrenginys (lemputė)

    def dead(packet):
        raise socket.timeout()

    devices = {"192.168.1.3": dead, "192.168.1.7": other, "192.168.1.9": real}
    scanned = []
    v = Vacuum("192.168.1.3", DEVICE_TOKEN, "Siurbikas", tmp_path, spec_fetch=lambda m: parse_spec(SPEC))
    v.make_client = lambda ip: Miio(ip, DEVICE_TOKEN, transport=devices[ip])
    v.scan = lambda targets: scanned.append(targets) or ["192.168.1.7", "192.168.1.9"]

    assert v.run("start") == "Siurbikas pradeda valyti."
    assert v.ip == "192.168.1.9" and real.calls[-1][0] == "action"
    assert "192.168.1.255" in scanned[0] and "192.168.1.254" in scanned[0]
    assert v.export()["ip"] == "192.168.1.9"  # telefonas irgi gaus naują adresą

    # perkrovus Jarvį naujas IP prisimenamas, nors .env vis dar senas
    v2 = Vacuum("192.168.1.3", DEVICE_TOKEN, "Siurbikas", tmp_path)
    assert v2.ip == "192.168.1.9"
    # .env pakeitus ranka – galioja .env
    assert Vacuum("192.168.1.20", DEVICE_TOKEN, "Siurbikas", tmp_path).ip == "192.168.1.20"

    # niekur nerastas – aiški klaida, o tinklas skenuojamas ne dažniau nei kas 10 min.
    v3 = Vacuum("192.168.1.30", DEVICE_TOKEN, "Siurbikas", tmp_path / "x", spec_fetch=lambda m: parse_spec(SPEC))
    v3.make_client = lambda ip: Miio(ip, DEVICE_TOKEN, transport=dead)
    calls = []
    v3.scan = lambda t: calls.append(1) or []
    with pytest.raises(Unreachable):
        v3.run("start")
    with pytest.raises(Unreachable):
        v3.run("start")
    assert len(calls) == 1
    assert hello_targets("nėra") == ["255.255.255.255"]


def test_scan_keeps_listening_after_windows_port_unreachable(monkeypatch):
    """Windows: atsakymas „port unreachable“ iš kito adreso meta ConnectionResetError – paieška neturi nutrūkti."""
    import socket as socket_mod

    from jarvis import vacuum as vac

    class FakeSocket:
        def __init__(self, *a):
            self.replies = [ConnectionResetError(10054, "reset"), (b"\x21\x31" + b"\0" * 30, ("192.168.1.2", 54321))]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def setsockopt(self, *a):
            pass

        def sendto(self, data, addr):
            pass

        def settimeout(self, t):
            pass

        def recvfrom(self, n):
            if not self.replies:
                raise socket_mod.timeout()
            r = self.replies.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

    monkeypatch.setattr(vac.socket, "socket", FakeSocket)
    assert vac.scan_hello(["192.168.1.255"], timeout=1.0) == ["192.168.1.2"]
