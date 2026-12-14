"""Kompiuterio būklė: temperatūros, vieta diskuose, atmintis, baterija, Windows atnaujinimai ir apsauga.

- „Kaip kompiuteris?“, „kiek vietos diske?“, „kokia procesoriaus temperatūra?“, „ar yra atnaujinimų?“ –
  atsakoma iškart, be AI (įrankis `pc_health`, kurį turi ir Claude).
- Fono gija kas JARVIS_HEALTH_CHECK minučių patikrina kompiuterį ir, jei kas negerai (baigiasi vieta diske,
  perkaito procesorius, išsikrauna baterija, išjungtas Defender, genda diskas), praneša balsu ir į telefoną
  (Announcer, kind="pc_health"). Ta pati bėda kartojama ne dažniau nei nurodyta `Problem.repeat_s`.

Viskas nemokama ir be papildomų programų. Tikslesnėms temperatūroms galima paleisti nemokamą
LibreHardwareMonitor su įjungtu „Remote Web Server“ (žr. README): tada Jarvis skaito jo duomenis.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from .lt import degrees, plain, plural
from .tools.base import Tool, ToolError, tool

GB = 1024**3

# Ribos (keičiamos .env)
DISK_MIN_FREE_GB = 10
DISK_MIN_FREE_PCT = 8
CPU_MAX_C = 90
GPU_MAX_C = 85
RAM_MAX_PCT = 92
BATTERY_MIN_PCT = 15

# Neskubios žinutės (atnaujinimai, perkrovimas) sakomos tik dieną
DAY_HOURS = range(9, 22)
# Kas kiek laiko iš naujo ieškoti Windows atnaujinimų (paieška lėta: iki minutės)
UPDATES_EVERY_S = 6 * 3600

LHM_URL = "http://127.0.0.1:8085/data.json"


@dataclass
class Snapshot:
    disks: list[dict] = field(default_factory=list)  # {"mount": "C:\\", "free": baitai, "total": baitai}
    cpu_temp: float | None = None
    gpu_temp: float | None = None
    cpu_percent: float | None = None
    ram_percent: float | None = None
    battery: dict | None = None  # {"percent": 80, "plugged": True}
    # {"realtime": True, "signature_age": 1, "other": "AVG Antivirus", "other_uptodate": True}
    # other – kita veikianti antivirusinė (tada Defender būna išjungtas, ir tai normalu)
    defender: dict | None = None
    disk_health: list[dict] = field(default_factory=list)  # {"name": "Samsung SSD", "status": "Healthy"}
    reboot_pending: bool = False


@dataclass(frozen=True)
class Problem:
    key: str
    text: str
    repeat_s: int
    urgent: bool = True


def _drive(mount: str) -> str:
    """„C:\\“ -> „C“, „/“ -> „/“."""
    return mount.rstrip(":\\/") or mount


def _pct(v: float) -> str:
    n = int(round(v))
    return f"{n} {plural(n, 'procentas', 'procentai', 'procentų')}"


def _gb(n: float) -> str:
    v = int(round(n / GB))
    return f"{v} GB"


# ---------- tikri matavimai (Windows; kitur – kiek leidžia psutil) ----------

def _run(argv: list[str], timeout: float) -> str:
    kwargs: dict = {"capture_output": True, "timeout": timeout, "text": True}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        out = subprocess.run(argv, shell=False, check=False, **kwargs)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout or ""


def _as_list(value: Any) -> list:
    """PowerShell vieną elementą kartais grąžina ne masyvu."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _powershell(script: str, timeout: float = 30) -> Any:
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout)
    try:
        return json.loads(out) if out.strip() else None
    except ValueError:
        return None


