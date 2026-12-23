from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from jarvis.server import create_app
from jarvis.tools.base import ToolError
from jarvis.tv import LgTv, NetCast, WebOS, wake_on_lan

from .test_jarvis import TOKEN, make_settings


class FakeLink:
    """webOS televizorius: register -> registered (su raktu), užklausos -> response."""

    def __init__(self, tv):
        self.tv = tv
        self.inbox: list[str] = []

    def send(self, data):
        msg = json.loads(data)
        self.tv.sent.append(msg)
        if msg["type"] == "register":
            if self.tv.reject:
                self.inbox.append(json.dumps({"type": "error", "id": msg["id"], "error": "403 cancelled"}))
                return
            if "client-key" not in msg["payload"]:
                self.inbox.append(json.dumps({"type": "response", "id": msg["id"], "payload": {"pairingType": "PROMPT"}}))
            self.inbox.append(json.dumps({"type": "registered", "id": msg["id"], "payload": {"client-key": "KEY123"}}))
        else:
            payload = {"returnValue": True}
            if msg["uri"] == "ssap://audio/getVolume":
                payload = {"volume": 12, "muted": False}
            if msg["uri"].endswith("getPointerInputSocket"):
                payload = {"socketPath": "wss://192.168.1.60:3001/resources/abc/netinput.pointer.sock"}
            if msg["uri"].endswith("listApps"):
                payload = {"apps": [{"id": "lt.go3.tv", "title": "Go3"}, {"id": "com.lrt.play", "title": "LRT"}]}
            if msg["uri"].endswith("getForegroundAppInfo"):
                payload = {"appId": self.tv.foreground}
            if msg["uri"] == "ssap://tv/executeOneShot":
                payload = {"imageUri": "https://192.168.1.60:3001/resources/shot.jpg"}
            self.inbox.append(json.dumps({"type": "response", "id": msg["id"], "payload": payload}))

    def recv(self, timeout):
        return self.inbox.pop(0)

    def close(self):
        self.tv.closed += 1


class FakePad:
    def __init__(self, tv):
        self.tv = tv

    def send(self, data):
        assert data.startswith("type:button\nname:") and data.endswith("\n\n")
        self.tv.pressed.append(data.split("name:")[1].strip())

    def close(self):
        self.tv.closed += 1


class FakeTv:
    def __init__(self, online=True, reject=False, foreground="youtube.leanback.v4"):
        self.online = online
        self.reject = reject
        self.foreground = foreground
        self.sent = []
        self.pressed = []
        self.closed = 0

    def __call__(self, ip):
        if not self.online:
            raise OSError("connection refused")
        if ip.endswith("netinput.pointer.sock"):
            return FakePad(self)
        return FakeLink(self)

    def uris(self):
        return [m.get("uri") for m in self.sent if m["type"] == "request"]


def make_tv(tmp_path, fake=None, **kw):
    fake = fake or FakeTv()
    woken = []
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    tv = LgTv("192.168.1.60", data_dir=tmp_path, kind="webos",
              webos=WebOS("192.168.1.60", tmp_path / "lg_tv.json", link=fake, sleep=sleep),
              wake=woken.append, find_video=lambda q: "dQw4w9WgXcQ", arp=lambda ip: "A8:23:FE:12:34:56",
              port_open=lambda ip, port: fake.online, clock=lambda: now[0],
              **{"find_ip": lambda mac, near: "", "title_of": lambda v, p: "", "translate": lambda t: t} | kw)
    return tv, fake, woken


def test_pairing_saves_key_and_mac(tmp_path):
    tv, fake, _ = make_tv(tmp_path)
    assert tv.run("volume_up", amount=2) == "Televizorius garsiau."
    assert fake.uris() == ["ssap://audio/volumeUp", "ssap://audio/volumeUp"]
    state = json.loads((tmp_path / "lg_tv.json").read_text())
    assert state == {"client_key": "KEY123", "mac": "A8:23:FE:12:34:56"}
    tv.run("mute")
    assert fake.sent[-2]["payload"]["client-key"] == "KEY123"
    assert fake.sent[-1]["payload"] == {"mute": True}
    assert fake.closed == 2


def test_power_on_uses_remembered_mac(tmp_path):
    tv, _, woken = make_tv(tmp_path)
    with pytest.raises(ToolError, match="MAC"):
        tv.run("on")
    tv.run("status")
    assert tv.run("on") == "Įjungiu televizorių."
    assert woken == ["A8:23:FE:12:34:56"]


def test_commands(tmp_path):
    tv, fake, _ = make_tv(tmp_path)
    assert tv.run("status") == "Televizorius įjungtas, rodoma YouTube, garsas 12."
    assert tv.run("set_volume", amount=150) == "Televizoriaus garsas 100."
    assert tv.run("input", "HDMI 2") == "Perjungiu į HDMI 2."
    assert fake.sent[-1]["payload"] == {"inputId": "HDMI_2"}
    assert tv.run("open_app", "Netflix") == "Atidarau Netflix televizoriuje."
    assert fake.sent[-1]["payload"] == {"id": "netflix"}
    assert tv.run("open_app", "go 3") == "Atidarau Go3 televizoriuje."  # įdiegta programėlė, ne iš sąrašo
    assert fake.sent[-1]["payload"] == {"id": "lt.go3.tv"}
    with pytest.raises(ToolError):
        tv.run("open_app", "Twitch")
    assert tv.run("youtube", "Believer") == "Paleidžiu YouTube televizoriuje: Believer."
    assert fake.sent[-1]["payload"]["params"] == {"contentTarget": "v=dQw4w9WgXcQ"}
    assert tv.run("off") == "Išjungiu televizorių."
    assert fake.uris()[-1] == "ssap://system/turnOff"


def test_tv_off_and_rejected(tmp_path):
    tv, _, _ = make_tv(tmp_path, FakeTv(online=False))
    with pytest.raises(ToolError, match="išjungtas"):
        tv.run("mute")
    tv2, _, _ = make_tv(tmp_path, FakeTv(reject=True))
    with pytest.raises(ToolError, match="atmetė"):
        tv2.run("mute")


def test_command_wakes_tv_that_is_off(tmp_path):
    """„Įjunk televizorių ir YouTube“: televizorius išjungtas – Jarvis jį pažadina ir tik tada paleidžia YouTube."""
    fake = FakeTv(online=False)
    tv, _, woken = make_tv(tmp_path, fake, mac="A8:23:FE:12:34:56")

    def wake(mac):
        woken.append(mac)
        fake.online = True  # televizorius atsibunda

    tv.wake = wake
    assert tv.run("youtube", "Believer") == "Paleidžiu YouTube televizoriuje: Believer."
    assert woken == ["A8:23:FE:12:34:56"]
    assert fake.sent[-1]["payload"]["id"] == "youtube.leanback.v4"


