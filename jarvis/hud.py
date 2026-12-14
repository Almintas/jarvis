"""Jarvis ekrano (HUD) būsenos: idle, listening, thinking, speaking, error.

Serveris praneša būsenas visiems atidarytiems HUD langams per /events (Server-Sent Events).
Būseną galima keisti ir iš kito proceso (pvz. būsimo balso kliento) per POST /state.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path

from .tools.base import Tool, ToolError, tool

STATES = ("idle", "listening", "thinking", "speaking", "error")
HUD_FILE = Path(__file__).resolve().parent / "static" / "hud.html"


class StateHub:
    """Saugo dabartinę būseną ir išsiuntinėja pakeitimus prenumeratoriams.

    publish() galima kviesti ir iš sinchroninių FastAPI handlerių (jie veikia kitose gijose).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
        self.current: dict = {"state": "idle", "text": ""}
        self.changed_at = time.monotonic()  # kada paskutinį kartą keitėsi būsena (prižiūrėtojui: ar galima perkrauti)

    def publish(self, state: str, text: str = "", duration_ms: int | None = None) -> None:
        if state not in STATES:
            raise ValueError(f"Nežinoma būsena: {state}")
        event = {"state": state, "text": text}
        if duration_ms:
            event["duration_ms"] = duration_ms  # kiek truks įgarsinimas (HUD tiek rodo „kalbu“)
        with self._lock:
            self.current = event
            self.changed_at = time.monotonic()
            subs = list(self._subs)
        for loop, queue in subs:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, event)
            except RuntimeError:  # ciklas jau uždarytas
                pass

    def show_panel(self, title: str, text: str) -> int:
        """Ilgesnis tekstas HUD skydelyje (vertimas, perskaitytas tekstas); būsena nekeičiama.

        Grąžina, keliems atidarytiems HUD langams išsiųsta."""
        event = {"panel": {"title": title, "text": text}}
        with self._lock:
            subs = list(self._subs)
        for loop, queue in subs:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, event)
            except RuntimeError:
                pass
        return len(subs)

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._subs.add((asyncio.get_running_loop(), queue))
            queue.put_nowait(self.current)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subs = {s for s in self._subs if s[1] is not queue}

    async def stream(self, queue: asyncio.Queue, keepalive: float = 15.0):
        """SSE srautas: pirmiausia dabartinė būsena, po to kiekvienas pakeitimas."""
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), keepalive)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        finally:
            self.unsubscribe(queue)


PANEL_MAX_CHARS = 6000


def show_text_tool(hub: StateHub) -> Tool:
    """Įrankis Claude'ui: ilgą tekstą parodyti HUD ekrane, o balsu pasakyti tik trumpai."""

    def run(args: dict) -> str:
        text = (args.get("text") or "").strip()
        if not text:
            raise ToolError("Nėra ką parodyti.")
        if not hub.show_panel((args.get("title") or "").strip()[:80], text[:PANEL_MAX_CHARS]):
            raise ToolError("HUD langas neatidarytas, todėl tekstas neparodytas. Pasakyk trumpai balsu.")
        return "Tekstas parodytas HUD ekrane. Balsu pasakyk tik trumpą esmę ir kad visas tekstas ekrane."

    return tool(
        "show_text_on_hud",
        "Parodo ilgesnį tekstą Jarvio HUD ekrane, kai balsu jį skaityti būtų per ilga: viso ekrano teksto "
        "vertimą, perskaitytą ilgą tekstą, klaidos taisymo žingsnius. Balsu tada pasakyk tik trumpą esmę. "
        "Tekstas paprastas, be Markdown; pastraipas skirk tuščia eilute.",
        {"title": {"type": "string", "description": "Trumpa antraštė, pvz. „Vertimas“"},
         "text": {"type": "string", "description": "Visas tekstas, kurį parodyti"}},
        run,
    )