# Greiti Windows duomenys vienu PowerShell kvietimu (be administratoriaus teisių)
_PS_FAST = r"""
$r = @{}
try { $z = Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop |
      ForEach-Object { [math]::Round($_.HighPrecisionTemperature / 10 - 273.15, 1) }; $r.zones = @($z) } catch {}
try { $m = Get-MpComputerStatus -ErrorAction Stop
      $r.defender = @{ realtime = [bool]$m.RealTimeProtectionEnabled; signature_age = [int]$m.AntivirusSignatureAge } } catch {}
try { $r.av = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction Stop |
      ForEach-Object { $st = [int]$_.productState
        @{ name = [string]$_.displayName; on = ((($st -shr 12) -band 0xF) -eq 1); uptodate = ((($st -shr 4) -band 0xF) -eq 0) } }) } catch {}
try { $r.disks = @(Get-PhysicalDisk -ErrorAction Stop | ForEach-Object { @{ name = [string]$_.FriendlyName; status = [string]$_.HealthStatus } }) } catch {}
$r.reboot = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or
            (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending')
$r | ConvertTo-Json -Depth 4 -Compress
"""

_PS_UPDATES = r"""
try { $s = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
      $u = $s.Search("IsInstalled=0 and IsHidden=0 and Type='Software'").Updates
      @{ count = [int]$u.Count; titles = @($u | Select-Object -First 5 | ForEach-Object { [string]$_.Title }) } |
        ConvertTo-Json -Compress } catch { '{"error": 1}' }
"""


def _lhm_temps(url: str, fetch: Callable[[str], Any] | None = None) -> tuple[float | None, float | None]:
    """(CPU, GPU) iš LibreHardwareMonitor tinklo serverio; (None, None), jei jis nepaleistas."""
    if fetch is None:
        def fetch(u):
            import httpx

            return httpx.get(u, timeout=2).json()
    try:
        root = fetch(url)
    except Exception:
        return None, None
    cpu: list[float] = []
    gpu: list[float] = []

    def walk(node: dict, kind: str) -> None:
        image = str(node.get("ImageURL", "")).lower()
        if "cpu" in image:
            kind = "cpu"
        elif any(k in image for k in ("nvidia", "ati", "gpu", "intel")) and kind != "cpu":
            kind = "gpu"
        value = str(node.get("Value", ""))
        if value.endswith("°C") and kind in ("cpu", "gpu"):
            try:
                t = float(value.replace("°C", "").replace(",", ".").strip())
            except ValueError:
                t = None
            if t is not None and 0 < t < 130:
                (cpu if kind == "cpu" else gpu).append(t)
        for child in node.get("Children", []) or []:
            if isinstance(child, dict):
                walk(child, kind)

    if isinstance(root, dict):
        walk(root, "")
    return (max(cpu) if cpu else None), (max(gpu) if gpu else None)


def _nvidia_temp() -> float | None:
    out = _run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"], 5)
    try:
        return max(float(x) for x in out.split() if x.strip())
    except ValueError:
        return None


class SystemProbe:
    """Tikri matavimai. Testuose pakeičiamas netikru objektu su tais pačiais metodais."""

    def __init__(self, lhm_url: str = LHM_URL):
        self.lhm_url = lhm_url

    def snapshot(self) -> Snapshot:
        import psutil

        snap = Snapshot()
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in part.opts or "removable" in part.opts or not part.fstype:
                continue
            try:
                u = psutil.disk_usage(part.mountpoint)
            except OSError:
                continue
            if u.total >= GB:  # be mažyčių sistemos skaidinių
                snap.disks.append({"mount": part.mountpoint, "free": u.free, "total": u.total})
        snap.cpu_percent = psutil.cpu_percent(interval=0.5)
        snap.ram_percent = psutil.virtual_memory().percent
        bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        if bat is not None:
            snap.battery = {"percent": round(bat.percent), "plugged": bool(bat.power_plugged)}
        snap.cpu_temp, snap.gpu_temp = _lhm_temps(self.lhm_url)
        if sys.platform == "win32":
            fast = _powershell(_PS_FAST) or {}
            zones = [z for z in _as_list(fast.get("zones")) if isinstance(z, (int, float)) and 0 < z < 130]
            if snap.cpu_temp is None and zones:
                snap.cpu_temp = max(zones)
            if isinstance(fast.get("defender"), dict):
                snap.defender = fast["defender"]
            other = next((a for a in _as_list(fast.get("av")) if isinstance(a, dict) and a.get("on")
                          and "defender" not in str(a.get("name", "")).lower()), None)
            if other is not None:
                snap.defender = dict(snap.defender or {"realtime": False})
                snap.defender.update(other=str(other.get("name") or "Antivirusinė"),
                                     other_uptodate=bool(other.get("uptodate", True)))
            snap.disk_health = [d for d in _as_list(fast.get("disks")) if isinstance(d, dict)]
            snap.reboot_pending = bool(fast.get("reboot"))
        elif snap.cpu_temp is None and hasattr(psutil, "sensors_temperatures"):
            temps = [t.current for ts in psutil.sensors_temperatures().values() for t in ts if t.current]
            snap.cpu_temp = max(temps) if temps else None
        if snap.gpu_temp is None:
            snap.gpu_temp = _nvidia_temp()
        return snap

    def updates(self) -> dict | None:
        """{"count": 3, "titles": [...]}; None – nepavyko (ne Windows ar paslauga išjungta)."""
        if sys.platform != "win32":
            return None
        data = _powershell(_PS_UPDATES, timeout=180)
        if not isinstance(data, dict) or data.get("error"):
            return None
        return data