def test_wake_gives_up_with_settings_hint(tmp_path):
    tv, _, woken = make_tv(tmp_path, FakeTv(online=False), mac="A8:23:FE:12:34:56")
    with pytest.raises(ToolError, match="Wi-Fi"):
        tv.run("go3")
    assert len(woken) >= 2  # paketas kartojamas


def test_tv_found_at_new_ip_after_dhcp_change(tmp_path):
    """Televizorius įjungtas, bet maršrutizatorius jam davė kitą IP: Jarvis jį suranda tinkle ir įsimena,
    vietoj beprasmio žadinimo ir „televizorius neatsibudo“."""
    fake = FakeTv()
    searched = []

    def find_ip(mac, near):
        searched.append((mac, near))
        return "192.168.1.23"

    tv, _, woken = make_tv(tmp_path, fake, mac="A8:23:FE:12:34:56", find_ip=find_ip)
    tv.port_open = lambda ip, port: ip == "192.168.1.23"
    assert tv.run("youtube", "Mariah Carey dainos") == "Paleidžiu YouTube televizoriuje: Mariah Carey dainos."
    assert woken == []
    assert searched == [("A8:23:FE:12:34:56", "192.168.1.60")]
    assert tv.ip == tv.webos.ip == "192.168.1.23"
    state = json.loads((tmp_path / "lg_tv.json").read_text())
    assert state["found_ip"] == "192.168.1.23" and state["env_ip"] == "192.168.1.60"
    # po perkrovimo iškart naudojamas rastas adresas
    again = LgTv("192.168.1.60", data_dir=tmp_path, kind="webos")
    assert again.ip == again.webos.ip == "192.168.1.23"
    assert LgTv("192.168.1.77", data_dir=tmp_path, kind="webos").ip == "192.168.1.77"  # .env pakeistas


def test_tv_woken_at_new_ip(tmp_path):
    fake = FakeTv(online=False)
    tv, _, woken = make_tv(tmp_path, fake, mac="A8:23:FE:12:34:56",
                           find_ip=lambda mac, near: "192.168.1.23" if woken else "")
    tv.port_open = lambda ip, port: ip == "192.168.1.23" and bool(woken)
    fake.online = True  # WebSocket ryšys pavyks, kai tik bus rastas adresas
    assert tv.run("youtube", "Believer") == "Paleidžiu YouTube televizoriuje: Believer."
    assert woken == ["A8:23:FE:12:34:56"]
    assert tv.ip == "192.168.1.23"


def test_find_tv_ip(monkeypatch):
    from jarvis import tv as tvmod

    tables = [{}, {"24:E8:53:99:31:DA": "192.168.1.23"}]
    monkeypatch.setattr(tvmod, "arp_table", lambda: tables.pop(0) if len(tables) > 1 else tables[0])
    monkeypatch.setattr(tvmod, "ssdp_lg_tvs", lambda near="": [])
    monkeypatch.setattr(tvmod, "scan_webos", lambda near: [])
    assert tvmod.find_tv_ip("24-e8-53-99-31-da") == "192.168.1.23"
    monkeypatch.setattr(tvmod, "arp_table", lambda: {})
    monkeypatch.setattr(tvmod, "ssdp_lg_tvs", lambda near="": ["192.168.1.40"])
    assert tvmod.find_tv_ip("24:E8:53:99:31:DA") == "192.168.1.40"  # vienintelis LG tinkle
    monkeypatch.setattr(tvmod, "ssdp_lg_tvs", lambda near="": ["192.168.1.40", "192.168.1.41"])
    assert tvmod.find_tv_ip("24:E8:53:99:31:DA") == ""
    # SSDP neatsakė: randame pagal atvirus webOS prievadus namų tinkle
    monkeypatch.setattr(tvmod, "ssdp_lg_tvs", lambda near="": [])
    monkeypatch.setattr(tvmod, "scan_webos", lambda near: ["192.168.1.12"])
    assert tvmod.find_tv_ip("24:E8:53:99:31:DA", "192.168.1.7") == "192.168.1.12"


def test_scan_webos_checks_both_ports(monkeypatch):
    from jarvis import tv as tvmod

    monkeypatch.setattr(tvmod, "_local_ip_towards", lambda ip: "192.168.1.3")
    tv_ports = {("192.168.1.12", 3000), ("192.168.1.12", 3001), ("192.168.1.50", 3000)}
    assert tvmod.scan_webos("192.168.1.7", lambda ip, port: (ip, port) in tv_ports) == ["192.168.1.12"]


