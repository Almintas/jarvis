"""LG išmanusis televizorius balsu: „įjunk televizorių“, „televizorius garsiau“, „paleisk YouTube televizoriuje“.

Valdoma tiesiai namų Wi-Fi tinkle, nemokamai:
- **webOS** (LG nuo 2014 m.): WebSocket 3000/3001 prievadu. Pirmą kartą televizorius paklausia,
  ar leisti Jarvis jungtis: patvirtinkite pulteliu. Raktas išsaugomas data/lg_tv.json.
- **NetCast** (senesni LG, ~2011–2013): HTTP 8080 prievadu su poravimo kodu, kurį parodo televizorius.
- **Įjungimas** – Wake-on-LAN (televizoriaus nustatymuose turi būti įjungta „Mobile TV On“ / „LG Connect Apps“).
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import socket
import ssl
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable
from xml.sax.saxutils import escape

import httpx

from .lt import plain, plural, read_number, word_number
from .tools.base import Tool, ToolError, ToolText, tool

log = logging.getLogger("jarvis")

SETUP = "Televizorius neprijungtas. Į .env failą įrašykite JARVIS_TV_IP (televizoriaus IP adresą tinkle)."
STARTING = ("Televizorius neatsiliepia, todėl bandau jį įjungti. Kai įsijungs, padarysiu, ko prašei, "
            "o jei nepavyks – pasakysiu.")
OFF = "Televizorius išjungtas arba nepasiekiamas. Sakykite „įjunk televizorių“."

APPS = {
    "youtube": ("youtube.leanback.v4", "YouTube"),
    "netflix": ("netflix", "Netflix"),
    "spotify": ("spotify-beehive", "Spotify"),
    "prime": ("amazon", "Prime Video"),
    "disney": ("com.disney.disneyplus-prod", "Disney+"),
    "browser": ("com.webos.app.browser", "naršyklę"),
    "tv": ("com.webos.app.livetv", "televiziją"),
}

# Manifestas, kurio prašo webOS: kokias teises Jarvis nori gauti (rodoma televizoriaus lange)
PERMISSIONS = [
    "LAUNCH", "LAUNCH_WEBAPP", "APP_TO_APP", "CONTROL_AUDIO", "CONTROL_DISPLAY", "CONTROL_INPUT_MEDIA_PLAYBACK",
    "CONTROL_POWER", "READ_INSTALLED_APPS", "CONTROL_INPUT_TV", "READ_INPUT_DEVICE_LIST", "READ_TV_CHANNEL_LIST",
    "WRITE_NOTIFICATION_TOAST", "READ_CURRENT_CHANNEL", "READ_RUNNING_APPS", "READ_POWER_STATE",
    "CONTROL_TV_SCREEN", "CONTROL_MOUSE_AND_KEYBOARD",
]


def _register(key: str) -> dict:
    payload: dict[str, Any] = {
        "forcePairing": False,
        "pairingType": "PROMPT",
        "manifest": {
            "manifestVersion": 1,
            "appVersion": "1.1",
            "permissions": PERMISSIONS,
            "signed": {"appId": "lt.jarvis", "vendorId": "lt.jarvis", "created": "20261214",
                       "localizedAppNames": {"": "Jarvis"}, "localizedVendorNames": {"": "Jarvis"},
                       "permissions": PERMISSIONS, "serial": "jarvis"},
            "signatures": [{"signatureVersion": 1, "signature": "jarvis"}],
        },
    }
    if key:
        payload["client-key"] = key
    return {"type": "register", "id": "register_0", "payload": payload}


# ---------------- webOS ----------------

class WebSocketLink:
    """Sinchroninis WebSocket ryšys su televizoriumi (pirma wss:3001, tada ws:3000).

    Vietoj IP galima duoti visą adresą (pvz. pultelio mygtukų lizdą wss://.../netinput.pointer.sock)."""

    def __init__(self, ip: str, timeout: float = 5.0):
        from websockets.sync.client import connect

        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # televizoriaus sertifikatas pasirašytas jo paties
        last: Exception | None = None
        urls = [(ip, {"ssl": ctx} if ip.startswith("wss:") else {})] if "://" in ip else \
            [(f"wss://{ip}:3001", {"ssl": ctx}), (f"ws://{ip}:3000", {})]
        for url, kw in urls:
            try:
                self.ws = connect(url, open_timeout=timeout, max_size=2**22, **kw)
                return
            except Exception as exc:  # bandome kitą prievadą
                last = exc
        raise OSError(str(last))

    def send(self, data: str) -> None:
        self.ws.send(data)

    def recv(self, timeout: float) -> str:
        return self.ws.recv(timeout=timeout)

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


class WebOS:
    def __init__(self, ip: str, key_file: Path | None, link: Callable[[str], Any] | None = None,
                 sleep: Callable[[float], None] | None = None):
        self.ip = ip
        self.key_file = key_file
        self.link = link or (lambda ip: WebSocketLink(ip))
        self.sleep = sleep or time.sleep
        self._lock = threading.Lock()

    def buttons(self, names: list[str], gap: float = 0.35) -> None:
        """Spaudžia pultelio mygtukus (LEFT, RIGHT, UP, DOWN, ENTER, BACK, HOME) per webOS mygtukų lizdą."""
        path = self.requests([("ssap://com.webos.service.networkinput/getPointerInputSocket", None)])[0]
        url = path.get("socketPath", "")
        if not url:
            raise ToolError("Televizorius neleido spausti pultelio mygtukų.")
        try:
            pad = self.link(url)
        except OSError as exc:
            raise ToolError(OFF) from exc
        try:
            for name in names:
                pad.send(f"type:button\nname:{name}\n\n")
                self.sleep(gap)
        except OSError as exc:
            raise ToolError(OFF) from exc
        finally:
            pad.close()

    # -- raktas --
    def _state(self) -> dict:
        if self.key_file and self.key_file.exists():
            try:
                return json.loads(self.key_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        return {}

    def _save(self, **values) -> None:
        if not self.key_file:
            return
        state = self._state() | values
        try:
            self.key_file.parent.mkdir(parents=True, exist_ok=True)
            self.key_file.write_text(json.dumps(state), encoding="utf-8")
        except OSError as exc:
            log.warning("LG raktas neišsaugotas: %s", exc)

    @property
    def paired(self) -> bool:
        return bool(self._state().get("client_key"))

    def requests(self, calls: list[tuple[str, dict | None]], pair_timeout: float = 60.0) -> list[dict]:
        """Prisijungia, užsiregistruoja (prireikus – patvirtinimas televizoriuje) ir įvykdo užklausas."""
        with self._lock:
            try:
                link = self.link(self.ip)
            except OSError as exc:
                raise ToolError(OFF) from exc
            try:
                key = self._state().get("client_key", "")
                link.send(json.dumps(_register(key)))
                deadline = time.monotonic() + (pair_timeout if not key else 10)
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise ToolError("Televizoriuje ryšio niekas nepatvirtino. Pabandykite dar kartą ir "
                                        "televizoriaus ekrane pulteliu spauskite „Leisti“.")
                    msg = json.loads(link.recv(timeout=left))
                    if msg.get("type") == "registered":
                        new_key = msg.get("payload", {}).get("client-key", "")
                        if new_key and new_key != key:
                            self._save(client_key=new_key)
                        break
                    if msg.get("type") == "error":
                        self._save(client_key="")
                        raise ToolError("Televizorius atmetė ryšį. Sakykite „susiek televizorių“ ir patvirtinkite jį pulteliu.")
                out = []
                for i, (uri, payload) in enumerate(calls):
                    rid = f"jarvis_{i}_{uuid.uuid4().hex[:6]}"
                    req: dict[str, Any] = {"type": "request", "id": rid, "uri": uri}
                    if payload is not None:
                        req["payload"] = payload
                    link.send(json.dumps(req))
                    while True:
                        msg = json.loads(link.recv(timeout=8))
                        if msg.get("id") == rid:
                            break
                    if msg.get("type") == "error":
                        raise ToolError(f"Televizorius nepriėmė komandos: {msg.get('error', '')}.")
                    out.append(msg.get("payload") or {})
                return out
            except TimeoutError as exc:
                raise ToolError("Televizorius neatsakė laiku.") from exc
            except (OSError, ValueError) as exc:
                raise ToolError(OFF) from exc
            finally:
                link.close()


# ---------------- NetCast (senesni LG) ----------------

NETCAST_KEYS = {
    "power_off": 1, "volume_up": 24, "volume_down": 25, "mute": 26, "channel_up": 27, "channel_down": 28,
    "home": 21, "input": 47, "ok": 20, "back": 23, "play": 33, "pause": 34, "stop": 35,
}


class NetCast:
    def __init__(self, ip: str, key: str, post: Callable[[str, str], int] | None = None):
        self.ip = ip
        self.key = key.strip()
        self.post = post or self._post
        self._session = False

    def _post(self, path: str, xml: str) -> int:
        r = httpx.post(f"http://{self.ip}:8080{path}", content=xml.encode(),
                       headers={"Content-Type": "application/atom+xml", "User-Agent": "Linux/2.6.18 UDAP/2.0"},
                       timeout=5)
        return r.status_code

    def show_key(self) -> str:
        try:
            self.post("/roap/api/auth", "<?xml version=\"1.0\" encoding=\"utf-8\"?><auth><type>AuthKeyReq</type></auth>")
        except httpx.HTTPError as exc:
            raise ToolError(OFF) from exc
        return ("Televizoriaus ekrane parodytas poravimo kodas. Įrašykite jį į .env failą kaip JARVIS_TV_KEY "
                "ir perkraukite Jarvis.")

    def key_press(self, name: str, times: int = 1) -> None:
        if not self.key:
            raise ToolError("Senam LG televizoriui reikia poravimo kodo. Sakykite „susiek televizorių“.")
        try:
            if not self._session:
                code = self.post("/roap/api/auth", "<?xml version=\"1.0\" encoding=\"utf-8\"?><auth><type>AuthReq</type>"
                                 f"<value>{escape(self.key)}</value></auth>")
                if code != 200:
                    raise ToolError("Televizorius nepriėmė poravimo kodo JARVIS_TV_KEY.")
                self._session = True
            for _ in range(times):
                code = self.post("/roap/api/command", "<?xml version=\"1.0\" encoding=\"utf-8\"?><command>"
                                 f"<name>HandleKeyInput</name><value>{NETCAST_KEYS[name]}</value></command>")
                if code == 401:
                    self._session = False
                    raise ToolError("Televizorius pamiršo ryšį, pabandykite dar kartą.")
        except httpx.HTTPError as exc:
            self._session = False
            raise ToolError(OFF) from exc


# ---------------- Wake-on-LAN ----------------

def wake_on_lan(mac: str, broadcast: str = "255.255.255.255", ip: str = "") -> None:
    """Siunčia „magišką paketą“. Su ip – ir į to tinklo transliacijos adresą (pvz. 192.168.1.255): Windows su
    keliais tinklo adapteriais (Tailscale, VPN) bendrą 255.255.255.255 dažnai išsiunčia ne į namų Wi-Fi."""
    raw = re.sub(r"[^0-9a-fA-F]", "", mac)
    if len(raw) != 12:
        raise ToolError("JARVIS_TV_MAC turi būti MAC adresas, pvz. A8:23:FE:12:34:56.")
    packet = b"\xff" * 6 + bytes.fromhex(raw) * 16
    targets = [broadcast]
    if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip.strip()):
        targets.append(ip.strip().rsplit(".", 1)[0] + ".255")
        # Ir tiesiai televizoriui: daug Wi-Fi maršrutizatorių transliacijos paketų miegančiam įrenginiui neperduoda,
        # o tiesioginis paketas nueina (Windows dar prisimena televizoriaus MAC ARP lentelėje)
        targets.append(ip.strip())
    log.info("Wake-on-LAN %s -> %s", mac, ", ".join(targets))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for target in targets:
            for port in (9, 7):
                try:
                    s.sendto(packet, (target, port))
                except OSError as exc:
                    log.warning("Wake-on-LAN į %s nepavyko: %s", target, exc)


def mac_from_arp(ip: str) -> str:
    """Įrenginio MAC iš ARP lentelės (kai televizorius įjungtas ir ką tik su juo kalbėjomės)."""
    try:
        out = subprocess.run(["arp", "-a", ip], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}", out)
    return m.group(0).replace("-", ":").upper() if m else ""


ARP_LINE = re.compile(r"\(?(\d+\.\d+\.\d+\.\d+)\)?\s+(?:at\s+)?((?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2})")
SSDP_SEARCH = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\n"
               "ST: urn:lge-com:service:webos-second-screen:1\r\n\r\n").encode()