# ---------- būklė, įspėjimai ir balso komandos ----------

class PcHealth:
    def __init__(
        self,
        probe=None,
        announcer=None,
        log=None,
        check_minutes: int = 10,
        cpu_max: int = CPU_MAX_C,
        gpu_max: int = GPU_MAX_C,
        disk_min_gb: int = DISK_MIN_FREE_GB,
        clock: Callable[[], float] = time.time,
        now: Callable[[], datetime] | None = None,
    ):
        self.probe = probe or SystemProbe()
        self.announcer = announcer
        self.log = log
        self.check_minutes = check_minutes
        self.cpu_max = cpu_max
        self.gpu_max = gpu_max
        self.disk_min_gb = disk_min_gb
        self.clock = clock
        self.now = now or datetime.now
        self._sent: dict[str, float] = {}  # bėdos raktas -> kada paskutinį kartą pranešta
        self._updates: dict | None = None
        self._updates_at = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- bėdos ----
    def problems(self, s: Snapshot) -> list[Problem]:
        out: list[Problem] = []
        for d in s.disks:
            free_gb = d["free"] / GB
            pct = 100 * d["free"] / d["total"] if d["total"] else 100
            if free_gb < self.disk_min_gb or pct < DISK_MIN_FREE_PCT:
                out.append(Problem(f"disk:{_drive(d['mount'])}",
                                   f"Diske {_drive(d['mount'])} liko tik {_gb(d['free'])} vietos.", 12 * 3600))
        if s.cpu_temp is not None and s.cpu_temp >= self.cpu_max:
            out.append(Problem("cpu_hot", f"Procesorius labai įkaitęs: {degrees(s.cpu_temp)}.", 30 * 60))
        if s.gpu_temp is not None and s.gpu_temp >= self.gpu_max:
            out.append(Problem("gpu_hot", f"Vaizdo plokštė labai įkaitusi: {degrees(s.gpu_temp)}.", 30 * 60))
        if s.ram_percent is not None and s.ram_percent >= RAM_MAX_PCT:
            out.append(Problem("ram", f"Beveik baigėsi operatyvioji atmintis: užimta {_pct(s.ram_percent)}.",
                               3600))
        if s.battery and not s.battery.get("plugged") and s.battery.get("percent", 100) <= BATTERY_MIN_PCT:
            p = int(s.battery["percent"])
            out.append(Problem("battery", f"Baterija beveik išsikrovė: {_pct(p)}. "
                                          "Prijunkite kroviklį.", 30 * 60))
        other = (s.defender or {}).get("other")
        if s.defender is not None and not s.defender.get("realtime", True) and other:
            if not s.defender.get("other_uptodate", True):  # Defender išjungtas, nes veikia kita (pvz. AVG)
                out.append(Problem("defender_old", f"{other} duomenys pasenę. Atnaujinkite antivirusinę.",
                                   24 * 3600, urgent=False))
        elif s.defender is not None and not s.defender.get("realtime", True):
            out.append(Problem("defender", "Windows Defender apsauga išjungta.", 12 * 3600))
        elif s.defender is not None and int(s.defender.get("signature_age") or 0) >= 7:
            out.append(Problem("defender_old", "Antivirusinės programos duomenys pasenę daugiau nei savaitę.",
                               24 * 3600, urgent=False))
        for d in s.disk_health:
            status = str(d.get("status", ""))
            if status and status.lower() not in ("healthy", "0"):
                out.append(Problem(f"disk_health:{d.get('name')}",
                                   f"Diskas {d.get('name')} praneša apie gedimą. Pasidarykite atsarginę kopiją.", 24 * 3600))
        if s.reboot_pending:
            out.append(Problem("reboot", "Atnaujinimams baigti reikia perkrauti kompiuterį.", 24 * 3600, urgent=False))
        n = int((self._updates or {}).get("count") or 0)
        if n > 0:
            out.append(Problem("updates", f"Yra {n} {plural(n, 'naujas Windows atnaujinimas', 'nauji Windows atnaujinimai', 'naujų Windows atnaujinimų')}.",
                               24 * 3600, urgent=False))
        return out

    def check(self) -> list[Problem]:
        """Vienas patikrinimas: praneša naujas (ar vėl pasikartojusias) bėdas. Grąžina tai, kas pranešta."""
        self.refresh_updates(force=False)
        snap = self.probe.snapshot()
        found = self.problems(snap)
        now = self.clock()
        day = self.now().hour in DAY_HOURS
        with self._lock:
            fresh = [p for p in found if (p.urgent or day) and now - self._sent.get(p.key, -1e12) >= p.repeat_s]
            for p in fresh:
                self._sent[p.key] = now
        if fresh:
            text = " ".join(p.text for p in fresh)
            if self.announcer is not None:
                self.announcer.add(text, kind="pc_health")
            if self.log is not None:
                self.log.write("pc_health_alert", problems=[p.key for p in fresh], text=text)
        return fresh

    def refresh_updates(self, force: bool) -> dict | None:
        if force or self.clock() - self._updates_at >= UPDATES_EVERY_S:
            self._updates_at = self.clock()
            result = self.probe.updates()
            if result is not None:
                self._updates = result
        return self._updates

    def cached_updates(self) -> dict | None:
        """Paskutinis žinomas atnaujinimų sąrašas (be naujos lėtos paieškos)."""
        return self._updates

    # ---- atsakymai balsu ----
    def report(self, what: str = "all") -> str:
        if what == "updates":
            return self.updates_text()
        s = self.probe.snapshot()
        if what == "disk":
            return self.disk_text(s)
        if what == "temperature":
            return self.temp_text(s)
        if what == "battery":
            return self.battery_text(s)
        problems = self.problems(s)
        parts = [("Yra bėdų. " + " ".join(p.text for p in problems)) if problems else "Kompiuteris tvarkingas."]
        load = []
        if s.cpu_percent is not None:
            load.append(f"procesoriaus apkrova {_pct(s.cpu_percent)}")
        if s.ram_percent is not None:
            load.append(f"atmintis užimta {_pct(s.ram_percent)}")
        if load:
            parts.append(", ".join(load).capitalize() + ".")
        if not any(p.key in ("cpu_hot", "gpu_hot") for p in problems):
            t = self.temp_text(s, short=True)
            if t:
                parts.append(t)
        if not any(p.key.startswith("disk:") for p in problems):
            parts.append(self.disk_text(s))
        if s.battery and not any(p.key == "battery" for p in problems):
            parts.append(self.battery_text(s))
        return " ".join(parts)

    def disk_text(self, s: Snapshot) -> str:
        if not s.disks:
            return "Diskų informacijos gauti nepavyko."
        items = [f"{_drive(d['mount'])} laisva {_gb(d['free'])} iš {_gb(d['total'])}" for d in s.disks]
        return "Diske " + "; ".join(items) + "."

    def temp_text(self, s: Snapshot, short: bool = False) -> str:
        parts = []
        if s.cpu_temp is not None:
            parts.append(f"procesorius {degrees(s.cpu_temp)}")
        if s.gpu_temp is not None:
            parts.append(f"vaizdo plokštė {degrees(s.gpu_temp)}")
        if parts:
            return ("Temperatūra: " + ", ".join(parts) + ".")
        if short:
            return ""
        return ("Temperatūros Windows be papildomos programos neparodo. Paleiskite nemokamą LibreHardwareMonitor "
                "su įjungtu tinklo serveriu, ir aš ją matysiu.")

    def battery_text(self, s: Snapshot) -> str:
        if not s.battery:
            return "Baterijos neradau."
        p = int(s.battery["percent"])
        state = "kraunasi" if s.battery.get("plugged") else "nesikrauna"
        return f"Baterija {_pct(p)}, {state}."

    def updates_text(self) -> str:
        data = self.refresh_updates(force=True)
        reboot = False
        try:
            reboot = self.probe.snapshot().reboot_pending
        except Exception:
            pass
        tail = " Atnaujinimams baigti reikia perkrauti kompiuterį." if reboot else ""
        if data is None:
            return "Atnaujinimų patikrinti nepavyko." + tail
        n = int(data.get("count") or 0)
        if n == 0:
            return "Naujų Windows atnaujinimų nėra." + tail
        titles = [str(t) for t in _as_list(data.get("titles"))][:3]
        names = (" Pavyzdžiui: " + "; ".join(titles) + ".") if titles else ""
        word = plural(n, "naujas atnaujinimas", "nauji atnaujinimai", "naujų atnaujinimų")
        return f"Yra {n} {word}.{names} Įdiegti galite Windows Update nustatymuose.{tail}"

    # ---- fono tikrinimas ----
    def start(self) -> None:
        if self.check_minutes <= 0 or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="jarvis-pc-health", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        # Pirmas patikrinimas po minutės, kad nestabdytų serverio paleidimo
        delay = 60.0
        while not self._stop.wait(delay):
            delay = self.check_minutes * 60.0
            try:
                self.check()
            except Exception:
                logging.getLogger("jarvis").exception("Kompiuterio būklės klaida")

    # ---- įrankis ir greitos komandos ----
    def tool(self) -> Tool:
        def run(args: dict) -> str:
            what = args.get("what", "all")
            if what not in ("all", "disk", "temperature", "battery", "updates"):
                raise ToolError("Nežinoma būklės dalis")
            return self.report(what)

        return tool(
            "pc_health",
            "Vartotojo kompiuterio būklė: what=all (bendra: apkrova, atmintis, temperatūra, diskai, baterija ir bėdos), "
            "disk (vieta diskuose), temperature (procesoriaus ir vaizdo plokštės), battery, updates (Windows "
            "atnaujinimai, tikrina iki minutės).",
            {"what": {"type": "string", "enum": ["all", "disk", "temperature", "battery", "updates"]}},
            run,
        )

    def match(self, text: str) -> tuple[str, dict] | None:
        words = [plain(w) for w in text.split()]
        words = [w for w in words if w and w not in FILLER]
        if not words or len(words) > 8 or words[0] in REMINDER_VERBS:
            return None
        pc = any(w.startswith(PC_WORDS) for w in words)
        if any(w.startswith(("atnaujinim", "naujinim", "update")) for w in words):
            return "pc_health", {"what": "updates"}
        if any(w.startswith("disk") for w in words) or (pc and any(w.startswith("viet") for w in words)):
            return "pc_health", {"what": "disk"}
        if any(w.startswith(("temperatur", "ikait", "kaist", "karst")) for w in words) and (
                pc or any(w.startswith(("procesori", "plokst", "cpu", "gpu")) for w in words)):
            return "pc_health", {"what": "temperature"}
        if any(w.startswith("bateri") for w in words) and not any("siurb" in w for w in words) and (
                pc or len(words) <= 3):
            return "pc_health", {"what": "battery"}
        if pc and any(w.startswith(STATE_WORDS) for w in words):
            return "pc_health", {"what": "all"}
        return None


PC_WORDS = ("kompiuter", "kompas", "kompo", "pc", "laptop", "nesiojam", "procesori", "plokst", "cpu", "gpu")
STATE_WORDS = ("bukl", "bukle", "kaip", "jauci", "tvark", "sveik", "patikrink", "busena", "busen", "viskas", "problem",
               "bed", "status")
FILLER = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a", "tai", "man", "mano", "pasakyk",
          "sakyk", "koks", "kokia", "kokie", "kiek", "ar", "yra", "musu", "pone"}
REMINDER_VERBS = {"primink", "priminti", "pazadink", "prisimink", "isimink", "pamirsk"}