def test_arp_table_parses_windows_and_linux(monkeypatch):
    from jarvis import tv as tvmod

    out = ("Interface: 192.168.1.10 --- 0x5\n  192.168.1.23          24-e8-53-99-31-da     dynamic\n"
           "? (192.168.1.24) at a8:23:fe:12:34:56 [ether] on eth0\n")
    monkeypatch.setattr(tvmod.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": out})())
    assert tvmod.arp_table() == {"24:E8:53:99:31:DA": "192.168.1.23", "A8:23:FE:12:34:56": "192.168.1.24"}


def test_off_and_status_do_not_wake(tmp_path):
    tv, _, woken = make_tv(tmp_path, FakeTv(online=False), mac="A8:23:FE:12:34:56")
    for action in ("off", "status"):
        with pytest.raises(ToolError, match="išjungtas"):
            tv.run(action)
    assert woken == []


@pytest.mark.parametrize("query,expected", [
    ("naujausias Samoškos video", ("Samoškos", True)),
    ("Amoška naujausias video", ("Amoška", True)),
    ("Imagine Dragons Believer", ("Imagine Dragons Believer", False)),
])
def test_youtube_search_newest_sorts_by_date(query, expected):
    from jarvis.tv import youtube_search
    assert youtube_search(query) == expected


def test_youtube_newest_takes_channels_latest_upload():
    from jarvis.tv import youtube_pick

    search = ('"channelRenderer":{"channelId":"UCjC_7hcKPAWHnGOLjjvgzIg"} ... '
              '"videoRenderer":{"videoId":"OLDOLDOLD01","title":{"runs":[{"text":"Senas"}]}}')
    feed = ("<feed><title>Paulius Samoška</title>"
            "<entry><yt:videoId>NEWNEWNEW01</yt:videoId><title>GOLFAS NEBENORI KELIAUTI</title></entry>"
            "<entry><yt:videoId>OLDOLDOLD01</yt:videoId><title>Senas</title></entry></feed>")
    urls = []

    def fetch(url):
        urls.append(url)
        return feed if "feeds/videos.xml" in url else search

    assert youtube_pick("naujausias Samoškos video", fetch) == "NEWNEWNEW01"
    assert urls[1].endswith("channel_id=UCjC_7hcKPAWHnGOLjjvgzIg")
    assert youtube_pick("Samoškos video", fetch) == "OLDOLDOLD01"  # be „naujausias“ – pirmas rezultatas


def test_not_configured():
    with pytest.raises(ToolError, match="JARVIS_TV_IP"):
        LgTv().run("off")


def test_netcast(tmp_path):
    posts = []

    def post(path, xml):
        posts.append((path, xml))
        return 200

    tv = LgTv("192.168.1.61", kind="netcast", netcast=NetCast("192.168.1.61", "123456", post=post), data_dir=tmp_path,
              port_open=lambda ip, port: port == 8080)
    assert tv.run("volume_down", amount=2) == "Televizorius tyliau."
    assert posts[0][0] == "/roap/api/auth" and "<value>123456</value>" in posts[0][1]
    assert [p for p, _ in posts[1:]] == ["/roap/api/command"] * 2
    assert "<value>25</value>" in posts[1][1]
    tv.run("off")
    assert "<value>1</value>" in posts[-1][1]
    with pytest.raises(ToolError, match="nepalaiko"):
        tv.run("youtube", "x")
    assert "kodas" in LgTv("1.1.1.1", kind="netcast", netcast=NetCast("1.1.1.1", "", post=post),
                           port_open=lambda ip, port: True).run("pair")


def test_wake_on_lan_also_sends_directly_to_tv(monkeypatch):
    sent = []

    class Sock:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def setsockopt(self, *a):
            pass

        def sendto(self, packet, target):
            sent.append(target)

    monkeypatch.setattr("jarvis.tv.socket.socket", Sock)
    wake_on_lan("A8:23:FE:12:34:56", ip="192.168.1.7")
    assert {t[0] for t in sent} == {"255.255.255.255", "192.168.1.255", "192.168.1.7"}


def test_wake_on_lan_validates_mac():
    with pytest.raises(ToolError, match="MAC"):
        wake_on_lan("12:34")


@pytest.mark.parametrize("text,action,value,amount", [
    ("įjunk televizorių, įjunk YouTube per televizorių ir paleis kaledinės dainos", "youtube", "kaledinės dainos", 0),
    ("televizorius yra įjunktas. Dabar įjunk YouTube ir paleisk kalėdines dainas.", "youtube", "kalėdines dainas", 0),
    ("įjunk YouTube per televizorių Simon ir Garfunkel", "youtube", "Simon ir Garfunkel", 0),
    ("atidaryk YouTube televizoriuje", "youtube", "", 0),
    ("Jarvis, įjunk televizorių", "on", "", 0),
    ("išjunk televizorių", "off", "", 0),
    ("televizorius garsiau", "volume_up", "", 0),
    ("pagarsink televizorių 5", "volume_up", "", 5),
    ("televizorius tyliau", "volume_down", "", 0),
    ("televizoriaus garsas 20", "set_volume", "", 20),
    ("nutildyk televizorių", "mute", "", 0),
    ("kitas kanalas televizoriuje", "channel_up", "", 0),
    ("ankstesnis kanalas per televizorių", "channel_down", "", 0),
    ("paleisk YouTube televizoriuje Imagine Dragons", "youtube", "Imagine Dragons", 0),
    ("įjunk YouTube per televizorių", "youtube", "", 0),
    ("Per televizorių įjunk Youtube ir naujausias samoškas video.", "youtube", "naujausias samoškas video", 0),
    ("Pauliaus Samoškos naujausią YouTube video per televizorių.", "youtube", "Pauliaus Samoškos naujausią video", 0),
    ("paleisk Paulių Samošką naujausią video per televizorių.", "youtube", "Paulių Samošką naujausią video", 0),
    ("surask televizoriuje naujausią Samoškos video", "youtube", "naujausią Samoškos video", 0),
    ("įjunk televizorių", "on", "", 0),
    ("palęs naujausias moškas video apie YouTube televizorių.", "youtube", "naujausias moškas video", 0),
    ("paleisk samoškos naujausią video apie televizorių.", "youtube", "samoškos naujausią video", 0),
    ("paleisk Samoškos video per tevizoriu", "youtube", "Samoškos video", 0),
    ("atidaryk Netflix televizoriuje", "open_app", "netflix", 0),
    ("perjunk televizorių į HDMI 2", "input", "HDMI 2", 0),
    ("susiek televizorių", "pair", "", 0),
    ("pauzė televizoriuje", "pause", "", 0),
])
def test_quick_commands(text, action, value, amount):
    assert LgTv().match(text) == ("lg_tv", {"action": action, "value": value, "amount": amount})


@pytest.mark.parametrize("text", ["garsiau", "paleisk YouTube Believer", "įjunk siurblį", "koks oras"])
def test_not_tv(text):
    assert LgTv().match(text) is None


def test_server_routes_tv(tmp_path):
    tv, fake, _ = make_tv(tmp_path)
    c = TestClient(create_app(make_settings(tmp_path), tv=tv))
    auth = {"Authorization": f"Bearer {TOKEN}"}
    r = c.post("/command", json={"text": "Jarvis, išjunk televizorių"}, headers=auth)
    assert r.json()["reply"] == "Išjungiu televizorių."
    r = c.post("/command", json={"text": "įjunk televizorių"}, headers=auth)
    assert r.json()["reply"] == "Įjungiu televizorių."
    # be televizoriaus žodžio – kompiuterio garsas, ne televizorius
    r = c.post("/command", json={"text": "garsiau"}, headers=auth)
    assert "Televizorius" not in r.json()["reply"]


def test_home_devices_export(tmp_path):
    from jarvis.vacuum import Miio, Vacuum, parse_spec

    from .test_vacuum import DEVICE_TOKEN, SPEC, FakeDevice

    tv, _, _ = make_tv(tmp_path)
    tv.run("status")  # suporuoja ir sužino MAC
    dev = FakeDevice()
    v = Vacuum("192.168.1.50", DEVICE_TOKEN, "Siurbikas", tmp_path,
               client=Miio("192.168.1.50", DEVICE_TOKEN, transport=dev), spec_fetch=lambda m: parse_spec(SPEC))
    c = TestClient(create_app(make_settings(tmp_path), tv=tv, vacuum=v))
    r = c.get("/home/devices", headers={"Authorization": f"Bearer {TOKEN}"})
    data = r.json()
    assert data["tv"] == {"ip": "192.168.1.60", "mac": "A8:23:FE:12:34:56", "kind": "webos",
                          "client_key": "KEY123", "netcast_key": "", "youtube_accounts": [], "youtube_account": 1,
                          "go3_app": "", "go3_profiles": [], "go3_channels": tv._channel_list()}
    assert data["vacuum"]["token"] == DEVICE_TOKEN and data["vacuum"]["model"] == "xiaomi.vacuum.c102gl"
    assert data["vacuum"]["spec"]["start"] == [2, 1] and data["vacuum"]["spec"]["dock"] == [3, 1]
    assert c.get("/home/devices").status_code == 401
    # nenustatyti įrenginiai
    c2 = TestClient(create_app(make_settings(tmp_path / "x")))
    assert c2.get("/home/devices", headers={"Authorization": f"Bearer {TOKEN}"}).json() == {"vacuum": None, "tv": None}


def test_youtube_account_by_name_moves_right_and_selects(tmp_path):
    tv, fake, _ = make_tv(tmp_path, accounts="Almintas, Ingrida")
    assert tv.run("youtube_account", "Ingridos") == "Renkuosi YouTube paskyrą „Ingrida“."
    assert fake.pressed == ["LEFT"] * 4 + ["RIGHT", "ENTER"]
    fake.pressed.clear()
    tv.run("youtube_account", "Almintą")
    assert fake.pressed == ["LEFT"] * 4 + ["ENTER"]
    # jau atidarytas YouTube paleidžiamas iš naujo, kad atsirastų „Kas žiūri?“ langas
    uris = fake.uris()
    assert uris.index("ssap://system.launcher/close") + 1 == uris.index("ssap://system.launcher/launch")


def test_youtube_with_account_picks_profile_then_plays(tmp_path):
    """„Pasirink Almintas paskyrą ir paleisk kalėdines dainas“: paskyra, tada video, viena komanda."""
    tv, fake, _ = make_tv(tmp_path, accounts="Almintas, Ingrida")  # YouTube jau atidarytas
    assert tv.run("youtube", "Mariah Carey dainos", account="Ingridos") == \
        "Paleidžiu YouTube televizoriuje („Ingrida“): Mariah Carey dainos."
    uris = fake.uris()
    assert uris.index("ssap://system.launcher/close") < uris.index("ssap://system.launcher/launch")
    assert fake.pressed == ["LEFT"] * 4 + ["RIGHT", "ENTER"]
    assert fake.sent[-1]["payload"]["params"] == {"contentTarget": "v=dQw4w9WgXcQ"}
    assert json.loads((tmp_path / "lg_tv.json").read_text())["youtube_account"] == 2
    with pytest.raises(ToolError, match="Almintas, Ingrida"):
        tv.run("youtube", "dainos", account="Petras")


@pytest.mark.parametrize("text,value,account", [
    ("per televizorių pasirink almintas brūzas akantą ir paleisk kleidinės dainas.", "kleidinės dainas", "almintas"),
    ("per televizorios YouTube pasirink paskerą alvintas brūzas ir paleis kalėdinės dainas.", "kalėdinės dainas",
     "alvintas"),
    ("televizoriuje pasirink Ingridos paskyrą ir paleisk Believer", "Believer", "Ingridos"),
])
def test_match_account_and_song(tmp_path, text, value, account):
    tv, _, _ = make_tv(tmp_path, accounts="Almintas,Ingrida")
    assert tv.match(text) == ("lg_tv", {"action": "youtube", "value": value, "amount": 0, "account": account})
    assert tv.account_index(account) is not None


def test_youtube_account_by_number_opens_youtube_first(tmp_path):
    fake = FakeTv(foreground="com.webos.app.livetv")
    tv, fake, _ = make_tv(tmp_path, fake)
    tv.run("youtube_account", "antrą")
    assert "ssap://system.launcher/launch" in fake.uris()
    assert fake.pressed[-2:] == ["RIGHT", "ENTER"]


def test_youtube_account_unknown_name(tmp_path):
    tv, fake, _ = make_tv(tmp_path, accounts="Almintas,Ingrida")
    with pytest.raises(ToolError, match="Almintas, Ingrida"):
        tv.run("youtube_account", "Petras")
    tv2, _, _ = make_tv(tmp_path)
    with pytest.raises(ToolError, match="JARVIS_TV_YOUTUBE_ACCOUNTS"):
        tv2.run("youtube_account", "Ingrida")
    assert fake.pressed == []


def test_remote_button(tmp_path):
    tv, fake, _ = make_tv(tmp_path)
    tv.run("button", "dešinėn", amount=2)
    tv.run("button", "ok")
    assert fake.pressed == ["RIGHT", "RIGHT", "ENTER"]
    with pytest.raises(ToolError):
        tv.run("button", "raketa")


@pytest.mark.parametrize("text,value", [
    ("pasirink Ingridos paskyrą", "Ingridos"),
    ("Jarvis, YouTube Ingrida paskyra", "Ingrida"),
    ("televizoriuje pasirink antrą paskyrą", "antrą"),
    ("pasirink Almintą", "Almintą"),
    ("įjunk televizorių ir pasirink Ingridos paskyrą", "Ingridos"),
    ("youtube profilis Almintas", "Almintas"),
])
def test_match_youtube_account(tmp_path, text, value):
    tv, _, _ = make_tv(tmp_path, accounts="Almintas,Ingrida")
    assert tv.match(text) == ("lg_tv", {"action": "youtube_account", "value": value, "amount": 0})


@pytest.mark.parametrize("text", [
    "pasirink antrą",
    "perjunk televizorių į HDMI 2",
    "paleisk YouTube televizoriuje antra dalis",
    "kokia mano Gmail paskyra",
    "paskambink Ingridai",
])
def test_match_ignores_other_commands(tmp_path, text):
    tv, _, _ = make_tv(tmp_path, accounts="Almintas,Ingrida")
    found = tv.match(text)
    assert not found or found[1]["action"] != "youtube_account"


# ---------------- Go3 ----------------

GO3 = dict(go3_profiles="Almintas, Ingrida, Vaikai", go3_channels="LRT, LNK, TV3, BTV, LRT Plius, TV6")


def test_go3_open_remembers_app_id(tmp_path):
    tv, fake, _ = make_tv(tmp_path, FakeTv(foreground="com.webos.app.livetv"))
    assert tv.run("go3") == "Atidarau Go3 televizoriuje."
    assert fake.sent[-1]["payload"] == {"id": "lt.go3.tv"}
    assert json.loads((tmp_path / "lg_tv.json").read_text())["go3_app"] == "lt.go3.tv"
    fake.sent.clear()
    tv.run("go3")
    assert "ssap://com.webos.applicationManager/listApps" not in fake.uris()  # ID jau žinomas


def test_go3_profile_restarts_app_and_picks(tmp_path):
    tv, fake, _ = make_tv(tmp_path, FakeTv(foreground="lt.go3.tv"), **GO3)
    assert tv.run("go3_profile", "Ingridos") == "Įjungiu Go3, profilis „Ingrida“."
    # jau atidarytas Go3 paleidžiamas iš naujo, kad atsirastų profilių langas
    uris = fake.uris()
    assert uris.index("ssap://system.launcher/close") + 1 == uris.index("ssap://system.launcher/launch")
    assert fake.pressed == ["LEFT"] * 5 + ["RIGHT", "ENTER"]
    fake.pressed.clear()
    assert tv.run("go3_profile", "trečią") == "Įjungiu Go3, profilis „Vaikai“."
    assert fake.pressed[-3:] == ["RIGHT", "RIGHT", "ENTER"]
    with pytest.raises(ToolError, match="Almintas, Ingrida, Vaikai"):
        tv.run("go3_profile", "Petras")


def test_go3_channel_by_name_and_number(tmp_path):
    tv, fake, _ = make_tv(tmp_path, FakeTv(foreground="lt.go3.tv"), **GO3)
    assert tv.run("go3_channel", "TV3") == "Go3 perjungiu į TV3."
    assert fake.pressed == ["3"]
    assert "ssap://system.launcher/launch" not in fake.uris()  # Go3 jau rodo
    fake.pressed.clear()
    assert tv.run("go3_channel", "LRT Plius") == "Go3 perjungiu į LRT Plius."
    assert fake.pressed == ["5"]
    fake.pressed.clear()
    assert tv.run("go3_channel", amount=12) == "Go3 perjungiu į 12 kanalą."
    assert fake.pressed == ["1", "2"]
    with pytest.raises(ToolError, match="LRT, LNK"):
        tv.run("go3_channel", "Discovery")


def test_go3_channel_opens_go3_and_skips_profile_picker(tmp_path):
    tv, fake, _ = make_tv(tmp_path, FakeTv(foreground="com.webos.app.livetv"), **GO3)
    tv.run("go3_channel", "LNK")
    assert "ssap://system.launcher/launch" in fake.uris()
    assert fake.pressed == ["ENTER", "2"]


def test_channel_keys_go_to_go3_when_it_is_open(tmp_path):
    tv, fake, _ = make_tv(tmp_path, FakeTv(foreground="lt.go3.tv"))
    assert tv.run("channel_up") == "Kitas Go3 kanalas."
    assert tv.run("channel_down", amount=2) == "Ankstesnis Go3 kanalas."
    assert fake.pressed == ["CHANNELUP", "CHANNELDOWN", "CHANNELDOWN"]
    assert "ssap://tv/channelUp" not in fake.uris()
    tv2, fake2, _ = make_tv(tmp_path / "b", FakeTv(foreground="com.webos.app.livetv"))
    assert tv2.run("channel_up") == "Kitas kanalas."
    assert fake2.uris()[-1] == "ssap://tv/channelUp"


def test_youtube_account_phrase_picks_go3_profile_when_name_is_only_there(tmp_path):
    tv, fake, _ = make_tv(tmp_path, FakeTv(foreground="lt.go3.tv"), accounts="Almintas", **GO3)
    assert tv.match("pasirink Ingridos paskyrą") == ("lg_tv", {"action": "go3_profile", "value": "Ingridos", "amount": 0})
    assert tv.match("pasirink Almintą")[1]["action"] == "youtube_account"
    assert tv.run("youtube_account", "Ingridos") == "Įjungiu Go3, profilis „Ingrida“."


@pytest.mark.parametrize("text,action,value", [
    ("Jarvis, įjunk Go3", "go3", ""),
    ("atidaryk go 3 televizoriuje", "go3", ""),
    ("paleisk gou trys", "go3", ""),
    ("Go3 Ingridos profilis", "go3_profile", "Ingridos"),
    ("įjunk Go3 antrą profilį", "go3_profile", "antrą"),
    ("Go3 pasirink Almintą", "go3_profile", "Almintą"),
    ("Go3 įjunk LNK", "go3_channel", "LNK"),
    ("go3 LRT plius", "go3_channel", "LRT Plius"),
    ("Go3 TV trys", "go3_channel", "TV3"),
    ("Go3 penktas kanalas", "go3_channel", "penktas"),
    ("Go3 kanalas 12", "go3_channel", "12"),
    ("Go3 kitas kanalas", "channel_up", ""),
    ("Go3 ankstesnis kanalas", "channel_down", ""),
    ("perjunk į TV3 kanalą", "go3_channel", "TV3"),
    ("įjunk LRT kanalą", "go3_channel", "LRT"),
    ("įjunk LRT", "go3_channel", "LRT"),
    ("perjunk į LRT Plius", "go3_channel", "LRT Plius"),
])
def test_match_go3(tmp_path, text, action, value):
    tv, _, _ = make_tv(tmp_path, **GO3)
    assert tv.match(text) == ("lg_tv", {"action": action, "value": value, "amount": 0})


@pytest.mark.parametrize("text", ["atidaryk LRT", "ką rodo LRT kanalas", "kitas kanalas televizoriuje", "perjunk televizorių į HDMI 2",
                                  "kokia mano Gmail paskyra"])
def test_match_go3_leaves_other_commands(tmp_path, text):
    tv, _, _ = make_tv(tmp_path, **GO3)
    found = tv.match(text)
    assert not found or not found[1]["action"].startswith("go3")


@pytest.mark.parametrize("text,value", [
    ("įjunk BTV", "BTV"), ("Įjunk BTV kanala", "BTV"), ("įjunk TV trys per televizorių", "TV3"),
    ("Paiku ir dabar pasirink viršuje TV ir junk BTV kanalą", "BTV"),  # logai: perjungė „kitą kanalą“
    ("perjunk į LRT pliusą", "LRT Plius"), ("Go3 Sport 1", "Go3 Sport 1"), ("Go3 įjunk Kino 7", "Kino 7"),
    ("įjunk Discovery kanalą", "Discovery"), ("Go3 kanalas 10", "10"),
    ("paleisk Discovery", None), ("perjunk į TV2 kanalą", None), ("perjunk dainą", None),
])
def test_go3_official_channel_numbers(tmp_path, text, value):
    """Be .env sąrašo kanalai atpažįstami pagal oficialius Go3 numerius."""
    tv, _, _ = make_tv(tmp_path)
    found = tv.match(text)
    assert (found[1]["value"] if found and found[1]["action"] == "go3_channel" else None) == value


def test_go3_channel_by_official_number(tmp_path):
    tv, fake, _ = make_tv(tmp_path, FakeTv(foreground="lt.go3.tv"))
    assert tv.run("go3_channel", "BTV") == "Go3 perjungiu į BTV."
    assert fake.pressed == ["1", "0"]
    assert tv.go3_channel_number("Kino 7") == 42 and tv.go3_channel_number("penktas") == 5
    # telefonas pavadinimo vietą sąraše laiko numeriu
    assert tv.export()["go3_channels"].index("BTV") == 9 and tv.export()["go3_channels"][4] == "-"


def test_go3_channel_passes_profile_picker_after_voice_choice(tmp_path):
    """Profilio vardų .env nėra, bet žmogus jau rinkosi antrą profilį: be jo skaičiai dingtų profilių lange."""
    tv, fake, _ = make_tv(tmp_path, FakeTv(foreground="com.webos.app.livetv"))
    tv.webos._save(go3_profile=2)
    tv.run("go3_channel", "BTV")
    assert fake.pressed == ["LEFT"] * 5 + ["RIGHT", "ENTER", "1", "0"]


def test_server_routes_go3_to_tv(tmp_path):
    tv, fake, _ = make_tv(tmp_path, FakeTv(foreground="com.webos.app.livetv"))
    c = TestClient(create_app(make_settings(tmp_path), tv=tv))
    auth = {"Authorization": f"Bearer {TOKEN}"}
    r = c.post("/command", json={"text": "Jarvis, įjunk Go3"}, headers=auth)
    assert r.json()["reply"] == "Atidarau Go3 televizoriuje."
    assert LgTv().match("atidaryk Go3 telefone") is None


def test_youtube_video_after_tv_wakes_picks_profile_first(tmp_path):
    """„Įjunk televizorių ir paleisk Samoškos video“: YouTube atsidaro su „Kas žiūri?“, video pasimesdavo."""
    fake = FakeTv(foreground="com.webos.app.livetv")
    tv, fake, _ = make_tv(tmp_path, fake, accounts="Almintas, Ingrida")
    assert tv.run("youtube", "Samoškos naujausias") == "Paleidžiu YouTube televizoriuje: Samoškos naujausias."
    launches = [m["payload"] for m in fake.sent if m.get("uri") == "ssap://system.launcher/launch"]
    assert launches[0] == {"id": "youtube.leanback.v4"} and launches[-1]["contentId"] == "dQw4w9WgXcQ"
    assert fake.pressed == ["LEFT"] * 4 + ["ENTER"]  # pirma paskyra

    # paskutinį kartą pasirinkta Ingrida – „Kas žiūri?“ renkasi ją
    fake.foreground = "youtube.leanback.v4"
    tv.run("youtube_account", "Ingridos")
    fake.foreground, fake.pressed = "com.webos.app.livetv", []
    tv.run("youtube", "Believer")
    assert fake.pressed == ["LEFT"] * 4 + ["RIGHT", "ENTER"]

    # YouTube jau atidarytas – profilio nebeklausia, video iškart
    fake.foreground, fake.pressed = "youtube.leanback.v4", []
    tv.run("youtube", "Believer")
    assert fake.pressed == []


def test_go3_channel_uses_last_chosen_profile(tmp_path):
    fake = FakeTv(foreground="lt.go3.tv")
    tv, fake, _ = make_tv(tmp_path, fake, **GO3)
    tv.run("go3_profile", "antrą")
    fake.foreground, fake.pressed = "com.webos.app.livetv", []
    tv.run("go3_channel", "LNK")
    assert fake.pressed == ["LEFT"] * 5 + ["RIGHT", "ENTER", "2"]


# ---------------- YouTube valdymas balsu ----------------

@pytest.mark.parametrize("text,action,value,amount", [
    ("per televizorios YouTube pakeisk dainą", "youtube_next", "", 0),
    ("kita daina per televizorių", "youtube_next", "", 0),
    ("ankstesnė daina televizoriuje", "youtube_previous", "", 0),
    ("per televizorius YouTube suras kitą kaleidinį playlistą.", "youtube_playlist", "kaleidinį", 1),
    ("paleisk kalėdinių dainų grojaraštį per televizorių", "youtube_playlist", "kalėdinių dainų", 0),
    ("paleisk kitą kalėdinę dainą per televizorių", "youtube", "kalėdinę dainą", 1),
    ("uždaryk YouTube televizoriuje", "youtube_close", "", 0),
    ("atsuk atgal televizoriuje", "rewind", "", 0),
    ("prasuk į priekį televizoriuje", "forward", "", 0),
    ("išjunk televizorių", "off", "", 0),
    ("kitas kanalas televizoriuje", "channel_up", "", 0),
])
def test_match_youtube_voice_control(tmp_path, text, action, value, amount):
    tv, _, _ = make_tv(tmp_path)
    assert tv.match(text) == ("lg_tv", {"action": action, "value": value, "amount": amount})


def make_yt(tmp_path, results=None, items=None):
    clock = [1000.0]
    searches = []

    def search(query, playlist):
        searches.append((query, playlist))
        if playlist:
            return [("VIDPL000001", "PLaaaaaaaaaaaa"), ("VIDPL000002", "PLbbbbbbbbbbbb")]
        return results or [("VID00000001", ""), ("VID00000002", ""), ("VID00000003", "")]

    tv, fake, _ = make_tv(tmp_path, search=search, now=lambda: clock[0],
                          playlist_items=lambda pl: items or ["VIDPL000001", "VIDPL000011", "VIDPL000012"])
    tv.find_video = lambda q: "VID00000001"
    return tv, fake, searches, clock


def target(fake):
    return fake.sent[-1]["payload"]["params"]["contentTarget"]


def test_youtube_next_and_previous_song(tmp_path):
    tv, fake, searches, clock = make_yt(tmp_path)
    with pytest.raises(ToolError, match="Nežinau, kas dabar groja"):
        tv.run("youtube_next")
    assert tv.run("youtube", "Mariah Carey dainos") == "Paleidžiu YouTube televizoriuje: Mariah Carey dainos."
    assert tv.run("youtube_next") == "Kita daina."
    assert target(fake) == "v=VID00000002"
    assert searches == [("Mariah Carey dainos", False)]
    tv.run("youtube_next")
    assert target(fake) == "v=VID00000003"
    assert tv.run("youtube_previous") == "Ankstesnė daina."
    assert target(fake) == "v=VID00000002"
    # „kita daina“ be „televizorius“ suprantama tik neseniai leidus YouTube televizoriuje
    assert tv.match("kita daina") == ("lg_tv", {"action": "youtube_next", "value": "", "amount": 0})
    assert tv.match("pakeisk dainą")[1]["action"] == "youtube_next"
    assert tv.match("kitas") is None
    clock[0] += 4 * 3600
    assert tv.match("kita daina") is None


def test_youtube_playlist_next_skips_playing_song_even_if_list_order_differs(tmp_path):
    """Grojaraščio pirma daina sąraše gali būti ne ta, kuri groja: „kita“ skaičiuojama nuo grojančios."""
    tv, fake, _, _ = make_yt(tmp_path, items=["VIDPL000000", "VIDPL000001", "VIDPL000011"])
    tv.run("youtube_playlist", "kalėdinės dainos")
    tv.run("youtube_next")
    assert target(fake) == "v=VIDPL000011&list=PLaaaaaaaaaaaa"


def test_youtube_playlist_next_and_another(tmp_path):
    tv, fake, searches, _ = make_yt(tmp_path)
    assert tv.run("youtube_playlist", "kalėdinės dainos") == \
        "Paleidžiu YouTube televizoriuje: grojaraštį kalėdinės dainos."
    assert target(fake) == "v=VIDPL000001&list=PLaaaaaaaaaaaa"
    assert tv.run("youtube_next") == "Kita daina."
    assert target(fake) == "v=VIDPL000011&list=PLaaaaaaaaaaaa"
    tv.run("youtube_next")
    assert target(fake) == "v=VIDPL000012&list=PLaaaaaaaaaaaa"
    tv.run("youtube_previous")
    assert target(fake) == "v=VIDPL000011&list=PLaaaaaaaaaaaa"
    # „surask kitą kalėdinį grojaraštį“ – jau leistas praleidžiamas
    tv.run("youtube_playlist", "kalėdinės dainos", amount=1)
    assert target(fake) == "v=VIDPL000002&list=PLbbbbbbbbbbbb"


def test_youtube_not_found_says_so(tmp_path):
    tv, fake, _, _ = make_yt(tmp_path)
    tv.find_video = lambda q: None
    assert "neradau" in tv.run("youtube", "nesąmonė")


def test_youtube_close_and_seek(tmp_path):
    tv, fake, _ = make_tv(tmp_path)
    assert tv.run("youtube_close") == "Uždarau YouTube televizoriuje."
    assert fake.sent[-1]["uri"] == "ssap://system.launcher/close"
    tv.run("rewind")
    assert fake.uris()[-1] == "ssap://media.controls/rewind"
    tv.run("forward")
    assert fake.uris()[-1] == "ssap://media.controls/fastForward"


def test_youtube_search_list_parses_videos_and_playlists():
    from jarvis.tv import youtube_playlist_items, youtube_search_list

    videos = '"videoRenderer":{"videoId":"AAAAAAAAAAA"} "videoRenderer":{"videoId":"BBBBBBBBBBB"}'
    playlists = ('"watchEndpoint":{"videoId":"CCCCCCCCCCC","playlistId":"PL1234567890ab","params":"x"} '
                 '"contentId":"PLzzzzzzzzzzzz","contentType":"LOCKUP_CONTENT_TYPE_PLAYLIST"')
    assert youtube_search_list("x", False, lambda url: videos) == [("AAAAAAAAAAA", ""), ("BBBBBBBBBBB", "")]
    assert youtube_search_list("x", True, lambda url: playlists) == [("CCCCCCCCCCC", "PL1234567890ab"),
                                                                    ("", "PLzzzzzzzzzzzz")]
    # puslapyje yra ir svetimų video (viršelis, rekomendacijos) – jie neturi patekti į sąrašą
    page = ('"watchEndpoint":{"videoId":"XXXXXXXXXXX"} "playlistVideoRenderer":{"videoId":"DDDDDDDDDDD"} '
            '"playlistVideoRenderer":{"videoId":"EEEEEEEEEEE"}')
    assert youtube_playlist_items("PL1234567890ab", lambda url: page) == ["DDDDDDDDDDD", "EEEEEEEEEEE"]
    page2 = ('"watchEndpoint":{"videoId":"XXXXXXXXXXX"} '
             '"watchEndpoint":{"videoId":"FFFFFFFFFFF","playlistId":"PL1234567890ab","index":2} '
             '"watchEndpoint":{"videoId":"EEEEEEEEEEE","playlistId":"PL1234567890ab","index":1}')
    assert youtube_playlist_items("PL1234567890ab", lambda url: page2) == ["EEEEEEEEEEE", "FFFFFFFFFFF"]


class FakePlayer:
    def __init__(self, now):
        self.now = now
        self.played = []

    def playing(self):
        return self.now

    def play(self, video, playlist="", index=None):
        self.played.append((video, playlist, index))
        self.now = video
        return True


@pytest.mark.parametrize("now,expect", [
    (None, []),                       # YouTube ryšio nėra – tik paleidimas, kaip anksčiau
    ("", []),                         # nuoroda suveikė (ryšys praneša apie video paleidus)
    ("OTHER000000", [("dQw4w9WgXcQ", "", None)]),  # nuoroda praleista – paleidžiama per YouTube ryšį
])
def test_youtube_falls_back_to_lounge_when_link_is_ignored(tmp_path, now, expect):
    tv, fake, _ = make_tv(tmp_path)
    tv.player = FakePlayer(now)
    if now == "":
        tv.webos.link = lambda ip, fake=fake, player=tv.player: (setattr(player, "now", "dQw4w9WgXcQ"), fake(ip))[1]
    assert tv.run("youtube", "Believer").startswith("Paleidžiu YouTube televizoriuje")
    assert tv.player.played == expect


def test_youtube_reply_names_what_was_found_and_does_not_restart_same(tmp_path):
    tv, fake, _ = make_tv(tmp_path, search=lambda q, pl: [("", "PLxmas")], playlist_items=lambda p: ["FIRSTVIDEO1"],
                          title_of=lambda v, p: "Top Christmas Songs" if p else "")
    out = tv.run("youtube_playlist", "populiariausių kalėdinių dainų")
    assert out == "Paleidžiu YouTube televizoriuje: grojaraštį „Top Christmas Songs“."
    launch = [m for m in fake.sent if m.get("uri") == "ssap://system.launcher/launch"][-1]
    assert launch["payload"]["params"]["contentTarget"] == "v=FIRSTVIDEO1&list=PLxmas"  # ir pirma daina, ne tik sąrašas
    tv.player = FakePlayer("FIRSTVIDEO1")
    before = len(fake.sent)
    assert tv.run("youtube_playlist", "kalėdinės dainos") == "Televizoriuje tai jau groja: „Top Christmas Songs“."
    assert not [m for m in fake.sent[before:] if m.get("uri") == "ssap://system.launcher/launch"]


def test_youtube_title_from_page():
    from jarvis.tv import youtube_title

    page = '<meta name="title" content="Mariah Carey - All I Want For Christmas Is You &amp; more">'
    assert youtube_title("aAkMkVFwAoo", "", lambda url: page) == "Mariah Carey - All I Want For Christmas Is You & more"


@pytest.mark.parametrize("text,generic", [
    ("geriausias pasaulyje kalėdines dainas", True),
    ("pasaulyje populiariausias kalėdines dainas", True),
    ("populiariausių kalėdinių dainų", True),
    ("kalėdinės dainos", True),
    ("populiariausių kolediniam dainuų pasauliai populiariausių", True),  # balso atpažinimo klaidos
    ("lietuviškos kalėdinės dainos", False),       # lietuviškai – ir ieškome lietuviškai
    ("Katažina ir Irūna kalėdinė daina", False),   # konkretūs atlikėjai
    ("Imagine Dragons Believer", False),
])
def test_generic_music_detection(text, generic):
    from jarvis.tv import generic_music

    assert generic_music(text) is generic


def test_generic_songs_search_in_english_as_playlist(tmp_path):
    searched = []
    tv, fake, _ = make_tv(tmp_path, translate=lambda t: "Christmas songs in the world",
                          search=lambda q, pl: searched.append((q, pl)) or [("XMASVIDEO01", "PLhits")])
    tv.run("youtube", "geriausias pasaulyje kalėdines dainas")
    assert searched == [("best Christmas songs in the world", True)]
    searched.clear()
    tv.run("youtube_playlist", "lietuviškos kalėdinės dainos")
    assert searched == [("lietuviškos kalėdinės dainos", True)]


def test_look_returns_tv_screen_image_for_claude(tmp_path):
    """Kai Go3 profilių vardų nežinome, Claude pažiūri į ekraną ir renkasi eilės numeriu."""
    from jarvis.tools.base import ToolText

    fetched = []
    tv, fake, woken = make_tv(tmp_path, fetch_image=lambda uri: fetched.append(uri) or b"JPEGDATA")
    out = tv.run("look")
    assert isinstance(out, ToolText) and out.image
    assert "YouTube" in out and "eilės numeriu" in out
    assert fetched == ["https://192.168.1.60:3001/resources/shot.jpg"]
    with pytest.raises(ToolError, match="veiksmas look"):
        tv.run("go3_profile", "Ingrida")
    # išjungto televizoriaus dėl nuotraukos nežadiname
    fake.online = False
    with pytest.raises(ToolError):
        tv.run("look")
    assert woken == []


def test_look_tool_action_listed(tmp_path):
    tv, _, _ = make_tv(tmp_path)
    t = tv.tool()
    assert "look" in t.definition["input_schema"]["properties"]["action"]["enum"]


def test_look_black_screenshot_means_app_blocks_capture(tmp_path):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (960, 540), (3, 3, 3)).save(buf, "JPEG")
    tv, fake, _ = make_tv(tmp_path, fetch_image=lambda uri: buf.getvalue())
    with pytest.raises(ToolError, match="juoda"):
        tv.run("look")
    buf = io.BytesIO()
    Image.new("RGB", (960, 540), (200, 30, 30)).save(buf, "JPEG")
    assert tv.run("look").image


