"""Rutinos: viena komanda, pvz. „darbo režimas“, atlieka kelis veiksmus iš eilės.

Rutinos aprašomos config/routines.json. Kiekvienas žingsnis vykdomas per tuos pačius Jarvio įrankius
(programos tik iš apps.json, svetainės tik http/https), todėl galioja tie patys saugikliai ir žurnalas.
Jei vienas žingsnis nepavyksta, kiti vis tiek atliekami, o Jarvis pasako, kas nepavyko.

Galimi žingsniai (vienas raktas kiekviename):
  {"launch": "chrome"}          paleisti programą iš apps.json
  {"close": "raid"}             uždaryti programą iš apps.json (reikia "processes")
  {"website": "gmail"}          atidaryti svetainę iš sites.json arba http/https adresą
  {"youtube": "lofi hip hop"}   paleisti YouTube vaizdo įrašą
  {"spotify": "Imagine Dragons"} atidaryti Spotify paiešką
  {"volume": 30}                nustatyti garsą (0–100)
  {"media": "pause"}            sustabdyti muziką ar vaizdo įrašą ("play" – tęsti)
  {"notifications": false}      nutildyti (false) arba įjungti (true) Windows pranešimus
  {"close_terminals": true}     uždaryti tuščius terminalus
  {"wait": 2}                   palaukti kelias sekundes (iki 10), pvz. kol pasileidžia programa
  {"say": "Sėkmingo darbo."}    ką Jarvis pasakys pabaigoje
"""

from __future__ import annotations

import difflib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .base import Tool, ToolError, Toolbox, tool

# žingsnio raktas -> (įrankis, argumentų funkcija)
STEP_TOOLS: dict[str, tuple[str, Callable[[Any], dict[str, Any]]]] = {
    "launch": ("launch_app", lambda v: {"app_id": str(v)}),
    "close": ("close_app", lambda v: {"app_id": str(v)}),
    "website": ("open_website", lambda v: {"target": str(v)}),
    "youtube": ("youtube_play", lambda v: {"query": str(v)}),
    "spotify": ("spotify_search", lambda v: {"query": str(v)}),
    "volume": ("media_control", lambda v: {"action": "set_volume", "amount": int(v)}),
    "media": ("media_control", lambda v: {"action": str(v), "amount": 0}),
    "notifications": ("notifications", lambda v: {"enabled": bool(v)}),
    "close_terminals": ("close_terminals", lambda v: {"include_busy": False}),
}
STEP_KEYS = set(STEP_TOOLS) | {"wait", "say"}
MAX_WAIT_S = 10
START_VERBS = ("ijunk", "pradek", "paleisk", "aktyvuok", "jungiam", "ijungiam", "pradedam", "laikas")


@dataclass(frozen=True)
class Routine:
    routine_id: str
    name: str
    phrases: tuple[str, ...]
    steps: tuple[dict[str, Any], ...]
    description: str = ""


def _norm(text: str) -> str:
    from ..quick import normalize

    return normalize(text)


def load_routines(path: Path | None) -> dict[str, Routine]:
    if path is None or not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, Routine] = {}
    for rid, raw in (data.get("routines") or {}).items():
        steps = tuple(raw.get("steps") or ())
        if not steps:
            raise ValueError(f"Rutina '{rid}': nėra žingsnių ('steps').")
        for step in steps:
            if not isinstance(step, dict) or len(step) != 1 or next(iter(step)) not in STEP_KEYS:
                raise ValueError(
                    f"Rutina '{rid}': neteisingas žingsnis {step!r}. Galimi raktai: {', '.join(sorted(STEP_KEYS))}."
                )
        name = str(raw.get("name") or rid)
        phrases = tuple(raw.get("phrases") or ()) or (name,)
        out[rid] = Routine(rid, name, phrases, steps, str(raw.get("description") or ""))
    return out


def phrase_variants(phrase: str) -> set[str]:
    """„darbo režimas“ -> „darbo rezimas“, „darbo rezima“, „ijunk darbo rezima“, „pradek darbo rezima“ ..."""
    base = _norm(phrase)
    if not base:
        return set()
    forms = {base}
    words = base.split()
    last = words[-1]
    # Galininkas: „režimas“ -> „režimą“, „rutina“ lieka „rutina“, „vakaras“ -> „vakarą“
    if last.endswith("as") and len(last) > 3:
        forms.add(" ".join(words[:-1] + [last[:-1]]))
    if last.endswith("is") and len(last) > 3:
        forms.add(" ".join(words[:-1] + [last[:-2] + "i"]))
    return forms | {f"{verb} {f}" for f in forms for verb in START_VERBS}


