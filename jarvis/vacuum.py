"""Xiaomi siurblys robotas balsu: „įjunk siurblį“, „sustabdyk siurblį“, „siurbly, grįžk į bazę“, „kiek siurblio baterijos“.

Valdoma tiesiai namų Wi-Fi tinkle per Xiaomi miio protokolą (UDP 54321), be debesies ir be mokamų raktų.
Reikia siurblio IP adreso ir „tokeno“ (32 simbolių rakto), kurį vieną kartą ištraukia nemokamas
Xiaomi Cloud Tokens Extractor (žr. README).

Kokias komandas supranta konkretus modelis, Jarvis sužino pats iš viešos Xiaomi MIoT specifikacijos
(miot-spec.org) ir ją išsaugo data/ aplanke. Senesni Roborock modeliai valdomi jų senomis komandomis.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import socket
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

from .lt import plain, plural
from .tools.base import Tool, ToolError, tool

log = logging.getLogger("jarvis")

SETUP = ("Siurblys neprijungtas. Į .env failą įrašykite JARVIS_VACUUM_IP ir JARVIS_VACUUM_TOKEN "
         "(kaip juos gauti, parašyta README).")
PORT = 54321
SPEC_INSTANCES = "https://miot-spec.org/miot-spec-v2/instances?status=all"
SPEC_INSTANCE = "https://miot-spec.org/miot-spec-v2/instance"


class MiioError(Exception):
    pass


class Unreachable(ToolError):
    """Siurblys neatsako šiuo IP (gal maršrutizatorius jam davė kitą adresą)."""


HELLO = bytes.fromhex("21310020" + "ff" * 28)
# Siurbliui dingus ieškoma iškart, pirmą pusvalandį – kas minutę, vėliau (matyt, jis išjungtas) – kas 10 min.
REDISCOVER_EVERY_S = 10 * 60
MISSING_EVERY_S = 60
WAITING_FOR_S = 30 * 60
NOT_FOUND = ("Siurblys neatsako, o paieškojęs visame namų tinkle jo neradau. Greičiausiai jis išjungtas arba dar "
             "neprisijungė prie Wi-Fi. Kai tik atsiras, pranešiu.")
FOUND_FILE = "vacuum.json"  # data/: paskutinis rastas siurblio IP (kai jis pasikeičia)


def hello_targets(ip: str) -> list[str]:
    """Kur siųsti miio „hello“: transliacija ir visi to paties /24 tinklo adresai (Windows transliaciją
    kartais siunčia ne į tą tinklo plokštę, todėl paklausiame ir kiekvieno adreso atskirai)."""
    targets = ["255.255.255.255"]
    parts = ip.strip().split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        net = ".".join(parts[:3])
        targets.append(f"{net}.255")
        targets += [f"{net}.{i}" for i in range(1, 255)]
    return targets


def scan_hello(targets: list[str], timeout: float = 2.0) -> list[str]:
    """IP adresai, iš kurių atėjo miio atsakymas į „hello“ (visi Xiaomi įrenginiai tinkle)."""
    found: list[str] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for target in targets:
            try:
                s.sendto(HELLO, (target, PORT))
            except OSError:
                continue
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            s.settimeout(left)
            try:
                data, (addr, _) = s.recvfrom(4096)
            except socket.timeout:
                break
            except OSError:
                # Windows: kai kuris adresas atsako „port unreachable“, recvfrom meta ConnectionResetError
                # (10054). Anksčiau paieška čia nutrūkdavo per 0,03 s ir siurblio niekada nerasdavo.
                continue
            if data[:2] == b"\x21\x31" and addr not in found:
                found.append(addr)
    return found


# ---------------- miio protokolas ----------------

class Miio:
    """Minimalus Xiaomi miio klientas: AES-128-CBC, raktas ir IV iš tokeno (kaip python-miio)."""

    def __init__(self, ip: str, token: str, timeout: float = 5.0, transport: Callable[[bytes], bytes] | None = None):
        self.ip = ip.strip()
        try:
            self.token = bytes.fromhex(token.strip())
        except ValueError as exc:
            raise ToolError("JARVIS_VACUUM_TOKEN turi būti 32 šešioliktainiai simboliai.") from exc
        if len(self.token) != 16:
            raise ToolError("JARVIS_VACUUM_TOKEN turi būti 32 šešioliktainiai simboliai.")
        self.key = hashlib.md5(self.token).digest()
        self.iv = hashlib.md5(self.key + self.token).digest()
        self.timeout = timeout
        self.transport = transport or self._udp
        self._lock = threading.Lock()
        self._id = random.randint(1, 9000)
        self._did = 0
        self._stamp = 0
        self._stamp_at = 0.0

    # -- šifravimas --
    def encrypt(self, data: bytes) -> bytes:
        from cryptography.hazmat.primitives import padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        padder = padding.PKCS7(128).padder()
        padded = padder.update(data) + padder.finalize()
        enc = Cipher(algorithms.AES(self.key), modes.CBC(self.iv)).encryptor()
        return enc.update(padded) + enc.finalize()

    def decrypt(self, data: bytes) -> bytes:
        from cryptography.hazmat.primitives import padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        dec = Cipher(algorithms.AES(self.key), modes.CBC(self.iv)).decryptor()
        padded = dec.update(data) + dec.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        return unpadder.update(padded) + unpadder.finalize()

    def packet(self, payload: bytes, did: int, stamp: int) -> bytes:
        body = self.encrypt(payload)
        header = struct.pack(">HHIII", 0x2131, 32 + len(body), 0, did, stamp)
        checksum = hashlib.md5(header + self.token + body).digest()
        return header + checksum + body

    def parse(self, data: bytes) -> tuple[int, int, bytes]:
        """Atsakymas -> (did, stamp, iššifruotas turinys)."""
        if len(data) < 32:
            raise MiioError("per trumpas atsakymas")
        magic, length, _, did, stamp = struct.unpack(">HHIII", data[:16])
        if magic != 0x2131:
            raise MiioError("ne miio atsakymas")
        body = data[32:length]
        if not body:
            return did, stamp, b""
        if hashlib.md5(data[:16] + self.token + body).digest() != data[16:32]:
            raise MiioError("neteisingas tokenas (kontrolinė suma nesutampa)")
        return did, stamp, self.decrypt(body)

    # -- tinklas --
    def _udp(self, packet: bytes) -> bytes:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(self.timeout)
            s.sendto(packet, (self.ip, PORT))
            data, _ = s.recvfrom(4096)
            return data

    def _hello(self) -> None:
        hello = bytes.fromhex("21310020" + "ff" * 28)
        did, stamp, _ = self.parse(self.transport(hello))
        self._did, self._stamp, self._stamp_at = did, stamp, time.monotonic()

    def send(self, method: str, params: Any = None) -> Any:
        with self._lock:
            try:
                if not self._did or time.monotonic() - self._stamp_at > 60:
                    self._hello()
                self._id += 1
                msg = {"id": self._id, "method": method, "params": [] if params is None else params}
                stamp = self._stamp + int(time.monotonic() - self._stamp_at) + 1
                raw = self.transport(self.packet(json.dumps(msg, separators=(",", ":")).encode(), self._did, stamp))
                _, _, body = self.parse(raw)
            except socket.timeout as exc:
                self._did = 0
                raise Unreachable("Siurblys neatsako. Ar jis įjungtas ir tame pačiame Wi-Fi tinkle?") from exc
            except OSError as exc:
                self._did = 0
                raise Unreachable("Nepavyko susisiekti su siurbliu (tinklo klaida).") from exc
            except MiioError as exc:
                self._did = 0
                raise ToolError(f"Siurblys atmetė komandą: {exc}.") from exc
        try:
            reply = json.loads(body.decode("utf-8", errors="replace").rstrip("\x00"))
        except ValueError as exc:
            raise ToolError("Siurblys atsakė nesuprantamai.") from exc
        if "error" in reply:
            raise ToolError(f"Siurblys grąžino klaidą: {reply['error'].get('message', reply['error'])}.")
        return reply.get("result")


# ---------------- MIoT specifikacija ----------------

@dataclass
class Spec:
    start: tuple[int, int] | None = None   # (siid, aiid)
    stop: tuple[int, int] | None = None
    pause: tuple[int, int] | None = None
    dock: tuple[int, int] | None = None
    battery: tuple[int, int] | None = None  # (siid, piid)
    status: tuple[int, int] | None = None
    status_names: dict[int, str] | None = None

    def to_json(self) -> dict:
        return {k: (list(v) if isinstance(v, tuple) else v) for k, v in self.__dict__.items()}

    @classmethod
    def from_json(cls, data: dict) -> "Spec":
        out = cls()
        for k, v in data.items():
            if k == "status_names":
                out.status_names = {int(a): b for a, b in (v or {}).items()}
            elif isinstance(v, list):
                setattr(out, k, tuple(v))
        return out


# Dažniausias Xiaomi (mijia) siurblių išdėstymas, jei specifikacijos gauti nepavyko
DEFAULT_SPEC = Spec(start=(2, 1), stop=(2, 2), dock=(3, 1), battery=(3, 1), status=(2, 1))


def _kind(urn: str) -> str:
    """„urn:miot-spec-v2:action:start-sweep:00002804:...“ -> „start-sweep“."""
    parts = urn.split(":")
    return parts[3] if len(parts) > 3 else ""


def parse_spec(instance: dict) -> Spec:
    spec = Spec()
    for service in instance.get("services", []):
        skind = _kind(service.get("type", ""))
        siid = service.get("iid")
        for action in service.get("actions", []):
            akind = _kind(action.get("type", ""))
            aiid = action.get("iid")
            if akind in ("start-sweep", "start-clean", "start-sweep-mop", "start-mop") and spec.start is None:
                spec.start = (siid, aiid)
            elif akind in ("stop-sweeping", "stop-clean", "stop-sweep", "stop-cleaning") and spec.stop is None:
                spec.stop = (siid, aiid)
            elif akind in ("pause-sweeping", "pause", "pause-clean") and spec.pause is None:
                spec.pause = (siid, aiid)
            elif akind in ("start-charge", "go-charging", "start-charging", "back-charge") and spec.dock is None:
                spec.dock = (siid, aiid)
        for prop in service.get("properties", []):
            pkind = _kind(prop.get("type", ""))
            piid = prop.get("iid")
            if pkind == "battery-level" and spec.battery is None:
                spec.battery = (siid, piid)
            elif pkind == "status" and skind in ("vacuum", "robot-cleaner", "sweep") and spec.status is None:
                spec.status = (siid, piid)
                spec.status_names = {int(v["value"]): v.get("description", "") for v in prop.get("value-list", [])}
    return spec


def fetch_spec(model: str, get: Callable[[str, dict | None], Any] | None = None) -> Spec:
    get = get or _http_json
    instances = get(SPEC_INSTANCES, None).get("instances", [])
    matching = [i for i in instances if i.get("model") == model]
    if not matching:
        raise ToolError(f"Neradau modelio {model} specifikacijos.")
    latest = max(matching, key=lambda i: (i.get("status") == "released", i.get("version", 0)))
    return parse_spec(get(SPEC_INSTANCE, {"type": latest["type"]}))


def _http_json(url: str, params: dict | None) -> Any:
    r = httpx.get(url, params=params, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return r.json()


STATUS_LT = [
    ("go charging", "grįžta į bazę"), ("go-charging", "grįžta į bazę"), ("returning", "grįžta į bazę"),
    ("charging completed", "stovi bazėje, pilnai įkrautas"), ("fully charged", "stovi bazėje, pilnai įkrautas"),
    ("charge done", "stovi bazėje, pilnai įkrautas"),  # xiaomi.vacuum.c108
    ("charging", "kraunasi bazėje"), ("sweeping and mopping", "valo ir plauna"), ("mopping", "plauna grindis"),
    ("sweep", "valo"), ("clean", "valo"), ("paused", "sustabdytas"), ("pause", "sustabdytas"),
    ("idle", "stovi ir laukia"), ("sleep", "miega"), ("error", "turi klaidą"), ("fault", "turi klaidą"),
    ("upgrad", "atnaujinamas"), ("remote", "valdomas nuotoliniu būdu"),
]
ROBOROCK_STATES = {
    2: "miega", 3: "stovi ir laukia", 5: "valo", 6: "grįžta į bazę", 8: "kraunasi bazėje", 10: "sustabdytas",
    11: "valo vietą", 12: "turi klaidą", 15: "jungiasi prie bazės", 16: "važiuoja į tašką", 17: "valo zoną",
    18: "valo kambarį", 100: "stovi bazėje, pilnai įkrautas",
}


def status_lt(description: str) -> str:
    d = description.lower()
    for key, lt in STATUS_LT:
        if key in d:
            return lt
    return description or "nežinomos būsenos"


# ---------------- Siurblys ----------------

class Vacuum:
    def __init__(self, ip: str = "", token: str = "", name: str = "Siurbikas", data_dir: Path | None = None,
                 model: str = "", client: Miio | None = None, spec_fetch: Callable[[str], Spec] | None = None):
        self.ip = ip.strip()
        self.token = token.strip()
        self.name = name.strip() or "Siurblys"
        self.cache = Path(data_dir) / "vacuum_spec.json" if data_dir else None
        # Maršrutizatorius gali duoti siurbliui kitą IP: tada Jarvis jį suranda pats ir įsimena čia
        self.found_file = Path(data_dir) / FOUND_FILE if data_dir else None
        self.scan = scan_hello
        self.make_client = lambda ip: Miio(ip, self.token)
        if self.ip and self.found_file is not None:
            try:
                saved = json.loads(self.found_file.read_text(encoding="utf-8"))
                if saved.get("configured") == self.ip and saved.get("ip"):
                    self.ip = str(saved["ip"])  # .env vis dar senas IP – naudojame vėliau rastą
            except (OSError, ValueError, AttributeError):
                pass
        self._configured_ip = ip.strip()
        self.clock = time.monotonic
        self._searched_at = -1e9  # fono tikrinimas neturi kas kartą skenuoti viso tinklo
        self._missing_since: float | None = None  # nuo kada siurblys neatsako
        self._search_lock = threading.Lock()
        self._user = threading.local()  # .search – ši gija vykdo vartotojo komandą, todėl ieškoti galima iškart
        self.on_command: Callable[[], None] | None = None  # stebėtojas tada patikrina siurblį greičiau
        self._waiting_until = -1e9  # iki kada laukiame siurblio po nepavykusios vartotojo komandos
        self.model = model.strip()
        self._client = client
        self.spec_fetch = spec_fetch or fetch_spec
        self._spec: Spec | None = None
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.ip and self.token) or self._client is not None

    @property
    def client(self) -> Miio:
        if not self.configured:
            raise ToolError(SETUP)
        if self._client is None:
            self._client = self.make_client(self.ip)
        return self._client

    def send(self, method: str, params: Any = None) -> Any:
        """Kaip Miio.send, bet jei siurblys neatsako – suranda jį tinkle (naujas IP) ir bando dar kartą."""
        ip = self.ip
        try:
            result = self.client.send(method, params)
            self._missing_since = None
            return result
        except Unreachable:
            if self._missing_since is None:  # ką tik dingo – ieškome iškart, nelaukdami komandos
                self._missing_since, self._searched_at = self.clock(), -1e9
            force = getattr(self._user, "search", False)
            self._user.search = False  # viena komanda – viena paieška
            if not self.token or not self.rediscover(force=force, tried=ip):
                raise
        result = self.client.send(method, params)
        self._missing_since = None
        return result

    @property
    def waiting(self) -> bool:
        """Vartotojo komanda neseniai nepavyko, nes siurblio nebuvo tinkle."""
        return self.clock() < self._waiting_until

    @property
    def searching(self) -> bool:
        """Ar siurblio dabar ieškome dažnai (ką tik dingo arba jo laukia vartotojas)."""
        since = self._missing_since
        return self.waiting or (since is not None and self.clock() - since < WAITING_FOR_S)

    def rediscover(self, force: bool = False, tried: str | None = None) -> bool:
        """Ieško siurblio tinkle: kuris Xiaomi įrenginys atsako mūsų tokenu. Rastą IP įsimena.

        force – vartotojo komanda: ieškoma iškart. Kitaip HUD (klausia kas 40 s) išnaudodavo vienintelę paiešką
        per 10 min. ir į „surask siurblį“ Jarvis atsakydavo, kad ieškoti negali (logai, gruodžio 23 d.)."""
        with self._search_lock:
            if tried is not None and tried != self.ip:
                return True  # kol laukėme, kita gija jau rado naują adresą
            every = MISSING_EVERY_S if self.searching else REDISCOVER_EVERY_S
            if not force and self.clock() - self._searched_at < every:
                return False
            return self._search()

    def _search(self) -> bool:
        self._searched_at = self.clock()
        log.info("Siurblys neatsako adresu %s – ieškau jo tinkle…", self.ip)
        try:
            candidates = self.scan(hello_targets(self.ip or self._configured_ip))
        except OSError as exc:
            log.warning("Nepavyko ieškoti siurblio tinkle: %s", exc)
            return False
        for ip in candidates:
            client = self.make_client(ip)
            try:
                info = client.send("miIO.info") or {}
            except ToolError:
                continue  # kitas Xiaomi įrenginys (kitas tokenas) arba neatsako
            if ip == self.ip:
                log.info("Siurblys vėl atsako adresu %s.", ip)
            else:
                log.info("Siurblys rastas nauju adresu %s (buvo %s).", ip, self.ip)
            self.ip, self._client = ip, client
            self.model = self.model or str(info.get("model", ""))
            self._remember()
            return True
        log.info("Siurblio tinkle nerasta (atsakė %d Xiaomi įrenginiai).", len(candidates))
        return False

    def found_again(self) -> bool:
        """Ar laukto siurblio atsiradimą dar reikia pranešti (True – tik vieną kartą)."""
        waiting, self._waiting_until = self.waiting, -1e9
        return waiting

    def _remember(self) -> None:
        if self.found_file is None:
            return
        try:
            self.found_file.parent.mkdir(parents=True, exist_ok=True)
            self.found_file.write_text(json.dumps({"configured": self._configured_ip, "ip": self.ip}),
                                       encoding="utf-8")
        except OSError as exc:
            log.warning("Nepavyko išsaugoti siurblio IP: %s", exc)

    @property
    def roborock(self) -> bool:
        return self._model().startswith(("roborock.", "rockrobo."))

    def _model(self) -> str:
        if not self.model:
            info = self.send("miIO.info") or {}
            self.model = str(info.get("model", ""))
        return self.model

    def spec(self) -> Spec:
        with self._lock:
            if self._spec is not None:
                return self._spec
            model = self._model()
            if self.cache and self.cache.exists():
                try:
                    data = json.loads(self.cache.read_text(encoding="utf-8"))
                    if data.get("model") == model:
                        self._spec = Spec.from_json(data["spec"])
                        return self._spec
                except (OSError, ValueError, KeyError):
                    pass
            try:
                spec = self.spec_fetch(model)
            except Exception as exc:  # be interneto ar nežinomas modelis: dažniausias išdėstymas
                log.warning("Siurblio specifikacija (%s): %s", model, exc)
                self._spec = DEFAULT_SPEC
                return self._spec
            if spec.start is None:
                spec.start = DEFAULT_SPEC.start
            if spec.dock is None:
                spec.dock = DEFAULT_SPEC.dock
            self._spec = spec
            if self.cache:
                try:
                    self.cache.parent.mkdir(parents=True, exist_ok=True)
                    self.cache.write_text(json.dumps({"model": model, "spec": spec.to_json()}), encoding="utf-8")
                except OSError:
                    pass
            return spec

    def _action(self, ids: tuple[int, int]) -> None:
        siid, aiid = ids
        result = self.send("action", {"did": "jarvis", "siid": siid, "aiid": aiid, "in": []})
        code = result.get("code", 0) if isinstance(result, dict) else 0
        if code != 0:
            raise ToolError(f"Siurblys šios komandos nepriėmė (kodas {code}).")

    def _props(self, *ids: tuple[int, int]) -> list[Any]:
        params = [{"did": str(i), "siid": s, "piid": p} for i, (s, p) in enumerate(ids)]
        result = self.send("get_properties", params) or []
        values: list[Any] = [None] * len(ids)
        for item in result:
            if item.get("code", 0) == 0 and str(item.get("did", "")).isdigit():
                values[int(item["did"])] = item.get("value")
        return values

    # ---- komandos ----
    def run(self, action: str) -> str:
        """Vartotojo komanda (balsu, HUD mygtuku ar telefonu)."""
        self._user.search = True
        try:
            text = self._run(action)
        except Unreachable as exc:
            self._waiting_until = self.clock() + WAITING_FOR_S
            raise Unreachable(NOT_FOUND) from exc
        finally:
            self._user.search = False
            if self.on_command is not None:
                self.on_command()
        self._waiting_until = -1e9
        return text

    def _run(self, action: str) -> str:
        if action == "find":
            before = self.ip
            state = self.status()  # neatsako – send() pats ieško visame tinkle
            return ("Radau siurblį nauju adresu. " if self.ip != before else "Siurblys pasiekiamas. ") + state
        if action == "status":
            return self.status()
        if self.roborock:
            method = {"start": "app_start", "stop": "app_stop", "pause": "app_pause", "dock": "app_charge"}[action]
            if action == "dock":
                self.send("app_stop")
            self.send(method)
        else:
            spec = self.spec()
            ids = {"start": spec.start, "stop": spec.stop or spec.pause, "pause": spec.pause or spec.stop,
                   "dock": spec.dock}[action]
            if ids is None:
                raise ToolError("Šis siurblys tokios komandos nepalaiko.")
            self._action(ids)
        return {
            "start": f"{self.name} pradeda valyti.",
            "stop": f"{self.name} sustabdytas.",
            "pause": f"{self.name} sustabdytas.",
            "dock": f"{self.name} grįžta į bazę.",
        }[action]

    def status(self) -> str:
        state, battery = self.state()
        parts = [f"{self.name} {state}" if state else self.name]
        if battery is not None:
            b = int(battery)
            parts.append(f"baterija {b} {plural(b, 'procentas', 'procentai', 'procentų')}")
        return ", ".join(parts) + "."

    def state(self) -> tuple[str, Any]:
        """(būsena lietuviškai, baterija procentais arba None)."""
        if self.roborock:
            st = (self.send("get_status") or [{}])[0]
            state = ROBOROCK_STATES.get(int(st.get("state", -1)), "nežinomos būsenos")
            battery = st.get("battery")
        else:
            spec = self.spec()
            ids = [i for i in (spec.status, spec.battery) if i]
            values = dict(zip(ids, self._props(*ids))) if ids else {}
            raw = values.get(spec.status) if spec.status else None
            state = status_lt((spec.status_names or {}).get(raw, "")) if raw is not None else ""
            battery = values.get(spec.battery) if spec.battery else None
        return state, battery

    def export(self) -> dict | None:
        """Nustatymai telefonui (be kompiuterio jis siurblį valdo pats). Modelis ir specifikacija – jei žinomi."""
        if not (self.ip and self.token):
            return None
        out: dict[str, Any] = {"ip": self.ip, "token": self.token, "name": self.name, "model": self.model, "spec": None}
        try:
            if not self.roborock:
                out["spec"] = self.spec().to_json()
            out["model"] = self.model
        except ToolError as exc:  # siurblys dabar nepasiekiamas – telefonas naudos tai, ką žino
            log.info("Siurblio modelis nežinomas: %s", exc)
        return out

    def tool(self) -> Tool:
        return tool(
            "vacuum",
            f"Xiaomi siurblys robotas „{self.name}“: start (pradėti valyti visus namus), stop (sustabdyti), "
            "pause, dock (grįžti į bazę krautis), status (ką veikia ir baterija), find (surasti siurblį tinkle). "
            "Jei siurblys neatsako, KIEKVIENAS veiksmas pats paieško jo visame namų tinkle ir įsimena naują adresą, "
            "todėl niekada nesakyk, kad ieškoti negali, ir neprašyk vartotojo surasti ar pasakyti adreso.",
            {"action": {"type": "string", "enum": ["start", "stop", "pause", "dock", "status", "find"]}},
            lambda a: self.run(str(a.get("action", "status"))),
        )

    # ---- greitos komandos ----
    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        words = [plain(w) for w in text.split()]
        words = [w for w in words if w and w not in FILLER]
        name = plain(self.name)
        if not words or len(words) > 7:
            return None
        if not any("siurb" in w or w.startswith(VACUUM_WORDS) or (name and w.startswith(name[:6])) for w in words):
            return None
        if any(w.startswith(OTHER_THINGS) for w in words):
            return None  # „paleisk muziką, paleisk siurblį“ – dvi komandos: abi įvykdo Claude, čia dingtų viena
        if any(w.startswith(("surask", "susirask", "surasti", "ieskok", "paieskok")) for w in words):
            return "vacuum", {"action": "find"}
        if any(w.startswith(("baz", "krov", "namo", "kraut", "grizk", "grizti", "grazink", "parvaziuok")) for w in words):
            return "vacuum", {"action": "dock"}
        if any(w.startswith(("baterij", "busen", "veikia", "daro", "kur")) for w in words) or words[0] in ("kiek", "ka", "ar"):
            return "vacuum", {"action": "status"}
        if any(w in STOP_VERBS for w in words):
            return "vacuum", {"action": "stop"}
        if any(w in PAUSE_VERBS for w in words):
            return "vacuum", {"action": "pause"}
        if any(w in START_VERBS or w.startswith(("issiurb", "pasiurb", "valyk", "isvalyk")) for w in words):
            return "vacuum", {"action": "start"}
        return None


CLEANING = {"valo", "valo ir plauna", "plauna grindis", "valo vietą", "valo zoną", "valo kambarį", "grįžta į bazę",
            "važiuoja į tašką", "jungiasi prie bazės"}
DOCKED = {"kraunasi bazėje", "stovi bazėje, pilnai įkrautas"}


class VacuumWatcher:
    """Fone stebi siurblį ir praneša (balsu ir į telefoną), kai jis baigia valyti arba įstringa.
    Tikrinama kas minutę, todėl pastebima ir tai, kad jis dingo iš tinklo ar gavo kitą adresą."""

    def __init__(self, vacuum: Vacuum, announcer, clock=time.monotonic, busy_s: float = 60, idle_s: float = 60):
        self.vacuum = vacuum
        self.announcer = announcer
        self.clock = clock
        self.busy_s, self.idle_s = busy_s, idle_s
        self.last: str | None = None
        self._next = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def poke(self) -> None:
        """Ką tik duota komanda siurbliui: patikrinti greitai."""
        self._next = min(self._next, self.clock() + 20)

    def tick(self) -> None:
        if not self.vacuum.configured or self.clock() < self._next:
            return
        waited = self.vacuum.waiting
        try:
            state, battery = self.vacuum.state()
        except (ToolError, MiioError, OSError) as exc:
            log.debug("Siurblys nepasiekiamas: %s", exc)
            self._next = self.clock() + (self.busy_s if self.vacuum.searching else self.idle_s)
            return
        if waited and self.vacuum.found_again():
            self.announcer.add(f"{self.vacuum.name} vėl prisijungė. Pasakyk, jei jį paleisti.", kind="vacuum")
        prev, self.last = self.last, state
        self._next = self.clock() + (self.busy_s if state in CLEANING else self.idle_s)
        if prev not in CLEANING or state == prev:
            return
        name = self.vacuum.name
        if state in DOCKED:
            extra = f" Baterija {int(battery)} %." if battery is not None else ""
            self.announcer.add(f"{name} baigė valyti ir grįžo į bazę.{extra}", kind="vacuum")
        elif state == "turi klaidą":
            self.announcer.add(f"{name} sustojo su klaida. Gal įstrigo?", kind="vacuum")
        elif state in ("stovi ir laukia", "sustabdytas", "miega") and prev != "grįžta į bazę":
            self.announcer.add(f"{name} sustojo ir negrįžo į bazę.", kind="vacuum")

    def start(self, interval: float = 15.0) -> None:
        if self._thread is not None or not self.vacuum.configured:
            return

        def run() -> None:
            while not self._stop.wait(interval):
                try:
                    self.tick()
                except Exception:
                    log.exception("Siurblio stebėjimo klaida")

        self._thread = threading.Thread(target=run, name="jarvis-vacuum", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


VACUUM_WORDS = ("siurb", "dulkiu", "robota", "robotas", "robotuk", "roboto")
FILLER = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a", "tai", "man", "mano"}
# Kiti dalykai toje pačioje frazėje: tada tai ne viena siurblio komanda
OTHER_THINGS = ("muzik", "dain", "youtub", "televiz", "telik", "spotif", "svies", "kompiuter")
START_VERBS = {"ijunk", "paleisk", "pradek", "startuok", "siurbk", "pasiurbk", "issiurbk", "isvalyk", "valyk",
               "uzleisk", "start", "pradeti"}
STOP_VERBS = {"isjunk", "sustabdyk", "stabdyk", "sustok", "stok", "stop", "baik", "nutrauk"}
PAUSE_VERBS = {"pristabdyk", "pauze", "palauk"}
