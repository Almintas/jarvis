"""Ryšys su Jarvis serveriu: komandos ir HUD būsenos."""

from __future__ import annotations

import queue
import threading
import time

import httpx

from ..config import Settings


class ServerError(RuntimeError):
    pass


class JarvisAPI:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        host = "127.0.0.1" if settings.host in ("0.0.0.0", "::") else settings.host
        self._http = httpx.Client(
            base_url=f"http://{host}:{settings.port}",
            headers={"Authorization": f"Bearer {settings.token}"},
            timeout=httpx.Timeout(10, read=180),
            transport=transport,
        )

    def command(self, text: str) -> str | None:
        """Atsakymo tekstas, arba None, jei tą pačią komandą ką tik įvykdė kitas įrenginys (telefonas)
        ir jis jau atsakė – tada laptopas nekartoja."""
        try:
            r = self._http.post("/command", json={"text": text})
        except httpx.HTTPError as exc:
            raise ServerError("Nepavyko prisijungti prie Jarvis serverio. Ar jis paleistas?") from exc
        if r.status_code == 401:
            raise ServerError("Serveris nepriėmė slaptažodžio (JARVIS_TOKEN).")
        if r.status_code != 200:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            raise ServerError(str(detail))
        data = r.json()
        if data.get("duplicate"):
            return None
        return data["reply"]

    def state(self, state: str, text: str = "", duration_ms: int | None = None) -> None:
        """HUD būsena. Klaidos nutylimos: balsas turi veikti ir be atidaryto ekrano."""
        body: dict = {"state": state, "text": text}
        if duration_ms:
            body["duration_ms"] = duration_ms
        try:
            self._http.post("/state", json=body, timeout=3)
        except httpx.HTTPError:
            pass

    def announcements(self, after: int) -> tuple[int, list[str]]:
        """Nauji priminimai ir santraukos ištarti: (paskutinis id, tekstai). Klaidos – tuščias sąrašas."""
        try:
            r = self._http.get("/announcements", params={"after": after}, timeout=5)
            data = r.json() if r.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            return after, []
        items = [i for i in data.get("items", []) if isinstance(i, dict) and i.get("text") and i.get("kind") != "security"]
        last = max([after, int(data.get("last_id", after))] + [int(i.get("id", 0)) for i in items])
        return last, [str(i["text"]) for i in items]

    def health(self) -> None:
        try:
            r = self._http.get("/health", timeout=3)
        except httpx.HTTPError as exc:
            raise ServerError("Jarvis serveris nepasiekiamas. Paleiskite: python -m jarvis.server") from exc
        if r.status_code != 200:
            raise ServerError("Serveris nepriėmė slaptažodžio (JARVIS_TOKEN).")


def poll_announcements(api: JarvisAPI, out: "queue.Queue[str]", interval: float = 2.0) -> threading.Thread:
    """Fono gija: kas kelias sekundes paima naujus priminimus iš serverio ir įdeda į eilę ištarti."""

    def run() -> None:
        after = 0
        while True:
            after, texts = api.announcements(after)
            for text in texts:
                out.put(text)
            time.sleep(interval)

    thread = threading.Thread(target=run, name="jarvis-announcements", daemon=True)
    thread.start()
    return thread