def test_power_on_says_when_tv_did_not_wake(tmp_path):
    """Logai, gruodžio 20 d.: du kartus „Įjungiu televizorių“, o televizorius liko išjungtas ir Jarvis tylėjo."""
    from jarvis.reminders import Announcer

    fake = FakeTv(online=False)
    tv, _, woken = make_tv(tmp_path, fake, mac="A8:23:FE:12:34:56")
    said, jobs = [], []
    tv.announcer = Announcer()
    tv.announcer.listeners.append(lambda item: said.append(item["text"]))
    tv.background = jobs.append
    assert tv.run("on") == "Įjungiu televizorių."  # atsako iškart, tikrina fone
    jobs.pop()()
    assert len(woken) > 2 and len(said) == 1 and "neįsijungė" in said[0]
    fake.online = True
    tv.run("on")
    jobs.pop()()
    assert len(said) == 1


@pytest.mark.parametrize("text,expected", [
    ("pritildyk televizorių iki aštuonių", ("set_volume", 8)),
    ("pagarsink televizorių iki 20", ("set_volume", 20)),
    ("pritildyk televizorių", ("volume_down", 0)),
    ("televizorius garsiau per penkis", ("volume_up", 5)),
    ("pritildyk televizorių keštuonių", None),  # logai: norėta „iki aštuonių“, o tik truputį pritildė
    ("kitas kanalas per televizorių", ("channel_up", 0)),
    ("televizoriuje įjunk ankstesnį kanalą", ("channel_down", 0)),
    ("įjunk penktą kanalą per televizorių", None),
])
def test_volume_level_and_named_channels(text, expected):
    found = LgTv("192.168.1.5").match(text)
    assert (found and (found[1]["action"], found[1]["amount"])) == expected


