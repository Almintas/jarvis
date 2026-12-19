"""Ką YouTube televizoriuje rodo iš tiesų: video, pavadinimas, vieta ir ar groja.

Naudojamas YouTube „Lounge“ ryšys – tas pats, kurį naudoja telefono „Žiūrėti per TV“ mygtukas. Jis praneša apie
kiekvieną video, net jei jį pasirinkote pulteliu, ne per Jarvį. Susiejama vieną kartą:
- automatiškai per DIAL (televizorius tinkle pasako savo YouTube ekrano ID), kai YouTube atidarytas televizoriuje;
- arba kodu: televizoriaus YouTube → Nustatymai → „Susieti su TV kodu“ (Link with TV code), kodą įvesti puslapyje.
Raktas laikomas data/youtube_screen.json.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("jarvis.yt_screen")

DIAL_SEARCH = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
               "ST: urn:dial-multiscreen-org:service:dial:1\r\n\r\n").encode()
RETRY_S = 15.0
PING_S = 4.0  # kas kiek sekundžių paklausti, kas groja


def dial_locations(tv_ip: str, timeout: float = 3.0) -> list[str]:
    """DIAL aprašų adresai (LOCATION), kuriuos tinkle paskelbė televizorius tv_ip."""
    found: list[str] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as s:
        s.settimeout(timeout)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        try:
            s.sendto(DIAL_SEARCH, ("239.255.255.250", 1900))
            if tv_ip:
                s.sendto(DIAL_SEARCH, (tv_ip, 1900))
        except OSError as exc:
            log.debug("DIAL paieška: %s", exc)
            return found
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, (ip, _) = s.recvfrom(4096)
            except (TimeoutError, OSError):
                break
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m and (not tv_ip or ip == tv_ip):
                url = m.group(1).decode(errors="ignore")
                if url not in found:
                    found.append(url)
    return found


class YouTubeScreen:
    def __init__(self, state_file: Path, tv_ip: str, note: Callable[..., None] | None = None,
                 title_of: Callable[[str], str] | None = None):
        self.state_file = state_file
        self.tv_ip = tv_ip
        self.note = note or (lambda *a, **k: None)
        self.title_of = title_of or youtube_title
        self.lock = threading.Lock()
        self.now: dict[str, Any] = {"video": "", "title": "", "state": "", "time": 0.0, "duration": 0.0, "at": 0.0}
        self.status = "jungiamasi"
        self.need_code = False
        self._code: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._api = None  # prisijungęs YouTube ryšys (komandoms)
        self._wake: asyncio.Event | None = None

    # ---------- viešai ----------
    def start(self) -> None:
        try:
            import pyytlounge  # noqa: F401
        except ImportError:
            self.status = "Trūksta paketo: pip install -r requirements.txt"
            return
        threading.Thread(target=self._thread, daemon=True, name="yt-screen").start()

    def pair_code(self, code: str) -> None:
        """Kodas iš televizoriaus YouTube „Susieti su TV kodu“."""
        self._code = re.sub(r"\D", "", code)
        if self._loop and self._wake:
            self._loop.call_soon_threadsafe(self._wake.set)

    def playing(self) -> str | None:
        """Ką YouTube televizoriuje rodo dabar (video ID, „“ – nieko), None – ryšio nėra."""
        if self.status != "prijungta" or self._api is None:
            return None
        with self.lock:
            return str(self.now.get("video") or "")

    def refresh(self) -> None:
        """Paprašyti YouTube iškart pranešti, kas groja (atsakymas ateina įvykiu)."""
        api, loop = self._api, self._loop
        if api is not None and loop is not None:
            asyncio.run_coroutine_threadsafe(api.get_now_playing(), loop)

    def play(self, video: str, playlist: str = "", index: int | None = None, timeout: float = 8.0) -> bool:
        """Paleidžia video (ir grojaraštį) per YouTube ryšį – kaip telefono „Žiūrėti per TV“."""
        api, loop = self._api, self._loop
        if api is None or loop is None:
            return False
        params: dict[str, Any] = {"videoId": video, "currentTime": "0"}
        if playlist:
            params["listId"] = playlist
            if index is not None:
                params["currentIndex"] = str(index)
        fut = asyncio.run_coroutine_threadsafe(api._command("setPlaylist", params), loop)
        ok = bool(fut.result(timeout))
        self.note("jarvis", f"YouTube ryšiu: paleisti {video}" + (" iš grojaraščio" if playlist else ""))
        return ok

    def snapshot(self) -> dict:
        with self.lock:
            return {"status": self.status, "need_code": self.need_code, **self.now}

    # ---------- būsena iš YouTube ----------
    def _set(self, **values) -> None:
        with self.lock:
            old = self.now.get("video")
            self.now.update(values, at=time.time())
            changed = values.get("video") and values["video"] != old
        if changed:
            title = ""
            try:
                title = self.title_of(values["video"])
            except Exception as exc:
                log.debug("YouTube pavadinimas: %s", exc)
            with self.lock:
                self.now["title"] = title
            self.note("tv", f"YouTube rodo: {title or values['video']}")

    def _load(self) -> dict | None:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _save(self, api) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps(api.store_auth_state()), encoding="utf-8")
        except OSError as exc:
            log.warning("YouTube ryšio raktas neišsaugotas: %s", exc)

    # ---------- ryšys ----------
    def _thread(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._wake = asyncio.Event()
        self._loop.run_until_complete(self._run())

    async def _run(self) -> None:
        from pyytlounge import EventListener, YtLoungeApi

        screen = self

        class Listener(EventListener):
            async def now_playing_changed(self, event) -> None:
                state = str(getattr(event.state, "name", event.state) or "")
                await asyncio.to_thread(screen._set, video=event.video_id or "", state=state,
                                        time=float(event.current_time or 0), duration=float(event.duration or 0))

            async def playback_state_changed(self, event) -> None:
                state = str(getattr(event.state, "name", event.state) or "")
                screen._set(state=state, time=float(event.current_time or 0), duration=float(event.duration or 0))

        while True:
            try:
                async with YtLoungeApi("Jarvis", Listener()) as api:
                    saved = self._load()
                    if saved:
                        api.load_auth_state(saved)
                    if not api.paired():
                        await self._pair(api)
                    if not api.paired():
                        continue
                    self.need_code = False
                    if not api.linked():
                        await api.refresh_auth()
                    if not await api.connect():
                        await api.refresh_auth()
                        if not await api.connect():
                            self.status = "YouTube televizoriuje neatsiliepia (atidarykite YouTube)"
                            await self._sleep(RETRY_S)
                            continue
                    self._save(api)
                    self._api = api
                    self.status = "prijungta"
                    self.note("tv", "Prisijungta prie YouTube televizoriuje: matysiu, kas groja")
                    await api.get_now_playing()
                    async def ping() -> None:
                        # YouTube ne visada praneša apie video, paleistą ne per šį ryšį – klausiame patys
                        while True:
                            await asyncio.sleep(PING_S)
                            try:
                                await api.get_now_playing()
                            except Exception as exc:
                                log.debug("YouTube getNowPlaying: %s", exc)

                    pinger = asyncio.create_task(ping())
                    try:
                        await api.subscribe()  # laukia, kol ryšys nutrūks
                    finally:
                        pinger.cancel()
                        self._api = None
                    self.status = "ryšys nutrūko, jungiamasi iš naujo"
            except Exception as exc:
                log.debug("YouTube ekranas: %s", exc)
                self.status = f"YouTube ryšys: {exc}"
            await self._sleep(RETRY_S)

    async def _pair(self, api) -> None:
        """Pirma DIAL (be kodo), tada laukiame kodo iš puslapio."""
        self.status = "ieškau YouTube televizoriuje"
        from pyytlounge.dial import get_screen_id_from_dial

        for url in await asyncio.to_thread(dial_locations, self.tv_ip):
            try:
                found = await get_screen_id_from_dial(url)
            except Exception as exc:
                log.debug("DIAL %s: %s", url, exc)
                continue
            if found and await api.pair_with_screen_id(found.screen_id, found.screen_name):
                self._save(api)
                self.note("tv", "YouTube televizoriuje susietas automatiškai")
                return
        if self._code:
            code, self._code = self._code, None
            try:
                if await api.pair(code):
                    self._save(api)
                    self.note("tv", "YouTube televizoriuje susietas kodu")
                    return
            except Exception:
                self.note("error", "YouTube kodas netiko. Patikrinkite jį televizoriuje ir įveskite dar kartą.")
        self.need_code = True
        self.status = "reikia susieti"
        await self._sleep(RETRY_S * 4)  # kodo laukiame ilgiau, DIAL bandome rečiau

    async def _sleep(self, seconds: float) -> None:
        assert self._wake is not None
        self._wake.clear()
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except TimeoutError:
            pass


def youtube_title(video: str) -> str:
    """Video pavadinimas iš YouTube puslapio (tas pats kelias kaip paieška, todėl veikia ir su antivirusine)."""
    from .tv import _youtube_title

    return _youtube_title(video)
