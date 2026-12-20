"""Testinė aplinka: naršyklėje matote, ką Jarvis žino apie televizorių, ir valdote jį komandomis.

Paleidimas: `python -m jarvis.testenv` (arba dukart spustelėkite testas.bat). Atsidaro puslapis
http://127.0.0.1:8790 su televizoriaus būsena, komandų laukeliu ir sąrašu, ką Jarvis siuntė televizoriui.

Numatyta – tikras televizorius iš JARVIS_TV_IP: komandos vykdomos jame, puslapis rodo, kas įjungta ekrane,
garsą ir (jei televizorius leidžia) ekrano nuotrauką. `--fake` – netikras televizorius, kalbantis tuo pačiu
webOS protokolu (WebSocket, SSAP užklausos, pultelio mygtukų lizdas), todėl testuojamas tikras Jarvio kodas
(jarvis/tv.py); tada tikras televizorius nepaliečiamas, duomenys laikomi data/testenv/.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from . import tv as tvmod
from .tv import APPS, LgTv, WebOS, WebSocketLink, _split_names, tv_camera as _tv_camera, wake_on_lan

log = logging.getLogger("jarvis.testenv")

YOUTUBE = APPS["youtube"][0]
GO3 = "lt.go3.tv"
HOME = "com.webos.app.home"
LIVETV = APPS["tv"][0]
FAKE_MAC = "AA:BB:CC:00:11:22"
BOOT_S = 3.0
CONVERSATION_S = 10 * 60  # tiek laiko Jarvis prisimena, ką ką tik kalbėjomės  # kiek sekundžių netikras televizorius „krausis“ po Wake-on-LAN

DEMO_ACCOUNTS = ["Almintas", "Ingrida", "Svečias"]
DEMO_GO3_PROFILES = ["Almintas", "Ingrida", "Vaikai"]
DEMO_GO3_CHANNELS = ["LRT", "LRT Plius", "TV3", "LNK", "BTV", "Info TV", "TV6", "TV8", "Lietuvos rytas"]

INSTALLED = [
    (YOUTUBE, "YouTube"), ("netflix", "Netflix"), ("spotify-beehive", "Spotify"), (GO3, "Go3"),
    ("amazon", "Prime Video"), ("com.disney.disneyplus-prod", "Disney+"), ("com.webos.app.browser", "Naršyklė"),
    (LIVETV, "Live TV"), ("com.lrt.play", "LRT"),
]

# Kaip Jarvio užklausas televizoriui parodyti žmogui
DESCRIBE = {
    "audio/volumeUp": "Garsiau", "audio/volumeDown": "Tyliau", "audio/setVolume": "Nustatyti garsą",
    "audio/setMute": "Nutildyti / įjungti garsą", "audio/getVolume": "Paklausė, koks garsas",
    "tv/channelUp": "Kitas kanalas", "tv/channelDown": "Ankstesnis kanalas", "tv/switchInput": "Perjungti įvestį",
    "media.controls/play": "Tęsti", "media.controls/pause": "Pauzė", "media.controls/rewind": "Atsukti",
    "media.controls/fastForward": "Prasukti", "system/turnOff": "Išjungti televizorių",
    "system.notifications/createToast": "Pranešimas ekrane", "system.launcher/launch": "Paleisti programėlę",
    "system.launcher/close": "Uždaryti programėlę",
    "com.webos.applicationManager/listApps": "Paklausė, kokios programėlės įdiegtos",
    "com.webos.applicationManager/getForegroundAppInfo": "Paklausė, kas dabar rodoma ekrane",
    "com.webos.service.networkinput/getPointerInputSocket": "Paprašė pultelio mygtukų",
}


class FakeTv:
    """Netikro LG webOS televizoriaus būsena ir elgesys (kaip tikras: „Kas žiūri?“, Go3 profiliai, kanalai)."""

    def __init__(self, port: int, accounts: list[str], go3_profiles: list[str], go3_channels: list[str],
                 clock: Callable[[], float] | None = None):
        self.port = port
        self.accounts = accounts
        self.go3_profiles = go3_profiles
        self.go3_channels = go3_channels
        self.clock = clock or time.time
        self.lock = threading.RLock()
        self.events: deque[dict] = deque(maxlen=300)
        self.seq = 0
        self.reset()

    def reset(self) -> None:
        with self.lock:
            self.power = True
            self.booting_until = 0.0
            self.volume = 12
            self.muted = False
            self.app = HOME
            self.paused = False
            self.channel = 1  # televizijos (Live TV) kanalas
            self.input = ""
            self.yt: dict[str, Any] = {"screen": "home", "video": "", "list": "", "account": 0}
            self.go3: dict[str, Any] = {"screen": "live", "profile": 0, "channel": 1}
            self.sel = 0  # pažymėtas elementas („Kas žiūri?“, Go3 profiliai, programėlių eilė)
            self.digits = ""
            self.digits_at = 0.0
            self.toast = ""
            self.toast_at = 0.0
            self.volume_at = 0.0
            self.paired = False

    # ---------- žurnalas ----------
    def note(self, kind: str, text: str, detail: Any = None) -> None:
        with self.lock:
            self.seq += 1
            self.events.append({"n": self.seq, "t": self.clock(), "kind": kind, "text": text,
                                "detail": detail})

    # ---------- maitinimas ----------
    def wake(self) -> None:
        with self.lock:
            if self.power:
                self.note("tv", "Wake-on-LAN gautas, bet televizorius jau įjungtas")
                return
            self.note("jarvis", "Wake-on-LAN: žadina televizorių")
            self.booting_until = self.clock() + BOOT_S
        threading.Timer(BOOT_S, self._booted).start()

    def _booted(self) -> None:
        with self.lock:
            if not self.power and self.booting_until:
                self.power = True
                self.booting_until = 0.0
                self.app = HOME
                self.note("tv", "Televizorius įsijungė")

    def turn_off(self) -> None:
        with self.lock:
            self.power = False
            self.booting_until = 0.0
            self.app = HOME
            self.paused = False
            self.note("tv", "Televizorius išsijungė")

    @property
    def online(self) -> bool:
        return self.power

    # ---------- SSAP užklausos ----------
    def register(self, payload: dict) -> dict:
        with self.lock:
            first = not payload.get("client-key")
            self.paired = True
            self.note("jarvis", "Prisijungė prie televizoriaus" + (" (pirmas kartas, susieta)" if first else ""))
            return {"client-key": "testenv-key"}

    def request(self, uri: str, payload: dict | None) -> tuple[bool, dict | str]:
        short = uri.removeprefix("ssap://")
        payload = payload or {}
        with self.lock:
            label = DESCRIBE.get(short, short)
            extra = self._detail(short, payload)
            self.note("jarvis", label + (f": {extra}" if extra else ""), {"uri": uri, "payload": payload or None})
            try:
                result = self._handle(short, payload)
            except LookupError as exc:
                self.note("error", f"Televizorius atmetė: {exc}")
                return False, str(exc)
            if short in ("com.webos.applicationManager/getForegroundAppInfo", "audio/getVolume"):
                self.note("tv", "Atsakė: " + json.dumps(result, ensure_ascii=False))
            return True, result

    def _detail(self, short: str, payload: dict) -> str:
        if short == "system.launcher/launch":
            name = dict(INSTALLED).get(payload.get("id", ""), payload.get("id", ""))
            target = (payload.get("params") or {}).get("contentTarget", "")
            return name + (f" ({target})" if target else "")
        if short == "system.launcher/close":
            return dict(INSTALLED).get(payload.get("id", ""), payload.get("id", ""))
        if short == "audio/setVolume":
            return str(payload.get("volume"))
        if short == "audio/setMute":
            return "nutildyti" if payload.get("mute") else "įjungti"
        if short == "system.notifications/createToast":
            return f"„{payload.get('message', '')}“"
        if short == "tv/switchInput":
            return str(payload.get("inputId", ""))
        return ""

    def _handle(self, short: str, p: dict) -> dict:
        if short == "audio/volumeUp":
            self._set_volume(self.volume + 1)
        elif short == "audio/volumeDown":
            self._set_volume(self.volume - 1)
        elif short == "audio/setVolume":
            self._set_volume(int(p.get("volume", self.volume)))
        elif short == "audio/setMute":
            self.muted = bool(p.get("mute"))
            self.volume_at = self.clock()
        elif short == "audio/getVolume":
            return {"returnValue": True, "volumeStatus": {"volume": self.volume, "muteStatus": self.muted},
                    "volume": self.volume, "mute": self.muted}
        elif short in ("tv/channelUp", "tv/channelDown"):
            self.app = LIVETV
            self.input = ""
            self.channel = max(1, self.channel + (1 if short.endswith("Up") else -1))
        elif short == "tv/switchInput":
            self.input = str(p.get("inputId", ""))
            self.app = "input"
        elif short == "media.controls/play":
            self.paused = False
        elif short == "media.controls/pause":
            self.paused = True
        elif short in ("media.controls/rewind", "media.controls/fastForward"):
            self._toast("⏪ Atsukta 10 s" if short.endswith("rewind") else "⏩ Prasukta 10 s")
        elif short == "system/turnOff":
            self.turn_off()
        elif short == "system.notifications/createToast":
            self._toast(str(p.get("message", "")))
        elif short == "system.launcher/launch":
            self._launch(str(p.get("id", "")), p)
        elif short == "system.launcher/close":
            if self.app == p.get("id"):
                self.app = HOME
                self.note("tv", "Programėlė uždaryta, rodomas pagrindinis ekranas")
        elif short == "com.webos.applicationManager/listApps":
            return {"returnValue": True, "apps": [{"id": i, "title": t} for i, t in INSTALLED]}
        elif short == "com.webos.applicationManager/getForegroundAppInfo":
            return {"returnValue": True, "appId": "" if self.app == "input" else self.app}
        elif short == "com.webos.service.networkinput/getPointerInputSocket":
            return {"returnValue": True, "socketPath": f"ws://127.0.0.1:{self.port}/pointer"}
        else:
            raise LookupError(f"404 no such service or method ({short})")
        return {"returnValue": True}

    def _set_volume(self, v: int) -> None:
        self.volume = max(0, min(100, v))
        self.muted = False
        self.volume_at = self.clock()

    def _toast(self, text: str) -> None:
        self.toast = text
        self.toast_at = self.clock()

    def _launch(self, app: str, p: dict) -> None:
        if app not in dict(INSTALLED):
            raise LookupError(f"Application not found ({app})")
        running = self.app == app
        self.input = ""
        self.paused = False
        target = str((p.get("params") or {}).get("contentTarget", ""))
        if app == YOUTUBE:
            if not running:
                self.app = app
                self.yt = {"screen": "picker" if self.accounts else "home", "video": "", "list": "",
                           "account": self.yt.get("account", 0)}
                self.sel = 0
                if self.accounts:
                    self.note("tv", "YouTube atsidarė: rodomas „Kas žiūri?“ langas")
            if self.yt["screen"] == "picker":
                if target:
                    self.note("error", "Nuoroda į video pasimetė: YouTube rodo „Kas žiūri?“ langą "
                                       "(taip elgiasi ir tikras televizorius)")
                return
            if target:
                parts = dict(x.split("=", 1) for x in target.split("&") if "=" in x)
                self.yt.update(screen="watch", video=parts.get("v", ""), list=parts.get("list", ""))
                self.note("tv", f"YouTube rodo video {parts.get('v', '')}" +
                          (f" iš grojaraščio {parts['list']}" if parts.get("list") else ""))
            return
        if app == GO3:
            if not running:
                self.app = app
                self.go3["screen"] = "picker" if self.go3_profiles else "live"
                self.sel = 0
                self.note("tv", "Go3 atsidarė" + (": rodomi profiliai" if self.go3_profiles else ""))
            return
        self.app = app

    # ---------- pultelio mygtukai ----------
    def press(self, name: str, source: str = "jarvis") -> None:
        name = name.upper()
        with self.lock:
            self.note(source, f"Pultelis: {name}")
            if name == "POWER":
                if self.power:
                    self.turn_off()
                else:
                    self.power = True
                    self.note("tv", "Televizorius įsijungė")
                return
            if not self.power:
                return
            if name in ("VOLUMEUP", "VOLUMEDOWN"):
                self._set_volume(self.volume + (1 if name == "VOLUMEUP" else -1))
                return
            if name == "MUTE":
                self.muted = not self.muted
                self.volume_at = self.clock()
                return
            if name == "HOME":
                self.app = HOME
                self.sel = 0
                return
            picker = self._picker()
            if picker is not None:
                if name == "LEFT":
                    self.sel = max(0, self.sel - 1)
                elif name == "RIGHT":
                    self.sel = min(len(picker) - 1, self.sel + 1)
                elif name == "ENTER":
                    self._pick(picker)
                elif name == "BACK":
                    self.app = HOME
                return
            if self.app == HOME:
                if name in ("LEFT", "RIGHT"):
                    self.sel = max(0, min(len(INSTALLED) - 1, self.sel + (1 if name == "RIGHT" else -1)))
                elif name == "ENTER":
                    self._launch(INSTALLED[self.sel][0], {})
                return
            if name.isdigit():
                self._digit(name)
                return
            if name in ("CHANNELUP", "CHANNELDOWN"):
                step = 1 if name == "CHANNELUP" else -1
                if self.app == GO3:
                    self.go3["channel"] = max(1, self.go3["channel"] + step)
                    self.note("tv", f"Go3 rodo {self._go3_channel_name()}")
                else:
                    self.app = LIVETV
                    self.channel = max(1, self.channel + step)
                return
            if name == "ENTER" and self.app == YOUTUBE and self.yt["screen"] == "watch":
                self.paused = not self.paused
            elif name == "BACK":
                if self.app == YOUTUBE and self.yt["screen"] == "watch":
                    self.yt["screen"] = "home"
                else:
                    self.app = HOME

    def _picker(self) -> list[str] | None:
        if self.app == YOUTUBE and self.yt["screen"] == "picker":
            return self.accounts or ["Paskyra"]
        if self.app == GO3 and self.go3["screen"] == "picker":
            return self.go3_profiles or ["Profilis"]
        return None

    def _pick(self, names: list[str]) -> None:
        if self.app == YOUTUBE:
            self.yt.update(screen="home", account=self.sel + 1)
            self.note("tv", f"YouTube: pasirinkta paskyra „{names[self.sel]}“")
        else:
            self.go3.update(screen="live", profile=self.sel + 1)
            self.note("tv", f"Go3: pasirinktas profilis „{names[self.sel]}“, rodo {self._go3_channel_name()}")

    def _digit(self, d: str) -> None:
        now = self.clock()
        self.digits = (self.digits if now - self.digits_at < 2.0 else "") + d
        self.digits_at = now
        number = int(self.digits)
        if self.app == GO3:
            self.go3["channel"] = max(1, number)
            if self.go3["screen"] == "live":
                self.note("tv", f"Go3 rodo {self._go3_channel_name()}")
        else:
            self.app = LIVETV
            self.channel = max(1, number)

    def _go3_channel_name(self) -> str:
        n = self.go3["channel"]
        name = self.go3_channels[n - 1] if 0 < n <= len(self.go3_channels) else ""
        return f"{n} kanalą" + (f" ({name})" if name else "")

    # ---------- būsena puslapiui ----------
    def snapshot(self, after: int = 0) -> dict:
        with self.lock:
            now = self.clock()
            return {
                "power": self.power, "booting": bool(self.booting_until), "volume": self.volume,
                "muted": self.muted, "show_volume": now - self.volume_at < 3, "app": self.app,
                "app_title": dict(INSTALLED).get(self.app, ""), "paused": self.paused, "channel": self.channel,
                "input": self.input, "yt": dict(self.yt), "go3": dict(self.go3), "sel": self.sel,
                "picker": self._picker(), "accounts": self.accounts, "go3_profiles": self.go3_profiles,
                "go3_channels": self.go3_channels, "apps": INSTALLED,
                "toast": self.toast if now - self.toast_at < 6 else "",
                "digits": self.digits if now - self.digits_at < 2 else "",
                "events": [e for e in self.events if e["n"] > after],
            }


# ---------------- WebSocket serveris (tas pats protokolas, kaip tikro LG) ----------------

def serve_tv(fake: FakeTv, port: int):
    from websockets.sync.server import serve

    def handler(ws) -> None:
        path = getattr(getattr(ws, "request", None), "path", "/") or "/"
        if not fake.online:
            ws.close()
            return
        try:
            if path.startswith("/pointer"):
                for msg in ws:
                    fields = dict(line.split(":", 1) for line in str(msg).splitlines() if ":" in line)
                    if fields.get("type") == "button" and fields.get("name"):
                        fake.press(fields["name"])
                return
            for raw in ws:
                msg = json.loads(raw)
                if msg.get("type") == "register":
                    key = fake.register(msg.get("payload") or {})
                    ws.send(json.dumps({"type": "registered", "id": msg.get("id"), "payload": key}))
                elif msg.get("type") == "request":
                    ok, result = fake.request(str(msg.get("uri", "")), msg.get("payload"))
                    if ok:
                        ws.send(json.dumps({"type": "response", "id": msg.get("id"), "payload": result}))
                    else:
                        ws.send(json.dumps({"type": "error", "id": msg.get("id"), "error": result}))
        except Exception as exc:  # ryšys nutrūko – Jarvis prisijungs iš naujo
            log.debug("TV ryšys: %s", exc)

    server = serve(handler, "127.0.0.1", port)
    threading.Thread(target=server.serve_forever, daemon=True, name="fake-tv").start()
    return server


# ---------------- tikras televizorius ----------------

class RecordingWebOS(WebOS):
    """Tikras webOS ryšys, kuris kiekvieną Jarvio užklausą ir atsakymą užrašo į puslapio žurnalą."""

    def __init__(self, *args, note: Callable[..., None], **kw):
        super().__init__(*args, **kw)
        self.note = note
        self.quiet = threading.local()  # foninis būsenos tikrinimas žurnalo neužteršia

    def requests(self, calls, pair_timeout: float = 60.0):
        loud = not getattr(self.quiet, "on", False)
        if loud:
            for uri, payload in calls:
                short = uri.removeprefix("ssap://")
                self.note("jarvis", DESCRIBE.get(short, short), {"uri": uri, "payload": payload})
        try:
            out = super().requests(calls, pair_timeout)
        except Exception as exc:
            if loud:
                self.note("error", f"Televizorius: {exc}")
            raise
        if loud:
            for (uri, _), res in zip(calls, out):
                if "/get" in uri or uri.endswith("listApps"):
                    text = json.dumps(res, ensure_ascii=False)
                    self.note("tv", "Atsakė: " + (text[:300] + "…" if len(text) > 300 else text))
        return out

    def buttons(self, names, gap: float = 0.35):
        self.note("jarvis", "Pultelis: " + ", ".join(names))
        return super().buttons(names, gap)


class RealTv:
    """Tikras LG televizorius: ką Jarvis apie jį žino (įjungtas, kas ekrane, garsas) ir jo valdymas puslapyje."""

    POLL_S = 3.0

    def __init__(self, settings: Any, data_dir: Path, port_open: Callable[[str, int], bool] | None = None,
                 link: Callable[[str], Any] | None = None):
        self.events: deque[dict] = deque(maxlen=300)
        self.seq = 0
        self.lock = threading.RLock()
        self.webos = RecordingWebOS(settings.tv_ip, data_dir / "lg_tv.json", link, note=self.note)
        self.tv = LgTv(settings.tv_ip, settings.tv_mac, settings.tv_key, data_dir, settings.tv_kind, webos=self.webos,
                       accounts=settings.tv_youtube_accounts, go3_profiles=settings.tv_go3_profiles,
                       go3_channels=settings.tv_go3_channels, wake=self._wake,
                       camera=_tv_camera(getattr(settings, "tv_camera", "")),
                       **({"port_open": port_open} if port_open else {}))
        self.send_wake = wake_on_lan
        self.accounts = self.tv.accounts
        self.go3_profiles = self.tv.go3_profiles
        self.go3_channels = self.tv.go3_channels
        self.state: dict[str, Any] = {"power": False, "app": "", "app_title": "", "volume": None, "muted": False,
                                      "checked": 0.0, "error": ""}
        self.titles: dict[str, str] = {}
        from .yt_screen import YouTubeScreen

        # Ką YouTube televizoriuje rodo iš tiesų (video, pavadinimas, vieta), net jei pasirinkta pulteliu
        self.youtube = YouTubeScreen(data_dir / "youtube_screen.json", self.tv.ip, note=self.note)
        self.tv.player = self.youtube  # jei YouTube nuorodą praleido – paleidžiama tiesiai per YouTube ryšį
        self.shot_dir = data_dir / "testenv"
        self.shot: bytes = b""
        self.shot_at = 0.0
        self.shot_n = 0
        self.shot_error = ""
        self._stop = threading.Event()

    def note(self, kind: str, text: str, detail: Any = None) -> None:
        with self.lock:
            self.seq += 1
            self.events.append({"n": self.seq, "t": time.time(), "kind": kind, "text": text, "detail": detail})

    # ---------- įjungimas ----------
    WAKE_WATCH_S = 40.0

    def _wake(self, mac: str) -> None:
        """Wake-on-LAN kaip pagrindinis Jarvis, tik dar parodo, kur siųsta ir ar televizorius atsibudo."""
        ip = self.tv.ip
        net = ip.rsplit(".", 1)[0] + ".255" if ip.count(".") == 3 else ""
        self.note("jarvis", f"Wake-on-LAN: MAC {mac}, į 255.255.255.255" + (f", {net} ir tiesiai {ip}" if net else "") +
                  " (prievadai 9 ir 7)")
        try:
            self.send_wake(mac, ip=ip)
        except Exception as exc:
            self.note("error", f"Wake-on-LAN neišsiųstas: {exc}")
            raise
        threading.Thread(target=self._watch_wake, args=(mac,), daemon=True).start()

    def _watch_wake(self, mac: str) -> None:
        started = time.monotonic()
        while time.monotonic() - started < self.WAKE_WATCH_S:
            if self.tv._reachable():
                self.note("tv", f"Televizorius atsibudo po {time.monotonic() - started:.0f} s")
                self.refresh()
                return
            time.sleep(1.0)
        self.note("error", f"Per {self.WAKE_WATCH_S:.0f} s televizorius neatsibudo (adresu {self.tv.ip} neatsiliepia). "
                           "Dažniausios priežastys: televizoriaus nustatymuose išjungta „Įjungti per Wi-Fi“ / "
                           "„Mobile TV On“ (Nustatymai → Bendrieji → Įrenginiai / Išoriniai įrenginiai), "
                           f"neteisingas MAC {mac} (palyginkite su Nustatymai → Tinklas → Wi-Fi → Išplėstiniai) "
                           "arba televizorius po išjungimo jau giliai užmigo.")

    # ---------- būsenos tikrinimas fone ----------
    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="real-tv").start()
        self.youtube.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception as exc:
                log.debug("TV būsena: %s", exc)
            self._stop.wait(self.POLL_S)

    def refresh(self) -> None:
        online = self.tv._reachable()
        st = {"power": online, "checked": time.time(), "error": ""}
        if online and self.webos.paired and not self.tv._is_netcast():
            self.webos.quiet.on = True
            try:
                vol, fg = self.webos.requests([("ssap://audio/getVolume", None),
                                               ("ssap://com.webos.applicationManager/getForegroundAppInfo", None)])
                if not self.titles:
                    apps = self.webos.requests([("ssap://com.webos.applicationManager/listApps", None)])[0]
                    self.titles = {str(a.get("id")): str(a.get("title", "")) for a in apps.get("apps", [])}
                app = str(fg.get("appId", ""))
                st |= {"app": app, "app_title": self.titles.get(app, app),
                       "volume": vol.get("volume", vol.get("volumeStatus", {}).get("volume")),
                       "muted": bool(vol.get("mute", vol.get("volumeStatus", {}).get("muteStatus")))}
            except Exception as exc:
                st["error"] = str(exc)
            finally:
                self.webos.quiet.on = False
        elif online and not self.webos.paired:
            st["error"] = "Jarvis dar nesusietas su televizoriumi: parašykite „susiek televizorių“."
        with self.lock:
            changed = (self.state.get("power"), self.state.get("app")) != (st["power"], st.get("app", ""))
            self.state.update(st)
            if not online:
                self.state.update(app="", app_title="")
        if changed:
            self.note("tv", "Televizorius įjungtas" + (f", ekrane: {st.get('app_title') or 'pagrindinis ekranas'}"
                                                     if online else "") if online else "Televizorius išjungtas")

    def capture(self) -> str:
        """Ekrano nuotrauka (webOS tv/executeOneShot). Daug LG ją leidžia tik televizijai, ne programėlėms."""
        self.webos.quiet.on = True  # nuotraukos žurnale nerodomos – tik triukšmas
        try:
            res = self.webos.requests([("ssap://tv/executeOneShot", None)])[0]
            uri = str(res.get("imageUri", ""))
            if not uri:
                raise RuntimeError("televizorius negrąžino nuotraukos")
            import httpx

            r = httpx.get(uri, timeout=8, verify=False)
            r.raise_for_status()
            with self.lock:
                self.shot, self.shot_error = r.content, ""
                self.shot_at = time.time()
                self.shot_n += 1
            try:  # paskutinė nuotrauka diske: data/testenv/ekranas.jpg (patogu, kai reikia parodyti, kas buvo)
                self.shot_dir.mkdir(parents=True, exist_ok=True)
                (self.shot_dir / "ekranas.jpg").write_bytes(r.content)
            except OSError:
                pass
            return ""
        except Exception as exc:
            with self.lock:
                self.shot_error = f"Šis televizorius ekrano nuotraukos nedavė ({exc})."
            return self.shot_error
        finally:
            self.webos.quiet.on = False

    # ---------- pultelis puslapyje ----------
    def press(self, name: str, source: str = "remote") -> None:
        name = name.upper()
        self.note(source, f"Pultelis puslapyje: {name}")
        simple = {"VOLUMEUP": ("volume_up", 1), "VOLUMEDOWN": ("volume_down", 1),
                  "CHANNELUP": ("channel_up", 1), "CHANNELDOWN": ("channel_down", 1)}
        try:
            if name == "POWER":
                self.tv.run("off" if self.state.get("power") else "on")
            elif name == "MUTE":
                self.tv.run("unmute" if self.state.get("muted") else "mute")
            elif name in simple:
                self.tv.run(simple[name][0], amount=simple[name][1])
            else:
                self.webos.buttons([name])
        except Exception as exc:
            self.note("error", str(exc))
        threading.Thread(target=self.refresh, daemon=True).start()

    def reset(self) -> None:
        with self.lock:
            self.events.clear()
        self.note("tv", "Žurnalas išvalytas")

    def snapshot(self, after: int = 0) -> dict:
        with self.lock:
            return {"real": True, "ip": self.tv.ip, **self.state, "accounts": self.accounts,
                    "go3_profiles": self.go3_profiles, "shot_n": self.shot_n, "shot_error": self.shot_error,
                    "shot_age": time.time() - self.shot_at if self.shot_at else None,
                    "youtube": self.youtube.snapshot(),
                    "yt": self.tv._yt(), "events": [e for e in self.events if e["n"] > after]}


# ---------------- Jarvis prieš netikrą televizorių ----------------

class _NoApps:
    """Testinėje aplinkoje Claude nemato kompiuterio programų: tik televizorių."""

    def tool_definitions(self) -> list[dict]:
        return []

    def run(self, name: str, app_id: str) -> str:
        from .tools.base import ToolError

        raise ToolError("Testinėje aplinkoje programų kompiuteryje neatidarau.")


class TestBench:
    def __init__(self, fake, data_dir: Path, find_video: Callable[[str], str | None] | None = None,
                 search=None, playlist_items=None, brain=None, tv: LgTv | None = None, title_of=None):
        self.log_dir = data_dir / "testenv" if tv is not None else data_dir
        self.fake = fake  # FakeTv arba RealTv: žurnalas, būsena, pultelis
        self.data_dir = data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        self.chat: deque[dict] = deque(maxlen=100)
        self.busy = threading.Lock()
        self._brain = brain
        self.brain_error = ""
        from .tools.base import Toolbox

        if tv is not None:
            self.tv = tv
            self.toolbox = Toolbox(_NoApps(), [tv.tool()])
            return
        key_file = data_dir / "lg_tv.json"
        if key_file.exists():
            key_file.unlink()  # kiekvienas paleidimas – nuo švaraus lapo
        port = fake.port
        webos = WebOS("127.0.0.1", key_file,
                      link=lambda ip: WebSocketLink(ip if "://" in ip else f"ws://127.0.0.1:{port}"))
        extra = {k: v for k, v in (("find_video", find_video), ("search", search),
                                   ("playlist_items", playlist_items), ("title_of", title_of)) if v}
        self.tv = LgTv("127.0.0.1", FAKE_MAC, data_dir=data_dir, kind="webos", webos=webos,
                       wake=lambda mac: fake.wake(), port_open=lambda ip, p: fake.online,
                       arp=lambda ip: FAKE_MAC, find_ip=lambda mac, near: "", accounts=fake.accounts,
                       go3_profiles=fake.go3_profiles, go3_channels=fake.go3_channels, **extra)
        self.toolbox = Toolbox(_NoApps(), [self.tv.tool()])

    def brain(self):
        if self._brain is None:
            self.brain_error = ""
            try:
                from .action_log import ActionLog
                from .config import load_settings

                s = load_settings()
                alog = ActionLog(self.log_dir / "actions.jsonl")
                if s.brain == "api":
                    import anthropic

                    from .brain import Brain

                    self._brain = Brain(anthropic.Anthropic(), s.model, _NoApps(), alog, self.toolbox)
                else:
                    from .brain_pro import ProBrain

                    self._brain = ProBrain(_NoApps(), alog, s.model, self.toolbox)
                self._brain.context = self.context
            except Exception as exc:
                self.brain_error = f"Claude nepasiekiamas: {exc}"
        return self._brain

    def context(self) -> str:
        """Claude'ui: čia valdomas tik televizorius, ir ką ką tik kalbėjomės (kad atsakymą sujungtų su prašymu)."""
        lines = ["TESTINĖ APLINKA: valdai tik televizorių (įrankis lg_tv). „Įjunk YouTube“, „paleisk dainą“ ir pan. "
                 "visada reiškia televizoriuje – neklausk „Kompiuteryje ar televizoriuje?“."]
        recent = [c for c in self.chat if time.time() - c.get("at", 0) < CONVERSATION_S][-6:]
        if recent:
            lines.append("Paskutinis pokalbis (seniausias pirmas):")
            lines += [f"Vartotojas: {c['text']}\nJarvis: {c['reply']}" for c in recent]
        return "\n".join(lines)

    def _quick(self, text: str) -> tuple[str, dict] | None:
        """Greita komanda; testinėje aplinkoje viskas – televizoriui, o atsakymas į klausimą sujungiamas su prašymu."""
        last = self.chat[-1] if self.chat else None
        tries = [text, f"{text} per televizorių"]
        if last and last["reply"].rstrip().endswith("?") and time.time() - last.get("at", 0) < CONVERSATION_S \
                and len(text.split()) <= 6:
            # „Ką paleisti televizoriuje?“ -> „kalėdinių dainų grojaraštį“: kartu su ankstesniu prašymu
            tries.append(f"{last['text']} {text} per televizorių")
        for t in tries:
            found = self.tv.match(t)
            if found and not (found[1].get("action") == "on" and t != text):
                return found
        return None

    def command(self, text: str, mode: str = "auto") -> dict:
        from .brain import run_tool

        text = text.strip()
        if not text:
            return {"reply": "", "how": ""}
        with self.busy:
            self.fake.note("user", f"Jūs: {text}")
            started = time.monotonic()
            how, reply, ok = "", "", True
            matched = self._quick(text) if mode in ("auto", "quick") else None
            if matched:
                name, args = matched
                how = f"greita komanda: {args.get('action')}" + (f" „{args['value']}“" if args.get("value") else "")
                reply, err, _ = run_tool(self.toolbox, name, args)
                ok = not err
            elif mode == "quick":
                how, reply, ok = "greita komanda", "Greita komanda neatpažinta (Claude būtų paklaustas).", False
            else:
                brain = self.brain()
                if brain is None:
                    how, reply, ok = "Claude", self.brain_error, False
                else:
                    how = "Claude"
                    try:
                        out = brain.handle(text)
                        reply = out.text
                        tools = [a for a in out.actions if a.get("tool") == "lg_tv"]
                        if tools:
                            how += ": " + ", ".join(str(a.get("action", "")) for a in tools)
                    except Exception as exc:
                        reply, ok = f"Klaida: {exc}", False
            took = time.monotonic() - started
            entry = {"text": text, "reply": reply, "how": how, "ok": ok, "took": round(took, 1), "at": time.time()}
            self.chat.append(entry)
            self.fake.note("reply", f"Jarvis: {reply}", {"how": how})
            if hasattr(self.fake, "refresh"):  # tikras televizorius: iškart parodyti, kas pasikeitė ekrane
                threading.Thread(target=self.fake.refresh, daemon=True).start()
            return entry