def background_tv(tmp_path, fake):
    from jarvis.reminders import Announcer

    tv, _, woken = make_tv(tmp_path, fake, mac="A8:23:FE:12:34:56")
    said, jobs = [], []
    tv.announcer = Announcer()
    tv.announcer.listeners.append(lambda item: said.append(item["text"]))
    tv.background = jobs.append
    return tv, woken, said, jobs


def test_sleeping_tv_answers_at_once_and_runs_command_later(tmp_path):
    """Logai, gruodžio 20 d.: „įjunk televizorių ir įjunk Go3“ – 40 s tylos."""
    fake = FakeTv(online=False, foreground="com.webos.app.livetv")
    tv, woken, said, jobs = background_tv(tmp_path, fake)
    before = tv.clock()
    assert "bandau jį įjungti" in tv.run("go3")
    assert "bandau jį įjungti" in tv.run("set_volume", amount=9)
    assert tv.clock() - before < 3 and len(jobs) == 1 and fake.sent == []
    fake.online = True
    jobs.pop()()
    assert said == ["Televizorius įsijungė. Atidarau Go3 televizoriuje. Televizoriaus garsas 9."]


def test_missing_tv_is_announced_when_it_comes_back(tmp_path):
    fake = FakeTv(online=False, foreground="com.webos.app.livetv")
    tv, woken, said, jobs = background_tv(tmp_path, fake)
    tv.run("go3")
    real_sleep, start = tv.webos.sleep, tv.clock()

    def sleep(seconds):
        real_sleep(seconds)
        fake.online = tv.clock() - start > back_after

    tv.webos.sleep = sleep
    back_after = 100
    jobs.pop()()
    assert "neįsijungė" in said[0]
    assert said[1:] == ["Televizorius vėl pasiekiamas. Atidarau Go3 televizoriuje."]
    # įjungtas gerokai vėliau: tik pranešame, senos komandos nebevykdome
    fake.online, start, back_after = False, tv.clock(), 400
    said.clear(), fake.sent.clear()
    tv.run("go3")
    jobs.pop()()
    assert said[1:] == ["Televizorius vėl pasiekiamas."] and fake.sent == []


