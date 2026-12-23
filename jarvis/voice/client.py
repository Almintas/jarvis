"""Ryšys su Jarvis serveriu: komandos ir HUD būsenos."""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass

import httpx

from ..config import Settings
from .service import write_wav


class ServerError(RuntimeError):
    pass


@dataclass
class Answer:
    """Serverio atsakymas. `lang` – kitos kalbos tekstas (vertimas), `interpret` – gyvo vertimo kalba arba „off“."""

    text: str
    lang: str | None = None
    interpret: str | None = None


class JarvisAPI:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        host = "127.0.0.1" if settings.host in ("0.0.0.0", "::") else settings.host
        self._http = httpx.Client(
            base_url=f"http://{host}:{settings.port}",
            # „voice“: serveris nerodo „kalbu“, kol šis klientas tikrai nepradeda kalbėti
            headers={"Authorization": f"Bearer {settings.token}", "X-Jarvis-Source": "voice"},
            timeout=httpx.Timeout(10, read=180),
            transport=transport,
        )

    def _post(self, path: str, body: dict) -> dict:
        try:
            r = self._http.post(path, json=body)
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
        return r.json()

    def command(self, text: str) -> Answer | None:
        """Atsakymas, arba None, jei tą pačią komandą ką tik įvykdė kitas įrenginys (telefonas)
        ir jis jau atsakė – tada laptopas nekartoja."""
        data = self._post("/command", {"text": text})
        if data.get("duplicate"):
            return None
        return Answer(data["reply"], data.get("lang"), data.get("interpret"))

    def second_opinion(self, audio) -> str | None:
        """Ar įprastas Whisper serveryje frazės pradžioje girdi „Jarvis“ (jo tekstas), kai lietuviškas negirdi."""
        try:
            r = self._http.post("/second-ear", content=write_wav(audio), headers={"Content-Type": "audio/wav"}, timeout=8)
            return r.json().get("heard") if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None  # tada lieka lietuviško modelio atsakymas

    def release_second(self) -> None:
        """Gyvam vertimui reikia vaizdo atminties: serveris atlaisvina antrą modelį."""
        try:
            self._http.delete("/second-ear", timeout=8)
        except httpx.HTTPError:
            pass

    def activity(self) -> tuple[int, str]:
        """Ką serveris dabar daro (pvz. „Ieškau internete.“): (eilės numeris, tekstas)."""
        try:
            r = self._http.get("/activity", timeout=2)
            data = r.json() if r.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            return 0, ""
        return int(data.get("seq", 0)), str(data.get("text", ""))

    def translate(self, text: str, to: str, source: str = "auto") -> str:
        """Vertimas (gyvo vertimo režimui)."""
        return str(self._post("/translate", {"text": text, "to": to, "source": source})["text"])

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
