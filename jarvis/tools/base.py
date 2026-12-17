"""Bendra visų Jarvio įrankių sąsaja.

Kiekvienas įrankis turi aiškią schemą (strict: tik leidžiamos reikšmės) ir funkciją, kuri grąžina trumpą
rezultatą Claude'ui. Klaidos keliamos kaip ToolError: Claude gauna jas kaip is_error ir neapsimeta,
kad veiksmas pavyko.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


class ToolError(Exception):
    """Įrankio klaida, kurią galima saugiai parodyti Claude'ui ir vartotojui."""


class ToolText(str):
    """Įrankio rezultatas su paveikslėliu (pvz. ekrano vaizdu), kurį Claude turi pamatyti.

    Tai paprasta eilutė (tekstas), todėl visur, kur laukiama teksto, ji veikia kaip įprasta;
    Claude jungtys papildomai nusiunčia `image` (JPEG baitai)."""

    image: bytes | None = None
    media_type: str = "image/jpeg"

    def __new__(cls, text: str, image: bytes | None = None, media_type: str = "image/jpeg"):
        obj = super().__new__(cls, text)
        obj.image = image
        obj.media_type = media_type
        return obj


@dataclass(frozen=True)
class Tool:
    definition: dict
    run: Callable[[dict[str, Any]], str]

    @property
    def name(self) -> str:
        return self.definition["name"]


def schema(properties: dict[str, dict], required: list[str] | None = None) -> dict:
    """Griežta JSON schema: jokių papildomų laukų."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties) if required is None else required,
        "additionalProperties": False,
    }


def tool(name: str, description: str, properties: dict[str, dict], run: Callable[[dict[str, Any]], str]) -> Tool:
    return Tool({"name": name, "description": description, "strict": True, "input_schema": schema(properties)}, run)


class Toolbox:
    """Visi Claude'ui prieinami įrankiai: programos (launch_app/close_app) ir papildomi (Chrome, langai, garsas)."""

    def __init__(self, launcher, extra: list[Tool] | None = None, sites: dict | None = None):
        self.launcher = launcher
        self.extra = {t.name: t for t in (extra or [])}
        self.sites = sites or {}  # svetainės greitoms komandoms („atidaryk Delfi“)
        # Papildomi greitų komandų atpažintojai (rutinos, Raid): objektai su match(text) -> (įrankis, args) | None
        self.matchers: list = []
        # Atpažintojai, tikrinami paskutiniai, kai niekas kitas neatpažino (pvz. „atidaryk <bet kuri programa>“)
        self.fallbacks: list = []
        # UndoLog („Jarvis, atšauk“): įsimena, kaip atšaukti kiekvieną sėkmingą veiksmą
        self.undo = None
        # Chrome valdymas ir bendri „Ar tikrai?“ patvirtinimai (nustato build_toolbox)
        self.chrome = None
        self.confirmations = None
        self.computer = None

    def add(self, *tools: Tool) -> None:
        for t in tools:
            self.extra.setdefault(t.name, t)

    def definitions(self) -> list[dict]:
        return self.launcher.tool_definitions() + [t.definition for t in self.extra.values()]

    @property
    def names(self) -> set[str]:
        return {d["name"] for d in self.definitions()}

    def run(self, name: str, args: dict[str, Any]) -> str:
        undo = self.undo
        state = undo.before(name, args) if undo is not None else None
        result = self._run(name, args)
        if undo is not None:
            try:
                undo.after(name, args, state)
            except Exception:  # atšaukimo įsiminimas niekada neturi sugadinti paties veiksmo
                pass
        return result

    def _run(self, name: str, args: dict[str, Any]) -> str:
        if name in ("launch_app", "close_app") and name in self.names:
            return self.launcher.run(name, str(args.get("app_id", "")))
        found = self.extra.get(name)
        if found is None:
            raise ToolError(f"Nežinomas įrankis: {name}")
        return found.run(args)