def test_repeated_command_wakes_again_after_failure(tmp_path):
    fake = FakeTv(online=False)
    tv, woken, said, jobs = background_tv(tmp_path, fake)
    tv.run("go3")
    real_sleep = tv.webos.sleep

    def sleep(seconds):
        real_sleep(seconds)
        if said and len(jobs) == 0:  # jau pranešta, kad neįsijungė: žmogus prašo dar kartą
            tv.run("go3")

    tv.webos.sleep = sleep
    jobs.pop()()
    assert len(jobs) == 1 and len(said) == 1  # senas laukimas baigėsi, naujas žadins iš naujo


def test_turning_off_cancels_waiting_commands(tmp_path):
    fake = FakeTv(online=False)
    tv, woken, said, jobs = background_tv(tmp_path, fake)
    tv.run("go3")
    with pytest.raises(ToolError, match="išjungtas"):
        tv.run("off")
    jobs.pop()()
    assert woken == [] and said == []


def test_find_tv_ip_ignores_stale_arp_entry(monkeypatch):
    from jarvis import tv as tvmod

    monkeypatch.setattr(tvmod, "arp_table", lambda: {"24:E8:53:99:31:DA": "192.168.1.7"})
    monkeypatch.setattr(tvmod, "ssdp_lg_tvs", lambda near="": [])
    monkeypatch.setattr(tvmod, "scan_webos", lambda near: ["192.168.1.12"])
    assert tvmod.find_tv_ip("24:E8:53:99:31:DA", "192.168.1.7") == "192.168.1.12"