# ---------------- puslapis ----------------

PAGE = Path(__file__).with_name("static") / "testenv.html"


def make_http(bench: TestBench, host: str, port: int) -> ThreadingHTTPServer:
    fake = bench.fake

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def _json(self, data: Any, code: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(min(n, 100_000)) or b"{}")
            except ValueError:
                return {}

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                body = PAGE.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path.startswith("/api/state"):
                after = 0
                if "after=" in self.path:
                    try:
                        after = int(self.path.split("after=", 1)[1].split("&")[0])
                    except ValueError:
                        pass
                self._json({"real": False} | fake.snapshot(after) | {"busy": bench.busy.locked()})
            elif self.path.startswith("/api/shot") and getattr(fake, "shot", b""):
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg" if fake.shot[:2] == b"\xff\xd8" else "image/png")
                self.send_header("Content-Length", str(len(fake.shot)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(fake.shot)
            else:
                self._json({"error": "nėra"}, 404)

        def do_POST(self) -> None:
            body = self._body()
            # Tik iš šio paties puslapio (kitos svetainės naršyklėje negali siųsti komandų)
            origin = self.headers.get("Origin", "")
            if origin and not origin.startswith((f"http://127.0.0.1:{port}", f"http://localhost:{port}")):
                self._json({"error": "draudžiama"}, 403)
                return
            if self.path == "/api/command":
                self._json(bench.command(str(body.get("text", ""))[:500], str(body.get("mode", "auto"))))
            elif self.path == "/api/remote":
                fake.press(str(body.get("button", ""))[:20], source="remote")
                self._json({"ok": True})
            elif self.path == "/api/capture" and hasattr(fake, "capture"):
                err = fake.capture()
                self._json({"ok": not err, "error": err})
            elif self.path == "/api/youtube_code" and hasattr(fake, "youtube"):
                fake.youtube.pair_code(str(body.get("code", ""))[:20])
                self._json({"ok": True})
            elif self.path == "/api/reset":
                fake.reset()
                if isinstance(fake, FakeTv):
                    fake.note("tv", "Televizorius atstatytas į pradinę būseną")
                self._json({"ok": True})
            else:
                self._json({"error": "nėra"}, 404)

    return ThreadingHTTPServer((host, port), Handler)


def _names(env: str, demo: list[str]) -> list[str]:
    return _split_names(os.environ.get(env, "")) or list(demo)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Jarvio testinė aplinka: tikras arba netikras LG televizorius naršyklėje")
    ap.add_argument("--port", type=int, default=8790, help="puslapio prievadas (numatyta 8790)")
    ap.add_argument("--fake", action="store_true", help="netikras televizorius (numatyta – tikras iš JARVIS_TV_IP)")
    ap.add_argument("--tv-port", type=int, default=3790, help="netikro televizoriaus prievadas (numatyta 3790)")
    ap.add_argument("--no-browser", action="store_true", help="neatidaryti naršyklės")
    ap.add_argument("--real-time", action="store_true",
                    help="netikras televizorius: laukti tiek, kiek su tikru (numatyta – greičiau)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    from dotenv import load_dotenv

    from .config import ROOT

    load_dotenv(ROOT / ".env")
    real_ip = os.environ.get("JARVIS_TV_IP", "").strip()
    if real_ip and not args.fake:
        from .config import load_settings

        settings = load_settings()
        data_dir = settings.data_dir or settings.log_file.parent / "data"
        backend = RealTv(settings, data_dir)
        backend.start()
        bench = TestBench(backend, data_dir, tv=backend.tv)
        what = f"tikras televizorius {settings.tv_ip}"
    else:
        if not args.fake:
            print("JARVIS_TV_IP .env faile nenustatytas: rodau netikrą televizorių.")
        if not args.real_time:
            # Netikras televizorius nesikrauna: trumpiname laukimus, kad testuoti būtų greita
            tvmod.PICKER_WAIT, tvmod.PROFILE_SETTLE = 1.5, 0.8
            tvmod.GO3_WAIT, tvmod.GO3_HOME_WAIT, tvmod.BOOT_SETTLE = 1.5, 1.0, 0.5
        backend = FakeTv(args.tv_port, _names("JARVIS_TV_YOUTUBE_ACCOUNTS", DEMO_ACCOUNTS),
                         _names("JARVIS_TV_GO3_PROFILES", DEMO_GO3_PROFILES),
                         _names("JARVIS_TV_GO3_CHANNELS", DEMO_GO3_CHANNELS))
        serve_tv(backend, args.tv_port)
        bench = TestBench(backend, ROOT / "data" / "testenv")
        what = "netikras televizorius"
    http = make_http(bench, "127.0.0.1", args.port)
    url = f"http://127.0.0.1:{args.port}"
    print(f"JARVIS testinė aplinka ({what}): {url}  (Ctrl+C – baigti)")
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