def arp_table() -> dict[str, str]:
    """Visa ARP lentelė: MAC (A8:23:FE:12:34:56) -> IP. Windows ir Linux „arp -a“ formatai."""
    try:
        out = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    return {m.group(2).replace("-", ":").upper(): m.group(1) for m in ARP_LINE.finditer(out)}


def _local_ip_towards(ip: str) -> str:
    """Kompiuterio IP tame tinkle, kur televizorius (kad paieška neišeitų per Tailscale ar VPN)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((ip, 9))  # UDP connect nieko nesiunčia, tik parenka tinklo plokštę
            return s.getsockname()[0]
    except OSError:
        return ""


def ssdp_lg_tvs(near_ip: str = "", timeout: float = 2.0) -> list[str]:
    """LG webOS televizorių IP adresai tinkle (SSDP paieška, televizorius turi būti įjungtas)."""
    found: list[str] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        local = _local_ip_towards(near_ip) if near_ip else ""
        if local:
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local))
            except OSError:
                pass
        try:
            for _ in range(2):
                s.sendto(SSDP_SEARCH, ("239.255.255.250", 1900))
        except OSError as exc:
            log.warning("Televizoriaus paieška tinkle nepavyko: %s", exc)
            return found
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            s.settimeout(left)
            try:
                data, addr = s.recvfrom(4096)
            except OSError:
                break
            if b"lge" in data.lower() and addr[0] not in found:
                found.append(addr[0])
    return found


def find_tv_ip(mac: str, near_ip: str = "") -> str:
    """Televizoriaus IP, kai žinomu adresu (near_ip) jis neatsiliepia: pagal MAC ARP lentelėje, o jei MAC nesutampa
    (pvz. televizorius persijungė iš laido į Wi-Fi) – vienintelis rastas LG televizorius. Trunka ~2–3 s."""
    want = mac.replace("-", ":").upper()

    def by_mac() -> str:
        ip = arp_table().get(want, "") if want else ""
        return "" if ip == near_ip else ip  # Windows dar ilgai prisimena seną, nebeatsiliepiantį adresą

    if ip := by_mac():
        return ip
    # SSDP kartais neperduodamas (Wi-Fi maršrutizatoriai, keli tinklo adapteriai), todėl tuo pat metu tikriname
    # visą namų tinklą, kuris įrenginys turi atvirus webOS prievadus 3000/3001
    with ThreadPoolExecutor(max_workers=2) as pool:
        ssdp, scan = pool.submit(ssdp_lg_tvs, near_ip), pool.submit(scan_webos, near_ip)
        tvs, open_hosts = ssdp.result(), scan.result()
    if ip := by_mac():  # po SSDP atsakymo ir prisijungimų ARP lentelėje atsiranda ir televizorius
        return ip
    if tvs:
        return tvs[0] if len(tvs) == 1 else ""
    log.info("Televizoriaus paieška: SSDP nieko nerado, webOS prievadai atviri: %s; ARP lentelėje %s nėra.",
             ", ".join(open_hosts) or "niekur", want or "MAC")
    return open_hosts[0] if len(open_hosts) == 1 else ""


def _quick_port_open(ip: str, port: int) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=0.5):
            return True
    except OSError:
        return False


def scan_webos(near_ip: str, port_open: Callable[[str, int], bool] = _quick_port_open) -> list[str]:
    """Namų tinklo (x.x.x.1–254) įrenginiai, kurių abu webOS prievadai (3000 ir 3001) atviri."""
    local = _local_ip_towards(near_ip) if near_ip else ""
    base = (local or near_ip).rsplit(".", 1)[0] if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", local or near_ip) else ""
    if not base:
        return []
    hosts = [f"{base}.{n}" for n in range(1, 255) if f"{base}.{n}" != local]
    with ThreadPoolExecutor(max_workers=128) as pool:
        hits = list(pool.map(lambda ip: port_open(ip, 3001) and port_open(ip, 3000), hosts))
    return [ip for ip, hit in zip(hosts, hits) if hit]


# ---------------- Televizorius ----------------

ACTIONS = ["on", "off", "volume_up", "volume_down", "set_volume", "mute", "unmute", "channel_up", "channel_down",
           "play", "pause", "open_app", "youtube", "youtube_playlist", "youtube_next", "youtube_previous",
           "youtube_close", "rewind", "forward", "youtube_account", "button", "input", "message", "pair", "status",
           "look", "go3", "go3_profile", "go3_channel"]
YOUTUBE_RECENT = 3 * 3600  # „kita daina“ be žodžio „televizorius“ suprantama, jei YouTube televizoriuje leistas neseniai

# Pultelio mygtukai: lietuviški ir angliški pavadinimai -> webOS vardai
BUTTONS = {
    "left": "LEFT", "kaire": "LEFT", "kairen": "LEFT", "right": "RIGHT", "desine": "RIGHT", "desinen": "RIGHT",
    "up": "UP", "aukstyn": "UP", "virsun": "UP", "down": "DOWN", "zemyn": "DOWN", "apacion": "DOWN",
    "ok": "ENTER", "enter": "ENTER", "gerai": "ENTER", "patvirtink": "ENTER", "spausk": "ENTER",
    "back": "BACK", "atgal": "BACK", "home": "HOME", "pradzia": "HOME", "namai": "HOME", "exit": "EXIT",
}
ORDINALS = {"pirm": 1, "antr": 2, "trec": 3, "ketvirt": 4, "penkt": 5}
BOOT_WAIT = 35.0  # kiek sekundžių laukti, kol televizorius po Wake-on-LAN atsibus ir priims komandas
BOOT_SETTLE = 4.0  # atsibudus webOS dar kelias sekundes krauna programėlių paleidiklį
WATCH_FOR = 15 * 60.0  # kiek laiko laukti dingusio televizoriaus, kad praneštume, jog jis vėl pasiekiamas
WATCH_EVERY = 5.0
WATCH_SEARCH_EVERY = 60.0  # kas kiek laukiant ieškoti jo ir kitu adresu
PENDING_FOR = 3 * 60.0  # vėliau senos komandos nebevykdome: žmogus gal jau žiūri ką kita
NO_AUTO_WAKE = {"on", "off", "pair", "status", "look"}  # komandos, dėl kurių išjungto televizoriaus nežadiname
LOOK_HINT = " Pažiūrėkite į televizoriaus ekraną (veiksmas look) ir pasirinkite eilės numeriu."
WAKE_FAILED = ("Siunčiau įjungimo signalą, bet televizorius neatsibudo. Televizoriaus nustatymuose įjunkite "
               "„Įjungti per Wi-Fi“ (Bendrieji → Įrenginiai → TV valdymas; senesniuose – „Mobile TV On“) "
               "ir pabandykite dar kartą.")
PICKER_WAIT = 7.0  # kiek sekundžių laukti, kol atsidarys YouTube „Kas žiūri?“ langas
PLAY_CHECK_S = 6.0  # kiek laukti, kol YouTube ryšys praneš, kad paleistas paprašytas video
PROFILE_SETTLE = 3.0  # po paskyros pasirinkimo, kol YouTube pasiruoš priimti nuorodą į video
GO3_WAIT = 10.0  # Go3 kraunasi lėčiau: kiek laukti, kol atsiras profilių langas
GO3_HOME_WAIT = 6.0  # po profilio pasirinkimo, kol Go3 pradės rodyti tiesioginę TV
# Skaičiai žodžiais kanalų pavadinimuose: „TV trys“ -> tv3
DIGIT_WORDS = {"vienas": "1", "du": "2", "trys": "3", "tris": "3", "tri": "3", "keturi": "4", "penki": "5",
               "sesi": "6", "septyni": "7", "astuoni": "8", "devyni": "9", "plius": "plus", "pliusas": "plus",
               "pliusa": "plus", "pliuso": "plus"}


# Oficialūs Go3 Lietuva kanalų numeriai (go3.lt/api/products/lives, platform=SMART_TV, 2026-12-23).
# JARVIS_TV_GO3_CHANNELS juos pakeičia, jei televizoriuje numeriai kitokie.
GO3_CHANNELS = {
    1: "TV3", 2: "TV6", 3: "TV8", 4: "TV3 Plus", 8: "LRT", 9: "LNK", 10: "BTV", 11: "TV1", 12: "Info TV", 13: "2TV",
    14: "Lietuvos rytas", 15: "Delfi TV", 16: "LRT Plius", 17: "Balticum TV", 20: "Go3 Films", 23: "Viasat Kino",
    24: "Viasat Kino Action", 25: "Viasat Kino World", 26: "Viasat Kino Comedy", 27: "Viasat Epic Drama",
    29: "Balticum Auksinis", 30: "Duo Crime", 31: "Duo Comedy", 33: "FX Life", 34: "AMC", 35: "Duo Star",
    36: "Filmzone", 37: "Filmbox", 38: "Film UA Drama", 39: "Star Cinema", 40: "Bolt", 42: "Kino 7", 50: "TV Extra",
    52: "Kanal 7", 53: "Super Baltic", 60: "Viasat History", 61: "Viasat Explore", 62: "Viasat Nature",
    63: "National Geographic", 64: "History Channel", 65: "DocuBox", 66: "Discovery", 67: "TLC",
    68: "Investigation Discovery", 69: "Animal Planet", 70: "Travel Channel", 71: "Food Network", 72: "HGTV",
    73: "National Geographic Wild", 74: "History 2", 75: "Duo Drama", 76: "Travelxp", 80: "Go3 Sport 1",
    81: "Go3 Sport 2", 82: "Go3 Sport Open", 83: "Go3 Sport 3", 84: "Go3 Sport 4", 85: "Sport 1", 86: "Eurosport 1",
    87: "Eurosport 2", 88: "Setanta Sports", 89: "Setanta Sports 2", 92: "Prime Fight", 100: "Nickelodeon",
    101: "Nick Junior", 102: "Nicktoons", 103: "Kidzone Max", 104: "Kidzone Mini", 105: "Cartoon Network",
    110: "Euronews", 112: "BBC News", 113: "CNN", 115: "Freedom", 116: "RADA TV", 120: "MCM Top", 121: "RFM TV",
    122: "My Hits", 123: "Power Hit Radio", 124: "PWR Gold",
}
GO3_ALIASES = {"lrttelevizija": "lrt", "lietuvosrytastv": "lietuvosrytas", "go3filmai": "go3films",
               "eurosport": "eurosport1", "history": "historychannel", "setanta": "setantasports"}
# Kanalai, kuriuos užtenka pavadinti („įjunk BTV“): kitų pavadinimai gali reikšti ir programą, dainą ar svetainę
GO3_BARE = {"tv3", "tv6", "tv8", "tv3plus", "lrt", "lrtplus", "lnk", "btv", "tv1", "infotv", "2tv", "delfitv",
            "lietuvosrytas", "lietuvosrytastv"}


def _split_names(names: str | list[str]) -> list[str]:
    if isinstance(names, str):
        names = names.split(",")
    return [n.strip() for n in names if n.strip()]


def _channel_key(text: str) -> str:
    """„LRT Plius“ -> lrtplus, „TV trys“ -> tv3: kanalų pavadinimų palyginimui."""
    return "".join(DIGIT_WORDS.get(plain(w), plain(w)) for w in text.split())


def go3_word(words: list[str]) -> list[int]:
    """Žodžių, kurie sudaro „Go3“ („go3“, „go 3“, „gou trys“), indeksai; tuščia, jei Go3 nepaminėtas."""
    for i, w in enumerate(words):
        if w in ("go3", "gou3", "go3tv"):
            return [i]
        if w in ("go", "gou", "gol") and i + 1 < len(words) and words[i + 1] in ("3", "trys", "tris", "tri"):
            return [i, i + 1]
    return []


class LgTv:
    def __init__(self, ip: str = "", mac: str = "", key: str = "", data_dir: Path | None = None,
                 kind: str = "auto", webos: WebOS | None = None, netcast: NetCast | None = None,
                 wake: Callable[[str], None] | None = None, find_video: Callable[[str], str | None] | None = None,
                 arp: Callable[[str], str] | None = None, accounts: str | list[str] = "",
                 go3_profiles: str | list[str] = "", go3_channels: str | list[str] = "",
                 port_open: Callable[[str, int], bool] | None = None, clock: Callable[[], float] | None = None,
                 find_ip: Callable[[str, str], str] | None = None,
                 search: Callable[[str, bool], list[tuple[str, str]]] | None = None,
                 playlist_items: Callable[[str], list[str]] | None = None, now: Callable[[], float] | None = None,
                 title_of: Callable[[str, str], str] | None = None,
                 translate: Callable[[str], str] | None = None, fetch_image: Callable[[str], bytes] | None = None):
        self.ip = ip.strip()
        self.env_ip = self.ip  # .env JARVIS_TV_IP; tikras adresas gali pasikeisti (DHCP)
        self.accounts = _split_names(accounts)
        self.go3_profiles = _split_names(go3_profiles)  # Go3 profilių vardai ta tvarka, kaip ekrane (iš kairės)
        self.go3_channels = _split_names(go3_channels)  # Go3 kanalai jų numerių tvarka: 1-as, 2-as...
        self.channels = dict(enumerate(self.go3_channels, 1)) or dict(GO3_CHANNELS)  # numeris -> pavadinimas
        self.mac = mac.strip()
        self.kind = kind.strip().lower() or "auto"
        self.data_dir = Path(data_dir) if data_dir else None
        self.webos = webos or WebOS(self.ip, self.data_dir / "lg_tv.json" if self.data_dir else None)
        self.netcast = netcast or NetCast(self.ip, key)
        self.wake = wake or (lambda mac: wake_on_lan(mac, ip=self.ip))
        self.port_open = port_open or _port_open
        self.clock = clock or time.monotonic
        self.find_video = find_video or _youtube_first
        self.arp = arp or mac_from_arp
        self.find_ip = find_ip or find_tv_ip
        self.search = search or _youtube_search_list  # (video ID, grojaraščio ID) sąrašas
        self.playlist_items = playlist_items or _youtube_playlist_items
        self.title_of = title_of or _youtube_title  # (video, grojaraštis) -> pavadinimas atsakymui; „“ – nežinoma
        self.translate = translate or _to_english
        self.fetch_image = fetch_image or _fetch_image  # ekrano nuotraukos atsisiuntimas iš televizoriaus  # bendro pobūdžio muzikos paieška – angliškai
        self.now = now or time.time
        # Ryšys su YouTube televizoriuje (jarvis/yt_screen.py): žino, kas groja, ir gali paleisti video tiesiai.
        # Objektas su playing() -> video ID arba None (neprisijungta) ir play(video, playlist, index) -> bool.
        self.player = None
        self.announcer = None  # pranešimai, kai televizorius neatsibunda ar grįžta; nustato serveris
        self._wake_lock = threading.Lock()
        self._waking = 0  # veikiančio fono laukimo numeris (0 – nelaukiame)
        self._booting = False  # ar dabar siunčiame įjungimo signalą (o ne tik laukiame, kol atsiras)
        self._wake_id = 0
        self._pending: list[tuple[float, tuple[str, str, int, str]]] = []  # komandos, laukiančios televizoriaus
        self.background = lambda job: threading.Thread(target=job, name="jarvis-tv-on", daemon=True).start()
        state = self.webos._state()
        if self.ip and state.get("env_ip") == self.ip and state.get("found_ip"):
            self._use_ip(str(state["found_ip"]))  # anksčiau rastas naujas adresas

    @property
    def configured(self) -> bool:
        return bool(self.ip)

    def _is_netcast(self) -> bool:
        if self.kind in ("webos", "netcast"):
            return self.kind == "netcast"
        # auto: jei 3000/3001 prievadai uždaryti, o 8080 atviras – senas NetCast
        if self.port_open(self.ip, 3001) or self.port_open(self.ip, 3000):
            self.kind = "webos"
            return False
        if self.port_open(self.ip, 8080):
            self.kind = "netcast"
            return True
        return False

    def _known_mac(self) -> str:
        return self.mac or self.webos._state().get("mac", "")

    def _remember_mac(self) -> None:
        if not self._known_mac():
            mac = self.arp(self.ip)
            if mac:
                self.webos._save(mac=mac)

    def _use_ip(self, ip: str) -> None:
        self.ip = self.webos.ip = self.netcast.ip = ip

    def _rediscover(self) -> bool:
        """Televizorius neatsiliepia žinomu adresu: gal maršrutizatorius jam davė kitą IP? Ieškome tinkle."""
        try:
            found = self.find_ip(self._known_mac(), self.ip)
        except Exception as exc:  # paieška – tik pagalba, ne priežastis nutraukti komandą
            log.warning("Televizoriaus paieška tinkle: %s", exc)
            return False
        if not found or found == self.ip:
            if found:  # kol ieškojome, atsiliepė tuo pačiu adresu
                return self._reachable()
            log.info("Televizoriaus tinkle neradau (žinomas adresas %s, MAC %s).", self.ip, self._known_mac() or "?")
            return False
        log.info("Televizorius rastas kitu adresu: %s (buvo %s). Įsimenu.", found, self.ip)
        self._use_ip(found)
        self.webos._save(found_ip=found, env_ip=self.env_ip)
        return self._reachable()

    def run(self, action: str, value: str = "", amount: int = 0, account: str = "") -> str:
        if not self.configured:
            raise ToolError(SETUP)
        if action == "on":
            return self.power_on()
        if action == "off":
            self._forget_pending()
        can_wake = action not in NO_AUTO_WAKE and bool(self._known_mac())
        online = self._reachable() or (not self._waking and self._rediscover())  # laukiant ieško fono gija
        if not online:
            # Nelaukiame WebSocket ryšio (dar ~10 s tylos), kai televizoriaus akivaizdžiai nėra
            if not can_wake:
                if action in ("look", "pair"):
                    self._wait_for_tv(wake=False)
                raise ToolError(OFF)
            return self._wake_then(action, value, amount, account)
        try:
            return self._dispatch(action, value, amount, account)
        except ToolError as exc:
            # „Įjunk televizorių ir YouTube“: televizorius dar išjungtas – pažadiname ir kartojame
            if str(exc) != OFF or not can_wake:
                raise
            log.info("Televizorius nepasiekiamas, žadinu Wake-on-LAN ir kartoju „%s“.", action)
        return self._wake_then(action, value, amount, account)

    def _wake_then(self, action: str, value: str, amount: int, account: str) -> str:
        """Žadina televizorių ir įvykdo komandą. Su pranešimais – fone: Jarvis atsako iškart, o ne po 40 s tylos
        (logai, gruodžio 20 d.), ir pats pasako, kai komanda įvykdyta arba televizorius neatsibudo."""
        log.info("Televizorius išjungtas, žadinu Wake-on-LAN prieš „%s“.", action)
        if self.announcer is None:
            self.wake_and_wait()
            return self._dispatch(action, value, amount, account)
        self._wait_for_tv(wake=True, command=(action, value, amount, account))
        return STARTING

    # ---- laukimas fone ----
    def _wait_for_tv(self, wake: bool, command: tuple[str, str, int, str] | None = None) -> None:
        if self.announcer is None:
            return
        with self._wake_lock:
            if command is not None:
                self._pending.append((self.clock(), command))
            if self._waking and (self._booting or not wake):
                return  # jau žadiname ar laukiame – komanda tik prisideda prie laukiančių
            self._booting = wake
            self._wake_id += 1
            self._waking = job = self._wake_id  # ankstesnis laukimas (jei buvo) baigiasi
        self.background(lambda: self._wait_job(job, wake))

    def _forget_pending(self) -> None:
        """„Išjunk televizorių“: nebežadiname ir nebevykdome, kas dar laukė."""
        with self._wake_lock:
            self._pending.clear()
            self._waking, self._booting = 0, False

    def _wait_job(self, job: int, wake: bool) -> None:
        def stopped() -> bool:
            return self._waking != job

        missing = not wake  # apie grįžimą pranešame tik tada, kai žmogus jau žino, kad televizoriaus nėra
        try:
            online = False
            if wake:
                try:
                    self.wake_and_wait(stopped)
                    online = True
                except ToolError:
                    if stopped():
                        return
                    self._booting = False  # pakartota komanda vėl žadins
                    log.info("Televizorius po įjungimo signalo neatsibudo.")
                    self.announcer.add("Televizorius neįsijungė: jis neatsiliepia į įjungimo signalą ir namų tinkle "
                                       "jo nerandu. Įjunk jį pulteliu, o kai jį pamatysiu, pasakysiu.", kind="tv")
                    missing = True
            if not online and not self._watch(stopped):
                return
            self._tv_is_back(job, missing)
        finally:
            with self._wake_lock:
                if self._waking == job:
                    self._waking, self._booting = 0, False
                    self._pending.clear()

    def _watch(self, stopped: Callable[[], bool]) -> bool:
        """Laukia, kol dingęs televizorius vėl atsilieps (pvz. įjungtas pulteliu)."""
        until = self.clock() + WATCH_FOR
        search = self.clock() + WATCH_SEARCH_EVERY
        while self.clock() < until and not stopped():
            self.webos.sleep(WATCH_EVERY)
            found = self._reachable()
            if not found and self.clock() >= search:
                found = self._rediscover()
                search = self.clock() + WATCH_SEARCH_EVERY
            if found and not stopped():
                self.webos.sleep(BOOT_SETTLE)
                return not stopped()
        return False

    def _tv_is_back(self, job: int, missing: bool) -> None:
        with self._wake_lock:
            if self._waking != job:
                return
            commands = [c for at, c in self._pending if self.clock() - at <= PENDING_FOR]
            self._pending.clear()
            self._waking, self._booting = 0, False
        said = []
        for command in commands:
            try:
                said.append(str(self._dispatch(*command)))
            except ToolError as exc:
                said.append(str(exc))
        if missing:
            said.insert(0, "Televizorius vėl pasiekiamas.")
        elif said:
            said.insert(0, "Televizorius įsijungė.")
        if said:
            self.announcer.add(" ".join(said), kind="tv")

    def _dispatch(self, action: str, value: str, amount: int, account: str = "") -> str:
        if self._is_netcast():
            return self._run_netcast(action, amount)
        return self._run_webos(action, value, amount, account)

    def _reachable(self) -> bool:
        ports = {"netcast": (8080,), "webos": (3001, 3000)}.get(self.kind, (3001, 3000, 8080))
        with ThreadPoolExecutor(max_workers=len(ports)) as pool:  # kartu, kad išjungto nelauktume kelis kartus
            return any(pool.map(lambda p: self.port_open(self.ip, p), ports))

    def wake_and_wait(self, stopped: Callable[[], bool] = lambda: False) -> None:
        """Žadina televizorių ir laukia, kol jis priims komandas (Wake-on-LAN kartojamas, paketas gali dingti)."""
        mac = self._known_mac()
        deadline = self.clock() + BOOT_WAIT
        sent = 0.0
        while self.clock() < deadline and not stopped():
            if self.clock() >= sent:
                if sent:  # atsibudęs televizorius galėjo gauti kitą IP
                    if self._rediscover():
                        self.webos.sleep(BOOT_SETTLE)
                        return
                    if stopped():
                        break
                self.wake(mac)
                sent = self.clock() + 5
            if self._reachable():
                self.webos.sleep(BOOT_SETTLE)
                return
            self.webos.sleep(1.0)
        raise ToolError(WAKE_FAILED)

    def power_on(self) -> str:
        mac = self._known_mac()
        if not mac:
            raise ToolError("Kad Jarvis galėtų įjungti televizorių, reikia jo MAC adreso: įrašykite JARVIS_TV_MAC "
                            "į .env arba vieną kartą pasakykite bet kokią komandą, kai televizorius įjungtas.")
        self.wake(mac)
        # Fone kartoja žadinimą ir, jei televizorius neatsibudo, tai pasako: anksčiau „Įjungiu televizorių“ skambėjo
        # kaip pavykęs veiksmas, nors televizorius likdavo išjungtas (logai, gruodžio 20 d.)
        self._wait_for_tv(wake=True)
        return "Įjungiu televizorių."

    def _installed_app(self, name: str) -> tuple[str, str] | None:
        """Ieško tarp televizoriuje įdiegtų programėlių (pavadinimas gali būti išgirstas kreivai)."""
        wanted = plain(name).replace(" ", "")
        if not wanted:
            return None
        found = self.webos.requests([("ssap://com.webos.applicationManager/listApps", None)])[0]
        apps = {plain(str(a.get("title", ""))).replace(" ", ""): (str(a["id"]), str(a.get("title", "")))
                for a in found.get("apps", []) if a.get("id")}
        if wanted in apps:
            return apps[wanted]
        starts = [k for k in apps if k.startswith(wanted) or wanted.startswith(k) and len(k) >= 3]
        if starts:
            return apps[min(starts, key=len)]
        close = difflib.get_close_matches(wanted, list(apps), n=1, cutoff=0.75)
        return apps[close[0]] if close else None

    def screenshot(self) -> bytes:
        """Televizoriaus ekrano nuotrauka (webOS tv/executeOneShot) JPEG baitais."""
        res = self.webos.requests([("ssap://tv/executeOneShot", None)])[0]
        uri = str(res.get("imageUri", ""))
        if not uri:
            raise ToolError("Televizorius ekrano nuotraukos nedavė.")
        try:
            return self.fetch_image(uri)
        except Exception as exc:
            raise ToolError(f"Nepavyko gauti televizoriaus ekrano nuotraukos: {exc}") from exc

    def _look(self) -> ToolText:
        image = self.screenshot()
        black = False
        try:
            import io

            from PIL import Image

            from .tools.screen import to_jpeg

            picture = Image.open(io.BytesIO(image))
            black = picture.convert("L").getextrema()[1] < 24  # šviesiausias taškas beveik juodas
            image = to_jpeg(picture, max_side=1280)
        except Exception as exc:  # be PIL siunčiame, kaip gavome
            log.debug("TV nuotraukos sumažinti nepavyko: %s", exc)
        showing = self._showing(self._foreground())
        where = f" (atidaryta: {showing})" if showing else ""
        if black:
            # Go3, Netflix ir kt. saugo vaizdą nuo kopijavimo: televizorius grąžina visiškai juodą nuotrauką
            raise ToolError(f"Televizoriaus ekrano nuotrauka juoda{where}: ši programa neleidžia fotografuoti "
                            "ekrano. Paklausk vartotojo, kelintas profilis ar kanalas reikalingas.")
        return ToolText(f"Televizoriaus ekrano vaizdas{where}. Profilius, paskyras ir kanalus skaičiuok iš kairės "
                        "(ar iš viršaus), pradedant nuo 1, ir rinkis eilės numeriu; Go3 kanalui – numeriu prie kanalo, jei jis "
                        "matomas.", image)

    def _run_webos(self, action: str, value: str, amount: int, account: str = "") -> str:
        if action == "look":
            return self._look()
        if action == "go3":
            self._go3_open(restart=False)
            return "Atidarau Go3 televizoriuje."
        if action == "go3_profile":
            return self._go3_profile(value)
        if action == "go3_channel":
            return self._go3_channel(value, amount)
        if action in ("channel_up", "channel_down") and self._foreground() == self._go3_app(required=False):
            # Go3 tiesioginėje TV kanalus perjungia pultelio CH+/CH- mygtukai, ne televizoriaus imtuvas
            n = max(1, min(amount or 1, 20))
            self.webos.buttons(["CHANNELUP" if action == "channel_up" else "CHANNELDOWN"] * n)
            return "Kitas Go3 kanalas." if action == "channel_up" else "Ankstesnis Go3 kanalas."
        step = max(1, min(amount or 3, 20))
        calls: dict[str, tuple[list[tuple[str, dict | None]], str]] = {
            "off": ([("ssap://system/turnOff", None)], "Išjungiu televizorių."),
            "volume_up": ([("ssap://audio/volumeUp", None)] * step, "Televizorius garsiau."),
            "volume_down": ([("ssap://audio/volumeDown", None)] * step, "Televizorius tyliau."),
            "set_volume": ([("ssap://audio/setVolume", {"volume": max(0, min(amount, 100))})],
                           f"Televizoriaus garsas {max(0, min(amount, 100))}."),
            "mute": ([("ssap://audio/setMute", {"mute": True})], "Televizorius nutildytas."),
            "unmute": ([("ssap://audio/setMute", {"mute": False})], "Televizoriaus garsas įjungtas."),
            "channel_up": ([("ssap://tv/channelUp", None)], "Kitas kanalas."),
            "channel_down": ([("ssap://tv/channelDown", None)], "Ankstesnis kanalas."),
            "play": ([("ssap://media.controls/play", None)], "Tęsiu."),
            "pause": ([("ssap://media.controls/pause", None)], "Pauzė."),
            "pair": ([("ssap://system.notifications/createToast", {"message": "Jarvis prijungtas"})],
                     "Televizorius susietas su Jarvis."),
        }
        if action in calls:
            reqs, reply = calls[action]
            self.webos.requests(reqs)
            self._remember_mac()
            return reply
        if action == "status":
            vol, fg = self.webos.requests([("ssap://audio/getVolume", None),
                                           ("ssap://com.webos.applicationManager/getForegroundAppInfo", None)])
            self._remember_mac()
            level = vol.get("volume", vol.get("volumeStatus", {}).get("volume"))
            muted = vol.get("mute", vol.get("volumeStatus", {}).get("muteStatus"))
            shown = self._showing(str(fg.get("appId", "")))
            head = "Televizorius įjungtas" + (f", rodoma {shown}" if shown else "")
            if level is None:
                return head + "."
            return f"{head}, garsas {level}" + (", nutildytas." if muted else ".")
        if action == "message":
            self.webos.requests([("ssap://system.notifications/createToast", {"message": value[:200] or "Jarvis"})])
            return "Parodžiau televizoriuje."
        if action == "youtube_account":
            return self._pick_account(value)
        if action == "button":
            name = BUTTONS.get(plain(value), value.strip().upper())
            if name not in set(BUTTONS.values()):
                raise ToolError(f"Nežinau pultelio mygtuko „{value}“.")
            self.webos.buttons([name] * max(1, min(amount or 1, 10)))
            return "Paspaudžiau."
        if action == "input":
            m = re.search(r"\d", value)
            input_id = f"HDMI_{m.group(0)}" if m else value.upper()
            self.webos.requests([("ssap://tv/switchInput", {"inputId": input_id})])
            return f"Perjungiu į {input_id.replace('_', ' ')}."
        if action == "open_app":
            app = APPS.get(plain(value)) or next((a for k, a in APPS.items() if plain(value).startswith(k[:4])), None)
            app = app or self._installed_app(value)  # „Go3“ ir kitos televizoriuje įdiegtos programėlės
            if not app:
                raise ToolError(f"Televizoriuje neradau programėlės „{value}“.")
            self.webos.requests([("ssap://system.launcher/launch", {"id": app[0]})])
            return f"Atidarau {app[1]} televizoriuje."
        if action in ("youtube", "youtube_playlist"):
            return self._youtube(value, account, playlist=action == "youtube_playlist", another=amount == 1)
        if action in ("youtube_next", "youtube_previous"):
            return self._youtube_step(1 if action == "youtube_next" else -1)
        if action == "youtube_close":
            self.webos.requests([("ssap://system.launcher/close", {"id": APPS["youtube"][0]})])
            return "Uždarau YouTube televizoriuje."
        if action in ("rewind", "forward"):
            self.webos.requests([(f"ssap://media.controls/{'rewind' if action == 'rewind' else 'fastForward'}", None)])
            return "Atsuku atgal." if action == "rewind" else "Prasuku į priekį."
        raise ToolError("Šios komandos televizorius nepalaiko.")

    def _showing(self, app_id: str) -> str:
        """Kas rodoma ekrane („YouTube: Imagine Dragons“, „Go3“), kad Claude žinotų, ką žmogus mato."""
        if not app_id or app_id in ("com.webos.app.home", "com.webos.app.launcher"):
            return ""
        titles = {"youtube.leanback.v4": "YouTube", "com.webos.app.livetv": "televizija"}
        titles |= {i: t for i, t in APPS.values() if i not in titles}
        if app_id == self.webos._state().get("go3_app"):
            return "Go3"
        title = titles.get(app_id, app_id)
        yt = self._yt()
        if app_id == APPS["youtube"][0] and self.recent_youtube() and yt.get("query"):
            title += f": {yt['query']}"
        return title

    # ---------------- Go3 ----------------

    def _foreground(self) -> str:
        app = self.webos.requests([("ssap://com.webos.applicationManager/getForegroundAppInfo", None)])[0]
        return str(app.get("appId", ""))

    def _go3_app(self, required: bool = True) -> str:
        """Go3 programėlės ID televizoriuje (randamas vieną kartą ir įsimenamas data/lg_tv.json)."""
        known = self.webos._state().get("go3_app", "")
        if known:
            return known
        found = self._installed_app("go3")
        if not found:
            if required:
                raise ToolError("Televizoriuje neradau Go3 programėlės. Įdiekite ją iš LG Content Store.")
            return ""
        self.webos._save(go3_app=found[0])
        return found[0]

    def _go3_open(self, restart: bool) -> bool:
        """Atidaro Go3. restart=True – iš naujo, kad atsirastų profilių langas. Grąžina True, jei teko paleisti."""
        app = self._go3_app()
        running = self._foreground() == app
        if running and not restart:
            return False
        calls: list[tuple[str, dict | None]] = []
        if running:
            calls.append(("ssap://system.launcher/close", {"id": app}))
        calls.append(("ssap://system.launcher/launch", {"id": app}))
        self.webos.requests(calls)
        self._remember_mac()
        return True

    def _go3_profile(self, value: str) -> str:
        index = self.account_index(value, self.go3_profiles)
        if index is None:
            if self.go3_profiles:
                raise ToolError(f"Neradau Go3 profilio „{value}“. Yra: {', '.join(self.go3_profiles)}.")
            raise ToolError("Nežinau Go3 profilių vardų. Sakykite, kelintą profilį pasirinkti, pvz. „Go3 antras "
                            "profilis“, arba įrašykite JARVIS_TV_GO3_PROFILES į .env." + LOOK_HINT)
        self._go3_open(restart=True)
        self.webos.sleep(GO3_WAIT)
        # Profilių eilė: pirma į patį kairį kraštą, tada į reikiamą profilį ir patvirtinti
        self._press_profile(index, 5)
        self.webos._save(go3_profile=index)  # „Go3 LNK“ vėliau pasirinks tą patį profilį
        if index <= len(self.go3_profiles):
            return f"Įjungiu Go3, profilis „{self.go3_profiles[index - 1]}“."
        return f"Įjungiu Go3, {index}-as profilis."

    def go3_channel_number(self, value: str) -> int | None:
        """„5“, „penktas“, „LRT“, „TV trys“ -> kanalo numeris Go3 (pavadinimai iš self.channels)."""
        exact = self._go3_exact(value)
        if exact:  # „Kino 7“, „2TV“: skaičius – pavadinimo dalis, ne kanalo numeris
            return exact
        words = [plain(w) for w in value.split() if plain(w)]
        for i, w in enumerate(words):
            n = read_number(words, i)
            if n and 0 < n[0] < 1000 and not (i > 0 and words[i - 1] == "tv"):
                return n[0]
            for stem, num in ORDINALS.items():
                if w.startswith(stem):
                    return num
        return self.go3_channel_index(value)

    def _go3_exact(self, value: str) -> int | None:
        key = _channel_key(value)
        numbers = {_channel_key(name): n for n, name in self.channels.items()}
        return numbers.get(key) or numbers.get(GO3_ALIASES.get(key, "")) if key else None

    def go3_channel_index(self, value: str) -> int | None:
        """Kanalo numeris pagal pavadinimą frazėje („įjunk LRT Plius kanalą“ -> LRT Plius, ne LRT)."""
        exact = self._go3_exact(value)
        if exact or not _channel_key(value):
            return exact
        words = value.split()
        for size in range(len(words) - 1, 0, -1):  # ilgiausias pavadinimas, sudarytas iš gretimų žodžių
            for i in range(len(words) - size + 1):
                found = self._go3_exact(" ".join(words[i:i + size]))
                if found:
                    return found
        numbers = {_channel_key(name): n for n, name in self.channels.items()}
        close = difflib.get_close_matches(_channel_key(value), list(numbers), n=1, cutoff=0.8)
        # „tv2“ panašus į „tv1“, bet skaičius pavadinime turi sutapti
        if close and re.sub(r"\D", "", close[0]) == re.sub(r"\D", "", _channel_key(value)):
            return numbers[close[0]]
        return None

    def _go3_channel(self, value: str, amount: int) -> str:
        number = amount if 0 < amount < 1000 else self.go3_channel_number(value)
        if number is None:
            raise ToolError(f"Neradau Go3 kanalo „{value}“. Sakykite kanalo numerį arba vieną iš: "
                            f"{', '.join(list(self.channels.values())[:10])}.")
        if self._go3_open(restart=False):
            self.webos.sleep(GO3_WAIT)
            if self.go3_profiles or self.webos._state().get("go3_profile"):
                # profilių langas: paskutinį kartą pasirinktas profilis (arba pirmas)
                last = self._last("go3_profile")
                if last > 1:
                    self._press_profile(last, 5)
                else:
                    self.webos.buttons(["ENTER"])
                self.webos.sleep(GO3_HOME_WAIT)
        # Tiesioginėje TV kanalą perjungia pultelio skaičių mygtukai
        self.webos.buttons(list(str(number)), gap=0.25)
        name = self.channels.get(number, "")
        return f"Go3 perjungiu į {name}." if name else f"Go3 perjungiu į {number} kanalą."

    def _press_profile(self, index: int, left: int) -> None:
        """Profilių eilėje: į patį kairį kraštą, tada į `index`-ą (nuo 1) ir patvirtinti."""
        self.webos.buttons(["LEFT"] * left + ["RIGHT"] * (max(1, index) - 1) + ["ENTER"])

    def _last(self, key: str) -> int:
        value = self.webos._state().get(key, 1)
        return value if isinstance(value, int) and 0 < value < 10 else 1

    def account_index(self, value: str, names: list[str] | None = None) -> int | None:
        """„Ingrida“, „Ingridos“, „antrą“, „2“ -> paskyros eilės numeris (nuo 1) arba None."""
        names = self.accounts if names is None else names
        words = [plain(w) for w in value.split() if plain(w)]
        for w in words:
            if w.isdigit() and 0 < int(w) <= 9:
                return int(w)
            for stem, n in ORDINALS.items():
                if w.startswith(stem):
                    return n
        for i, name in enumerate(names, 1):
            first = plain(name.split()[0]) if name.split() else ""
            stem = first[:max(4, len(first) - 2)]
            if stem and any(w.startswith(stem) or w == first for w in words):
                return i
        for i, name in enumerate(names, 1):  # kreivai išgirstas vardas: „Alvintas“ -> Almintas
            first = plain(name.split()[0]) if name.split() else ""
            if len(first) >= 5 and any(len(w) >= 5 and w[0] == first[0] and
                                       difflib.SequenceMatcher(None, w, first).ratio() >= 0.8 for w in words):
                return i
        return None

    # ---------------- YouTube ----------------

    def _yt(self) -> dict:
        state = self.webos._state().get("yt", {})
        return state if isinstance(state, dict) else {}

    def _youtube_launch(self, video: str, playlist: str = "", index: int | None = None,
                        index_in_list: int | None = None) -> None:
        """Paleidžia video (ir grojaraštį) YouTube programėlėje; jei reikia – pirma „Kas žiūri?“ paskyra."""
        app = APPS["youtube"][0]
        running = self._foreground() == app if (index or video and self.accounts) else False
        if index or (video and self.accounts and not running):
            # YouTube paleistas iš naujo rodo „Kas žiūri?“, o ten nuoroda į video pasimeta.
            # Pirmiausia pasirenkame paskyrą (paprašytą, paskutinę naudotą arba pirmą), tik tada leidžiame video.
            self._open_youtube_picker(running)
            self._press_profile(index or self._last("youtube_account"), 4)
            if index:
                self.webos._save(youtube_account=index)
            self.webos.sleep(PROFILE_SETTLE)
        payload: dict[str, Any] = {"id": app}
        target = "&".join(x for x in (f"v={video}" if video else "", f"list={playlist}" if playlist else "") if x)
        if target:
            payload["contentId"] = video or playlist
            payload["params"] = {"contentTarget": target}
        if target or not index:
            self.webos.requests([("ssap://system.launcher/launch", payload)])
        if video:
            self._ensure_playing(video, playlist, index_in_list)

    def _ensure_playing(self, video: str, playlist: str, pos: int | None) -> None:
        """YouTube kartais nuorodą praleidžia (pvz. jau atidarytas kitame lange). Jei per YouTube ryšį matome,
        kad groja ne tai, paleidžiame tiesiai per jį – kaip telefono „Žiūrėti per TV“."""
        player = self.player
        if player is None:
            return
        try:
            if player.playing() is None:
                return  # ryšio su YouTube nėra – pasikliaujame paleidimu
            deadline = self.clock() + PLAY_CHECK_S
            asked = 0.0
            while self.clock() < deadline:
                if player.playing() == video:
                    return
                if hasattr(player, "refresh") and self.clock() - asked >= 2.0:
                    player.refresh()  # YouTube ne visada pats praneša apie video, paleistą nuoroda
                    asked = self.clock()
                self.webos.sleep(0.5)
            log.info("YouTube nepaleido %s po paleidimo – leidžiu per YouTube ryšį.", video)
            player.play(video, playlist, pos)
        except Exception as exc:  # pagalba, ne priežastis nutraukti komandą
            log.warning("YouTube ryšys: %s", exc)

    def _remember_play(self, query: str, video: str, playlist: str = "", pos: int = 0) -> None:
        yt = self._yt()
        history = [h for h in yt.get("history", []) if isinstance(h, str)]
        played = [x for x in (playlist or video,) if x]
        self.webos._save(yt={"query": query, "video": video, "playlist": playlist, "pos": pos, "time": self.now(),
                             "kind": "playlist" if playlist else "video",
                             "history": (history + ([video] if video else []))[-30:],
                             "played": ([x for x in yt.get("played", []) if x not in played] + played)[-30:]})

    def _youtube(self, value: str, account: str = "", playlist: bool = False, another: bool = False) -> str:
        # Whisper „kalėdinės“ dažnai išgirsta kaip „kaledinės“, „kaleidinės“ (o tai jau kaleidoskopai)
        value = re.sub(r"\bkal(?:ei|e)din", "kalėdin", value, flags=re.I)
        index = self._account_or_fail(account) if account else None
        who = f" ({self._account_name(index)})" if index else ""
        video, plist = "", ""
        query = value
        if value and generic_music(value):
            # „geriausios kalėdinės dainos“ lietuviškai randa lietuviškas dainas ir chorus; žmogus tikisi
            # pasaulio hitų, todėl tokią paiešką darome angliškai, o „dainos“ (daugiskaita) – grojaraštis
            try:
                query = world_hits(self.translate(value) or value)
            except Exception as exc:
                log.debug("Paieškos vertimas: %s", exc)
            playlist = playlist or plural_songs(value)
        if value and (playlist or another):
            # „surask kitą kalėdinį grojaraštį“: praleidžiame tai, kas jau buvo leista
            played = set(self._yt().get("played", [])) if another else set()
            for vid, pl in self.search(query, playlist):
                if (pl or vid) not in played:
                    video, plist = vid, pl
                    break
        elif value:
            video = self.find_video(query) or ""
        if plist and not video:  # naujas paieškos formatas duoda tik grojaraštį – imame jo pirmą dainą
            items = self.playlist_items(plist)
            video = items[0] if items else ""
        title = self._title(video, plist) if video or plist else ""
        named = f"„{title}“" if title else value
        player = self.player
        if video and not index and player is not None and self._yt().get("playlist", "") == plist:
            try:
                same = player.playing() == video
            except Exception:
                same = False
            if same:  # tas pats jau groja – nieko nekeičiame, tik pasakome
                self._remember_play(value, video, plist)
                return f"Televizoriuje tai jau groja: {named}."
        self._youtube_launch(video, plist, index)
        if video or plist:
            self._remember_play(value, video, plist)
            what = "grojaraštį" if plist else ""
            return f"Paleidžiu YouTube televizoriuje{who}: {(what + ' ') if what else ''}{named}."
        if value:
            return f"YouTube neradau „{value}“, tik atidariau YouTube televizoriuje{who}."
        return f"Atidarau YouTube televizoriuje{who}."

    def _title(self, video: str, playlist: str) -> str:
        try:
            return (self.title_of(video, playlist) or "").strip()
        except Exception as exc:  # pavadinimas – tik patogumui
            log.debug("YouTube pavadinimas: %s", exc)
            return ""

    def _youtube_step(self, step: int) -> str:
        """„Kita daina“ / „ankstesnė daina“: kitas grojaraščio įrašas arba kitas paieškos rezultatas."""
        yt = self._yt()
        if not yt.get("video") and not yt.get("playlist"):
            raise ToolError("Nežinau, kas dabar groja televizoriuje. Sakykite, ką paleisti, pvz. "
                            "„paleisk kalėdines dainas per televizorių“.")
        if yt.get("playlist"):
            items = self.playlist_items(yt["playlist"])
            # vieta pagal dabar grojantį video (patikimiau nei saugomas numeris)
            current = items.index(yt["video"]) if yt.get("video") in items else int(yt.get("pos", 0))
            pos = current + step
            if not items or not 0 <= pos < len(items):
                raise ToolError("Tai buvo paskutinė grojaraščio daina." if step > 0 else
                                "Tai pirma grojaraščio daina.")
            self._youtube_launch(items[pos], yt["playlist"], index_in_list=pos)
            self._remember_play(yt.get("query", ""), items[pos], yt["playlist"], pos)
            return "Kita daina." if step > 0 else "Ankstesnė daina."
        history = [h for h in yt.get("history", []) if isinstance(h, str)]
        if step < 0:
            if len(history) < 2:
                raise ToolError("Ankstesnės dainos neturiu.")
            video = history[-2]
            self._youtube_launch(video)
            self.webos._save(yt=yt | {"video": video, "history": history[:-1], "time": self.now()})
            return "Ankstesnė daina."
        played = set(yt.get("played", [])) | set(history)
        video = next((vid for vid, pl in self.search(yt.get("query", ""), False) if vid and vid not in played), "")
        if not video:
            raise ToolError("Daugiau tinkamų dainų neradau. Sakykite, ką paleisti.")
        self._youtube_launch(video)
        self._remember_play(yt.get("query", ""), video)
        return "Kita daina."

    def recent_youtube(self) -> bool:
        yt = self._yt()
        return bool(yt.get("video") or yt.get("playlist")) and self.now() - float(yt.get("time", 0)) < YOUTUBE_RECENT

    def _account_or_fail(self, value: str) -> int:
        index = self.account_index(value)
        if index is None:
            if self.accounts:
                raise ToolError(f"Neradau paskyros „{value}“. Yra: {', '.join(self.accounts)}." + LOOK_HINT)
            raise ToolError("Nežinau paskyrų vardų. Sakykite, kelintą paskyrą pasirinkti, pvz. „pasirink antrą "
                            "paskyrą“, arba įrašykite JARVIS_TV_YOUTUBE_ACCOUNTS į .env." + LOOK_HINT)
        return index

    def _account_name(self, index: int) -> str:
        return f"„{self.accounts[index - 1]}“" if index <= len(self.accounts) else f"{index}-a paskyra"

    def _open_youtube_picker(self, running: bool) -> None:
        """„Kas žiūri?“ langas rodomas tik paleidus YouTube, todėl jau atidarytą YouTube uždarome ir paleidžiame
        iš naujo (kitaip mygtukų paspaudimai nueina į rodomą video, ne į paskyrų sąrašą)."""
        calls: list[tuple[str, dict | None]] = []
        if running:
            calls.append(("ssap://system.launcher/close", {"id": APPS["youtube"][0]}))
        calls.append(("ssap://system.launcher/launch", {"id": APPS["youtube"][0]}))
        self.webos.requests(calls)
        self.webos.sleep(PICKER_WAIT)

    def _pick_account(self, value: str) -> str:
        if self.go3_profiles and self.account_index(value) is None and \
                self.account_index(value, self.go3_profiles) is not None:
            return self._go3_profile(value)  # „pasirink Ingridos paskyrą“, kai toks vardas yra tik Go3
        index = self._account_or_fail(value)
        self._open_youtube_picker(self._foreground() == APPS["youtube"][0])
        # Pirma į patį kairį kraštą, tada į reikiamą paskyrą ir patvirtinti
        self._press_profile(index, 4)
        self.webos._save(youtube_account=index)  # kitą kartą „Kas žiūri?“ pasirenkama ta pati paskyra
        if index <= len(self.accounts):
            return f"Renkuosi YouTube paskyrą „{self.accounts[index - 1]}“."
        return f"Renkuosi {index}-ą YouTube paskyrą."

    def _run_netcast(self, action: str, amount: int) -> str:
        if action == "pair":
            return self.netcast.show_key()
        keys = {"off": ("power_off", "Išjungiu televizorių."), "volume_up": ("volume_up", "Televizorius garsiau."),
                "volume_down": ("volume_down", "Televizorius tyliau."), "mute": ("mute", "Garsas perjungtas."),
                "unmute": ("mute", "Garsas perjungtas."), "channel_up": ("channel_up", "Kitas kanalas."),
                "channel_down": ("channel_down", "Ankstesnis kanalas."), "play": ("play", "Tęsiu."),
                "pause": ("pause", "Pauzė."), "input": ("input", "Perjungiu įvestį."), "status": ("ok", "Televizorius įjungtas.")}
        if action not in keys:
            raise ToolError("Senas LG televizorius šios komandos nepalaiko: tik įjungti, išjungti, garsą ir kanalus.")
        key, reply = keys[action]
        times = max(1, min(amount or 3, 20)) if action in ("volume_up", "volume_down") else 1
        self.netcast.key_press(key, times)
        return reply

    def export(self) -> dict | None:
        """Nustatymai telefonui: IP, MAC, tipas ir raktai (kad televizoriaus nereikėtų patvirtinti antrą kartą)."""
        if not self.ip:
            return None
        return {"ip": self.ip, "mac": self._known_mac(), "kind": self.kind,
                "client_key": self.webos._state().get("client_key", ""), "netcast_key": self.netcast.key,
                # telefonas be kompiuterio irgi gali pasirinkti YouTube paskyrą („pasirink Ingridos paskyrą“)
                "youtube_accounts": list(self.accounts),
                "youtube_account": self._last("youtube_account"),  # kurią paskyrą rinktis „Kas žiūri?“ lange
                # Go3: programėlės ID televizoriuje, profiliai ir kanalai – kad telefonas mokėtų tą patį
                "go3_app": self.webos._state().get("go3_app", ""), "go3_profiles": list(self.go3_profiles),
                "go3_channels": self._channel_list()}

    def _channel_list(self) -> list[str]:
        """Kanalai sąrašu numerių tvarka, kaip jų tikisi telefonas; „-“ – tokio numerio nėra."""
        return [self.channels.get(n, "-") for n in range(1, max(self.channels) + 1)]

    def tool(self) -> Tool:
        return tool(
            "lg_tv",
            "LG televizorius tame pačiame tinkle. Veiksmai: on, off, volume_up/volume_down (amount – kiek žingsnių), "
            "set_volume (amount 0–100), mute, unmute, channel_up, channel_down, play, pause, "
            "open_app (value: youtube, netflix, spotify, prime, disney, browser, tv), youtube (value – ką ieškoti; su žodžiu "
            "„naujausias“, pvz. „naujausias Samoškos video“, paleidžiamas naujausias to kanalo įrašas; amount 1 – „kitą“, "
            "dar neleistą), youtube_playlist (value – kokio grojaraščio ieškoti, pvz. „kalėdinės dainos“; amount 1 – "
            "kitą grojaraštį), youtube_next / youtube_previous (kita / ankstesnė daina: „pakeisk dainą“), "
            "youtube_close (uždaryti YouTube), rewind / forward (atsukti / prasukti), "
            "youtube_account (value – paskyros vardas arba eilės numeris YouTube „Kas žiūri?“ lange), "
            "button (value: left, right, up, down, ok, back, home; amount – kiek kartų), "
            "input (value: HDMI 1, HDMI 2...), message (value – tekstas ekrane), pair, status (ar įjungtas, kas rodoma "
            "ekrane, garsas), look (nufotografuoti televizoriaus ekraną ir jį pamatyti: kai reikia rasti Go3 profilį, "
            "kanalą ar YouTube paskyrą pagal pavadinimą, kurio nežinai, ar kai klausia, kas rodoma ekrane; tada "
            "rinkis eilės numeriu), "
            "go3 (atidaryti Go3), go3_profile (value – Go3 profilio vardas arba eilės numeris), "
            "go3_channel (value – kanalo pavadinimas, pvz. BTV, LRT, TV3: numerius Jarvis žino pats, neklausk jų; arba "
            "amount – kanalo numeris Go3). "
            "channel_up/channel_down, kai atidarytas Go3, perjungia Go3 kanalus. "
            "Jei prašyme minimas televizorius ar TV (ir kreivai išgirstas, pvz. „tebidizulio“), YouTube ir kitus "
            "veiksmus atlik šiuo įrankiu televizoriuje, ne kompiuterio naršyklėje.",
            {"action": {"type": "string", "enum": ACTIONS},
             "value": {"type": "string", "description": "Programa, paieška, įvestis ar tekstas; kitaip tuščia"},
             "amount": {"type": "integer", "description": "Žingsniai ar garsumas; kitaip 0"},
             "account": {"type": "string", "description": "Tik su youtube: kurią YouTube paskyrą pasirinkti prieš "
                                                          "paleidžiant (vardas ar eilės numeris); kitaip tuščia"}},
            lambda a: self.run(str(a.get("action", "status")), str(a.get("value", "") or ""), int(a.get("amount", 0) or 0),
                               str(a.get("account", "") or "")),
        )

    # ---- greitos komandos ----
    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        toks = [(w, plain(w)) for w in text.split()]
        toks = [(o, p) for o, p in toks if p and p not in FILLER]
        words = [p for _, p in toks]
        if not words or len(words) > 12:
            return None
        go3 = self._match_go3(words, toks)
        if go3:
            return go3
        tv_idx = [i for i, w in enumerate(words) if (is_tv_word(w) or w in ("tv", "lg"))
                  and not (w == "tv" and i + 1 < len(words) and (words[i + 1][:1].isdigit() or words[i + 1] in DIGIT_WORDS))]
        # „video apie televizorių“: Whisper dažnai „per“ išgirsta kaip „apie“
        tv_idx += [i for i, w in enumerate(words) if w == "apie" and (i + 1 in tv_idx or (
            i + 2 in tv_idx and words[i + 1].startswith("youtub")))]
        picked = self._match_account(words, toks, bool(tv_idx))
        if picked:
            return picked
        if not tv_idx:
            # „kita daina“, „pakeisk dainą“ be „per televizorių“ – tik jei YouTube televizoriuje leistas neseniai
            return self._match_youtube_control(toks, bare=True) if self.recent_youtube() else None
        rest = [w for i, w in enumerate(words) if i not in tv_idx]
        rest_orig = [o for i, (o, _) in enumerate(toks) if i not in tv_idx]

        def act(action: str, value: str = "", amount: int = 0):
            return "lg_tv", {"action": action, "value": value, "amount": amount}

        first = rest[0] if rest else ""
        if any(w.startswith(("susiek", "suporuok", "prijunk")) for w in rest):
            return act("pair")
        control = self._match_youtube_control(list(zip(rest_orig, rest)), bare=False)
        if control:
            return control
        if any(w.startswith("youtub") or w in ("jutub", "jutuba", "jutube") for w in rest):
            yt = next(i for i, w in enumerate(rest) if w.startswith("youtub") or w in ("jutub", "jutuba", "jutube"))
            # paieška gali būti ir prieš „YouTube“: „Samoškos naujausią YouTube video per televizorių“
            # tik paskutinis sakinys prieš „YouTube“: „Televizorius yra įjungtas. Dabar įjunk YouTube ir ...“
            start = max((i + 1 for i, o in enumerate(rest_orig[:yt]) if o.endswith((".", ",", "!", "?", ";"))),
                        default=0)
            before = [o for o, p in zip(rest_orig[start:yt], rest[start:yt]) if p not in QUERY_SKIP]
            # „... ir paleisk kalėdines dainas“: veiksmažodžiai ne paieškos dalis
            pairs = [(o, p) for o, p in zip(rest_orig[yt + 1:], rest[yt + 1:]) if p not in STOP | ON_VERBS | FIND_VERBS]
            while pairs and pairs[0][1] in ("ir", "ta", "tą"):  # „įjunk YouTube ir naujausią Samoškos video“
                pairs.pop(0)
            query = " ".join(before + [o for o, _ in pairs])
            return act("youtube", query.strip(" ,.?!"))
        media = [o for o, p in zip(rest_orig, rest) if p not in QUERY_SKIP]
        if first in ON_VERBS | FIND_VERBS and any(p.startswith(MEDIA_WORDS) for p in rest):
            # „paleisk Samoškos naujausią video per televizorių“ – YouTube paieška, ne televizoriaus įjungimas
            return act("youtube", " ".join(media).strip(" ,.?!"))
        for w in rest:
            for key in ("netflix", "spotify", "disney", "prime", "narsykl", "narsykle"):
                if w.startswith(key[:6]):
                    return act("open_app", "browser" if key.startswith("narsyk") else key)
        if any(w.startswith("hdmi") for w in rest) or any(w.startswith(("ivest", "saltin")) for w in rest):
            num = next((w for w in rest if w.isdigit()), "")
            hd = next((w for w in rest if w.startswith("hdmi")), "")
            digit = num or re.sub(r"\D", "", hd)
            return act("input", f"HDMI {digit}" if digit else "")
        if any(w.startswith(("garsas", "garsa", "garsuma")) for w in rest):
            for i in range(len(rest)):
                n = read_number(rest, i)
                if n and n[0] <= 100:
                    return act("set_volume", amount=n[0])
        louder = any(w.startswith(LOUDER) for w in rest)
        if louder or any(w.startswith(QUIETER) for w in rest):
            level = next((n[0] for i in range(len(rest)) if (n := read_number(rest, i))), None)
            if level is not None and level <= 100 and any(w in ("iki", "ties", "ant") for w in rest):
                return act("set_volume", amount=level)  # „pritildyk iki aštuonių“ – lygis, ne aštuoni žingsniai
            if any(not w.startswith(LOUDER + QUIETER + VOLUME_WORDS) and w not in VOLUME_SKIP and
                   word_number(w) is None for w in rest):
                return None  # „pritildyk televizorių keštuonių“ (iki aštuonių): neaišku kiek – supras Claude
            return act("volume_up" if louder else "volume_down", amount=_steps(rest))
        if any(w.startswith(("nutildyk", "tyla")) for w in rest):
            return act("mute")
        if any(w.startswith("kanal") for w in rest):
            down = any(w.startswith(("ankstesn", "atgal", "zemyn", "praeit")) for w in rest)
            if any(not w.startswith(CHANNEL_WORDS) and w not in VOLUME_SKIP for w in rest):
                return None  # „įjunk BTV kanalą“, „penktas kanalas“ – konkretus kanalas, ne „kitas“
            return act("channel_down" if down else "channel_up")
        if any(w.startswith(("pauz", "pristabdyk", "sustabdyk")) for w in rest):
            return act("pause")
        if first in ("tesk", "testi") or any(w == "toliau" for w in rest):
            return act("play")
        if first in OFF_VERBS:
            return act("off")
        if first in ON_VERBS:
            return act("on")
        if any(w.startswith(("rodyk", "parodyk", "parasyk")) for w in rest[:1]) and len(rest) > 1:
            return act("message", " ".join(rest_orig[1:]).strip(" ,.?!"))
        return None


    def _match_youtube_control(self, toks: list[tuple[str, str]], bare: bool):
        """„pakeisk dainą“, „kita daina“, „ankstesnė daina“, „surask kitą kalėdinį grojaraštį“, „uždaryk YouTube“,
        „atsuk atgal“, „prasuk į priekį“. bare – be žodžio „televizorius“: tik aiškios valdymo komandos."""
        def act(action: str, value: str = "", amount: int = 0):
            return "lg_tv", {"action": action, "value": value, "amount": amount}

        words = [p for _, p in toks]
        yt_word = any(is_youtube_word(w) for w in words)
        another = any(w in NEXT_WORDS for w in words)
        change = any(w in CHANGE_VERBS for w in words)
        prev = any(w.startswith(PREV_WORDS) for w in words)
        playlist = any(w.startswith(PLAYLIST_WORDS) for w in words)

        def control_word(p: str) -> bool:
            return (p in YT_SKIP or p in NEXT_WORDS or p.startswith(PREV_WORDS) or p.startswith(PLAYLIST_WORDS)
                    or p.startswith(CLOSE_VERBS + REWIND_WORDS + FORWARD_WORDS) or is_youtube_word(p)
                    or is_tv_word(p) or p in ("tv", "lg", "i", "priek", "prieki", "atgal"))

        query = [o for o, p in toks if not control_word(p)]
        content = [o for o in query if not plain(o).startswith(MEDIA_WORDS)]
        if any(w.startswith(REWIND_WORDS) for w in words) and not content:
            return act("rewind")
        if any(w.startswith(FORWARD_WORDS) for w in words) and not content:
            return act("forward")
        if (another or change or prev) and not content and not playlist:
            if bare and not (change or any(w.startswith(MEDIA_WORDS) for w in words)):
                return None  # „kitas“ vienas – neaišku ko
            return act("youtube_previous" if prev else "youtube_next")
        if bare:
            return None
        if yt_word and any(w.startswith(CLOSE_VERBS) for w in words) and not content:
            return act("youtube_close")
        if playlist:
            return act("youtube_playlist", " ".join(query).strip(" ,.?!"), 1 if another else 0)
        if another and content and (yt_word or any(w.startswith(MEDIA_WORDS) for w in words)):
            return act("youtube", " ".join(query).strip(" ,.?!"), 1)
        return None

    def _match_go3(self, words: list[str], toks: list[tuple[str, str]]):
        """„įjunk Go3“, „Go3 Ingridos profilis“, „Go3 penktas kanalas“, „perjunk į LRT kanalą“."""
        def act(action: str, value: str = "", amount: int = 0):
            return "lg_tv", {"action": action, "value": value, "amount": amount}

        idx = go3_word(words)
        if any(w.startswith("telefon") for w in words):
            return None  # „atidaryk Go3 telefone“ – telefono programėlė, ne televizorius
        channel_word = any(w.startswith("kanal") for w in words)
        if not idx:
            # be „Go3“: žinomas kanalo pavadinimas su žodžiu „kanalas“, po „perjunk į ...“ arba vien „įjunk BTV“
            if not self.configured or any(w.startswith(("youtub", "hdmi", "ivest")) for w in words):
                return None
            if any(w in QUESTION_WORDS for w in words):
                return None  # „ką rodo BTV kanalas“ – klausimas, ne perjungimas
            rest = [o for o, p in toks if not p.startswith(("kanal", "perjunk", "persijunk", "ijunk", "paleisk",
                                                             "rodyk", "parodyk")) and not p.startswith(TV_WORDS)]
            name = " ".join(rest).strip(" ,.?!")
            if channel_word or words[0].startswith(("perjunk", "persijunk")):
                index = self.go3_channel_index(name)
            elif _channel_key(name) in GO3_BARE and len(rest) < len(words):
                index = self._go3_exact(name)
            else:
                return None
            return act("go3_channel", self.channels[index]) if index else None
        rest_toks = [t for i, t in enumerate(toks) if i not in idx]
        rest = [p for _, p in rest_toks]
        if any(w.startswith(("profil", "paskyr", "akaunt", "account")) for w in rest):
            cands = [o for o, p in rest_toks if not p.startswith(("profil", "paskyr", "akaunt", "account"))
                     and self.account_index(o, self.go3_profiles) is not None]
            return act("go3_profile", cands[0].strip(" ,.?!")) if cands else act("go3")
        if self.go3_profiles and any(w.startswith(("pasirink", "rinkis", "isrink")) for w in rest):
            cands = [o for o, p in rest_toks if self.account_index(o, self.go3_profiles) is not None]
            if cands:
                return act("go3_profile", cands[0].strip(" ,.?!"))
        if channel_word:
            if any(w.startswith(("ankstesn", "atgal", "zemyn", "praeit")) for w in rest):
                return act("channel_down")
            if any(w.startswith(("kit", "sekant", "auksty", "toliau")) for w in rest) and \
                    not any(w[:1].isdigit() for w in rest):
                return act("channel_up")
        skip = ("kanal", "ijunk", "paleisk", "atidaryk", "perjunk", "persijunk", "rodyk", "parodyk", "nr", "numer")
        value = " ".join(o for o, p in rest_toks if not p.startswith(skip) and not p.startswith(TV_WORDS)).strip(" ,.?!")
        exact = self._go3_exact("go3 " + value) or self._go3_exact(value) if value else None  # „Go3 Sport 1“
        if exact:
            return act("go3_channel", self.channels[exact])
        if value and (self.go3_channel_number(value) is not None):
            index = self.go3_channel_index(value)
            if index and not any(plain(w)[:1].isdigit() or plain(w).startswith(tuple(ORDINALS)) for w in value.split()):
                return act("go3_channel", self.channels[index])
            return act("go3_channel", value)
        return act("go3")

    def _match_account(self, words: list[str], toks: list[tuple[str, str]], tv: bool):
        """„pasirink Ingridos paskyrą“, „YouTube antra paskyra“, „televizoriuje pasirink Almintą“,
        „per televizorių pasirink Almintas paskyrą ir paleisk kalėdines dainas“ (paskyra + paieška)."""
        about_account = any(w.startswith(ACCOUNT_WORDS) for w in words)
        youtube = any(w.startswith("youtub") or w in ("jutub", "jutuba", "jutube") for w in words)
        choose = any(w.startswith(("pasirink", "rinkis", "isrink")) for w in words)
        # „... ir paleisk kalėdines dainas“: paieška po paleidimo veiksmažodžio
        skip = ACCOUNT_WORDS + ("youtub", "pasirink", "rinkis", "isrink")

        def is_cand(o: str, p: str) -> bool:
            return not p.startswith(skip) and (self.account_index(o) is not None or (
                not youtube and self.account_index(o, self.go3_profiles) is not None))

        first = next((i for i, (o, p) in enumerate(toks) if is_cand(o, p)), len(toks))
        play = next((i for i, w in enumerate(words) if w in PLAY_VERBS and i > first), len(words))
        cands = [(o, p) for o, p in toks[:play] if is_cand(o, p)]
        names = [o for o, p in cands if not p.isdigit() and not p.startswith(tuple(ORDINALS))]
        if about_account and cands and (tv or youtube or choose):
            value = (names or [o for o, _ in cands])[0]
        elif choose and names:  # „pasirink Ingridą“: tik su .env įrašytu vardu
            value = names[0]
        else:
            return None
        value = value.strip(" ,.?!")
        # vardas yra tik tarp Go3 profilių – renkamės Go3 profilį
        go3 = not youtube and names and self.account_index(value) is None
        query = [o for o, p in toks[play + 1:] if p not in STOP | ON_VERBS | FIND_VERBS and not is_tv_word(p)
                 and not p.startswith("youtub") and p not in ("jutub", "jutuba", "jutube", "tv")]
        while query and plain(query[0]) in ("ir", "ta"):
            query.pop(0)
        if query and not go3:
            return "lg_tv", {"action": "youtube", "value": " ".join(query).strip(" ,.?!"), "amount": 0,
                             "account": value}
        return "lg_tv", {"action": "go3_profile" if go3 else "youtube_account", "value": value, "amount": 0}


QUESTION_WORDS = {"ka", "kas", "kada", "kiek", "ar", "kur", "koks", "kokia", "koki", "kokie", "kokius", "kodel", "kelintas"}
LOUDER = ("garsiau", "pagarsink", "garsint")
QUIETER = ("tyliau", "patylink", "pritildyk", "sumazink")
VOLUME_WORDS = ("gars", "truput", "zingsn", "padaryk")
VOLUME_SKIP = {"per", "i", "ir", "dar", "siek", "tiek", "biski", "kiek", "labai", "daug", "ta", "sita", "vel"}
CHANNEL_WORDS = ("kanal", "kit", "sekan", "toliau", "aukst", "ankstesn", "atgal", "zemyn", "praeit", "perjunk",
                 "persijunk", "ijunk", "paleisk", "pakeisk", "parodyk", "rodyk", "pasirink")


def _steps(words: list[str]) -> int:
    for i in range(len(words)):
        n = read_number(words, i)
        if n and 0 < n[0] <= 20:
            return n[0]
    return 0


def _port_open(ip: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def _fetch_image(uri: str) -> bytes:
    # televizoriaus nuotraukos adresas – jo paties HTTPS su savo pasirašytu sertifikatu
    r = httpx.get(uri, timeout=8, verify=False)
    r.raise_for_status()
    return r.content


def youtube_search(query: str) -> tuple[str, bool]:
    """(paieškos frazė, ar norima naujausio) – tas pats kaip kompiuterio YouTube (tools/chrome.py)."""
    from .tools.chrome import newest_query

    return newest_query(query)


def youtube_pick(query: str, fetch: Callable[[str], str]) -> str | None:
    """Vaizdo įrašo ID televizoriui; „naujausias X video“ – naujausias X kanalo įrašas."""
    from .tools.chrome import find_video

    found = find_video(query, fetch)
    return found[0] if found else None


_PLAYLIST_WATCH = re.compile(r'"watchEndpoint":\{"videoId":"([\w-]{11})","playlistId":"((?:PL|OL|RD)[\w-]+)"')
_PLAYLIST_ID = re.compile(r'"(?:playlistId|contentId)":"((?:PL|OL)[\w-]{10,})"')
YOUTUBE_PLAYLISTS_ONLY = "&sp=EgIQAw%3D%3D"
YOUTUBE_PLAYLIST = "https://www.youtube.com/playlist?list={id}"


def youtube_search_list(query: str, playlist: bool, fetch: Callable[[str], str]) -> list[tuple[str, str]]:
    """Paieškos rezultatai: [(video ID, grojaraščio ID)]. Grojaraščiams – pirmas jo video ir grojaraščio ID."""
    from urllib.parse import quote_plus

    from .tools.chrome import YOUTUBE_SEARCH, YOUTUBE_VIDEOS_ONLY, _VIDEO

    html = fetch(YOUTUBE_SEARCH.format(q=quote_plus(query)) + (YOUTUBE_PLAYLISTS_ONLY if playlist else YOUTUBE_VIDEOS_ONLY))
    found: list[tuple[str, str]] = []
    if playlist:
        for vid, pl in _PLAYLIST_WATCH.findall(html):
            if pl not in (p for _, p in found):
                found.append((vid, pl))
        for pl in _PLAYLIST_ID.findall(html):  # naujas puslapio formatas: tik grojaraščio ID
            if pl not in (p for _, p in found):
                found.append(("", pl))
        return found
    for vid in _VIDEO.findall(html):
        if vid not in (v for v, _ in found):
            found.append((vid, ""))
    return found


def youtube_playlist_items(playlist: str, fetch: Callable[[str], str]) -> list[str]:
    """Grojaraščio video ID eilės tvarka. Imami tik šio grojaraščio įrašai: puslapyje yra ir kitų video
    (pvz. viršelio ar rekomendacijų), kurie anksčiau pakliūdavo į sąrašo pradžią."""
    html = fetch(YOUTUBE_PLAYLIST.format(id=playlist))
    items: list[str] = []
    for vid in re.findall(r'"playlistVideoRenderer":\{"videoId":"([\w-]{11})"', html):
        if vid not in items:
            items.append(vid)
    if items:
        return items
    indexed = re.findall(r'"watchEndpoint":\{"videoId":"([\w-]{11})","playlistId":"%s","index":(\d+)'
                         % re.escape(playlist), html)
    for vid, _ in sorted(indexed, key=lambda x: int(x[1])):
        if vid not in items:
            items.append(vid)
    return items


def _youtube_search_list(query: str, playlist: bool) -> list[tuple[str, str]]:
    from .tools.chrome import _default_fetch

    try:
        return youtube_search_list(query, playlist, _default_fetch)
    except Exception as exc:
        log.warning("YouTube paieška: %s", exc)
        return []


def _youtube_playlist_items(playlist: str) -> list[str]:
    from .tools.chrome import _default_fetch

    try:
        return youtube_playlist_items(playlist, _default_fetch)
    except Exception as exc:
        log.warning("YouTube grojaraštis: %s", exc)
        return []


_META_TITLE = re.compile(r'<meta (?:name|property)="(?:og:)?title" content="([^"]+)"')


def youtube_title(video: str, playlist: str, fetch: Callable[[str], str]) -> str:
    """Grojaraščio arba video pavadinimas iš YouTube puslapio (oEmbed neveikia video, kurių neleidžiama įterpti)."""
    import html as htmlmod

    page = fetch(YOUTUBE_PLAYLIST.format(id=playlist) if playlist else f"https://www.youtube.com/watch?v={video}")
    m = _META_TITLE.search(page)
    return htmlmod.unescape(m.group(1)).strip() if m else ""


def _youtube_title(video: str, playlist: str = "") -> str:
    from .tools.chrome import _default_fetch

    return youtube_title(video, playlist, _default_fetch)


# Bendro pobūdžio muzikos paieška („geriausios kalėdinės dainos“): be vardų ir pavadinimų, be „lietuviškos“
GENERIC_STEMS = ("geriaus", "populiar", "zinomiaus", "mylimiaus", "kaledin", "naujamet", "dain", "muzik", "hit",
                 "linksm", "ramio", "ramu", "ramia", "sokiu", "sokio", "romantisk", "klasikin", "pasaul", "visu",
                 "laik", "metu", "top", "geros", "gera", "gerai", "nauj", "senos", "seno", "vakarel", "sventin",
                 "zieminis", "zieminiu", "ziem", "grojaras", "playlist", "pleilist", "mix", "miksa", "rinkin",
                 "kurios", "kuri", "grojam", "kasmet", "kiekvien")
GENERIC_SKIP = {"ir", "su", "is", "per", "be", "pati", "pacios", "pacias", "daugiausiai", "labiausiai", "kur", "visada",
                "kaledu", "kaledoms", "kaledas", "metais"}
LOCAL_STEMS = ("lietuv", "lt")
PLURAL_SONGS = ("dainas", "dainos", "dainu", "hitai", "hitus", "hitu", "hitai")


def _like(word: str, stems: tuple[str, ...]) -> bool:
    """Ar žodis prasideda viena iš šaknų, atlaidžiai balso atpažinimo klaidoms („kolediniam“ ~ „kaledin“)."""
    for stem in stems:
        if word.startswith(stem):
            return True
        if len(stem) >= 5 and len(word) >= len(stem) and \
                difflib.SequenceMatcher(None, word[:len(stem)], stem).ratio() >= 0.8:
            return True
    return False


def generic_music(text: str) -> bool:
    words = [plain(w) for w in text.split() if plain(w)]
    if not words or any(w.startswith(LOCAL_STEMS) for w in words):
        return False
    return all(w in GENERIC_SKIP or w.isdigit() or _like(w, GENERIC_STEMS) for w in words) and \
        any(_like(w, ("dain", "muzik", "hit", "grojaras", "playlist", "pleilist", "mix", "kaledin")) for w in words)


def plural_songs(text: str) -> bool:
    return any(plain(w).startswith(PLURAL_SONGS) for w in text.split())


def world_hits(query: str) -> str:
    """„Christmas songs“ -> „best Christmas songs“: ieškome populiariausių pasaulyje, ne bet kokių."""
    words = query.lower().split()
    if any(w.startswith(("best", "top", "popular", "greatest", "hit")) for w in words) or "most" in words:
        return query
    return f"best {query}"


def _to_english(text: str) -> str:
    from .translate import Translator

    return Translator(timeout=4).translate(text, "en", "lt")[0]


def _youtube_first(query: str) -> str | None:
    from .tools.chrome import _default_fetch

    try:
        return youtube_pick(query, _default_fetch)
    except Exception as exc:  # be interneto – tiesiog atidarysime YouTube
        log.warning("YouTube paieška: %s", exc)
        return None


TV_WORDS = ("televizor", "teliki", "telika", "telikas", "televiz", "tely")


def is_tv_word(word: str) -> bool:
    """„televizorių“, „televizoriuje“ ir kreivai išgirsti „tevizoriu“, „tebeviziorius“."""
    if word.startswith(TV_WORDS):
        return True
    return len(word) >= 8 and word.startswith("te") and any(
        difflib.SequenceMatcher(None, word, t).ratio() >= 0.75 for t in ("televizoriu", "televizoriuje", "televizorius"))
FILLER = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a", "tai", "man", "mano", "per",
          "i", "ant", "is", "in", "on"}
STOP = {"per", "i", "in", "on", "ant"}
ON_VERBS = {"ijunk", "paleisk", "uzdek", "ijungti", "startuok", "pazadink"}
OFF_VERBS = {"isjunk", "isjungti", "uzgesink", "issijunk"}
FIND_VERBS = {"surask", "rask", "ieskok", "parodyk", "rodyk", "pastatyk", "uzleisk", "leisk", "paleisti", "paleist",
              "pales", "paleis", "ijungti", "atidaryk", "atidaryti", "atidarykit", "atsidaryk"}
# Žodžiai, rodantys, kad norima vaizdo įrašo („paleisk ... video per televizorių“)
MEDIA_WORDS = ("video", "vaizdo", "klip", "dain", "filmuk", "irasa", "irasas")
# Ne paieškos žodžiai prieš „YouTube“ ar be jo
# YouTube valdymas balsu (žodžiai be lietuviškų raidžių, kaip po plain())
NEXT_WORDS = {"kita", "kitas", "kitos", "kitokia", "kitoki", "sekanti", "sekancia", "sekantis", "sekancias"}
CHANGE_VERBS = {"pakeisk", "keisk", "praleisk", "perjunk", "pakeiskit", "pakeist"}
PREV_WORDS = ("ankstesn", "buvusi", "pries tai")
PLAYLIST_WORDS = ("playlist", "pleilist", "plelist", "pleylist", "grojaras", "grojarast", "grajaras", "miksa", "mix")
CLOSE_VERBS = ("uzdaryk", "isjunk", "isjungti")
REWIND_WORDS = ("atsuk",)
FORWARD_WORDS = ("prasuk", "pirmyn")
# „paskyrą“, ir kreivai išgirsta: „paskerą“, „akantą“
ACCOUNT_WORDS = ("paskyr", "pasker", "paskir", "profil", "akaunt", "akant", "akount", "account")
PLAY_VERBS = {"paleisk", "paleis", "pales", "paleist", "paleisti", "uzleisk", "leisk", "pastatyk", "ijunk"}
QUERY_SKIP = ON_VERBS | FIND_VERBS | STOP | {"ir", "ta", "dabar", "ten", "kokia", "koki", "kazkoki"}
YT_SKIP = QUERY_SKIP | CHANGE_VERBS | {"suras", "surask", "rask", "ieskok", "paieskok", "nors", "bet", "dar", "kokia",
                                      "koki", "viena", "kokia", "nors", "jau", "tai", "sita", "ta"}


def is_youtube_word(word: str) -> bool:
    return word.startswith("youtub") or word in ("jutub", "jutuba", "jutube", "jutubas")