@dataclass
class Routines:
    toolbox: Toolbox
    routines: dict[str, Routine]
    sleep: Callable[[float], None] = time.sleep
    phrases: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        for r in self.routines.values():
            for p in r.phrases:
                for v in phrase_variants(p):
                    self.phrases.setdefault(v, r.routine_id)

    def check(self) -> None:
        """Patikrina, ar žingsniai nurodo esamas programas ir įrankius (kviečiama paleidžiant serverį)."""
        launcher = self.toolbox.launcher
        for r in self.routines.values():
            for step in r.steps:
                key, value = next(iter(step.items()))
                if key == "launch" and value not in launcher.apps:
                    raise ValueError(f"Rutina '{r.routine_id}': programos '{value}' nėra apps.json sąraše.")
                if key == "close" and value not in launcher.closable:
                    raise ValueError(f"Rutina '{r.routine_id}': programos '{value}' uždaryti negalima (apps.json be 'processes').")
                if key == "media" and value not in ("pause", "play"):
                    raise ValueError(f"Rutina '{r.routine_id}': media turi būti „pause“ arba „play“.")
                if key == "volume" and not (isinstance(value, int) and 0 <= value <= 100):
                    raise ValueError(f"Rutina '{r.routine_id}': garsas turi būti skaičius 0–100.")

    # ---------- vykdymas ----------

    def run(self, routine_id: str) -> str:
        routine = self.routines.get(routine_id)
        if routine is None:
            names = ", ".join(r.name for r in self.routines.values()) or "nėra"
            raise ToolError(f"Tokios rutinos nėra. Turimos: {names}.")
        done: list[str] = []
        failed: list[str] = []
        say: list[str] = []
        for step in routine.steps:
            key, value = next(iter(step.items()))
            if key == "say":
                say.append(str(value).strip())
                continue
            if key == "wait":
                self.sleep(min(max(float(value), 0), MAX_WAIT_S))
                continue
            tool_name, make_args = STEP_TOOLS[key]
            app = self.toolbox.launcher.apps.get(value) if key in ("launch", "close") else None
            what = _describe(key, app.name if app else value)
            if tool_name not in self.toolbox.names:
                failed.append(what)
                continue
            try:
                self.toolbox.run(tool_name, make_args(value))
                done.append(what)
            except (ToolError, OSError, ValueError):
                failed.append(what)
        text = f"{routine.name} įjungtas" if routine.name.lower().endswith("režimas") else f"{routine.name}: atlikta"
        text += (": " + ", ".join(done) + ".") if done else "."
        if failed:
            text += " Nepavyko: " + ", ".join(failed) + "."
        if say:
            text += " " + " ".join(say)
        return text

    def listing(self) -> str:
        if not self.routines:
            return "Rutinų dar nėra. Jas galima aprašyti faile config/routines.json."
        return "Turimos rutinos: " + ", ".join(r.name for r in self.routines.values()) + "."

    # ---------- greitos komandos ----------

    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        from ..quick import FILLER

        words = [w for w in _norm(text).split() if w not in FILLER]
        phrase = " ".join(words)
        if not phrase or not self.phrases:
            return None
        if phrase in ("kokios rutinos", "kokias turi rutinas", "rutinos", "mano rutinos", "kokie rezimai"):
            return "run_routine", {"routine": "list"}
        rid = self.phrases.get(phrase)
        if rid is None:
            close = difflib.get_close_matches(phrase, list(self.phrases), n=1, cutoff=0.85)
            rid = self.phrases[close[0]] if close else None
        return ("run_routine", {"routine": rid}) if rid else None

    def tool(self) -> Tool:
        listing = "; ".join(
            f"{r.routine_id} ({r.name}{': ' + r.description if r.description else ''})" for r in self.routines.values()
        )
        return tool(
            "run_routine",
            "Paleidžia vartotojo rutiną: kelis veiksmus viena komanda (programos, svetainės, muzika, garsas). "
            f"Rutinos: {listing or 'nėra'}. routine = rutinos ID arba „list“ – išvardinti rutinas.",
            {"routine": {"type": "string", "enum": [*self.routines, "list"]}},
            lambda a: self.listing() if a.get("routine") == "list" else self.run(str(a.get("routine", ""))),
        )


def _describe(key: str, value: Any) -> str:
    return {
        "launch": f"paleidžiu {value}",
        "close": f"uždariau {value}",
        "website": f"atidariau {value}",
        "youtube": f"YouTube {value}",
        "spotify": f"Spotify {value}",
        "volume": f"garsas {value}",
        "media": "muzika sustabdyta" if value == "pause" else "muzika tęsiama",
        "notifications": "pranešimai įjungti" if value else "pranešimai nutildyti",
        "close_terminals": "tušti terminalai uždaryti",
    }[key]
