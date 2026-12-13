"""Ryšys su Jarvis serveriu: komandos ir HUD būsenos."""

from __future__ import annotations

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

    def health(self) -> None:
        try:
            r = self._http.get("/health", timeout=3)
        except httpx.HTTPError as exc:
            raise ServerError("Jarvis serveris nepasiekiamas. Paleiskite: python -m jarvis.server") from exc
        if r.status_code != 200:
            raise ServerError("Serveris nepriėmė slaptažodžio (JARVIS_TOKEN).")
