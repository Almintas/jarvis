"""Langų išdėstymas balsu: „perkelk Chrome į kairį ekraną“, „Word į dešinę pusę“, „padalink ekraną pusiau“.

Įrankis window_layout:
- move_to_screen – perkelia langą į kitą monitorių ir išdidina jį ten;
- snap_left / snap_right – padeda langą į kairę ar dešinę ekrano pusę;
- split – du langai šalia vienas kito (pirmas kairėje, antras dešinėje); be antro lango imamas kitas viršutinis;
- maximize – išdidina langą (pasirinktame ekrane).

Ekranai: numeriai kaip computer įrankyje (1 – pagrindinis, kiti iš kairės į dešinę) arba žodžiai „kairys“,
„dešinys“, „vidurinis“, „pagrindinis“, „kitas“. Kiekvieno išdėstymo ankstesnė padėtis įsimenama, todėl
„Jarvis, atšauk“ grąžina langus atgal.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from .base import Tool, ToolError, tool
from .desktop import Window
from .screen import Rect, work_areas
from .windows import TERMINAL_WINDOWS, WindowManager, normalize

ACTIONS = ("move_to_screen", "snap_left", "snap_right", "split", "maximize")
SCREEN_WORDS = {
    "kairys": "left", "kairi": "left", "kairio": "left", "kairiji": "left", "kairiajame": "left", "kairiame": "left",
    "kairysis": "left", "left": "left",
    "desinys": "right", "desini": "right", "desinio": "right", "desiniji": "right", "desiniajame": "right",
    "desiniame": "right", "desinysis": "right", "right": "right",
    "vidurinis": "middle", "viduri": "middle", "vidurini": "middle", "vidurinio": "middle", "middle": "middle",
    "centrini": "middle", "centrinis": "middle",
    "pagrindinis": "1", "pagrindini": "1", "pagrindinio": "1", "main": "1", "primary": "1",
    "kita": "next", "kitas": "next", "kito": "next", "next": "next", "kitam": "next",
    "pirma": "1", "pirmas": "1", "pirmo": "1", "antra": "2", "antras": "2", "antro": "2",
    "trecia": "3", "trecias": "3", "treciojo": "3", "trecio": "3",
    "1": "1", "2": "2", "3": "3", "4": "4",
}
MOVE_VERBS = {"perkelk", "permesk", "nukelk", "perstumk", "pastumk", "padek", "perkelti", "move", "mesk", "kelk"}
SPLIT_VERBS = {"padalink", "padalinti", "padalyk", "split"}
SCREEN_NOUNS = {"ekrana", "ekranas", "ekrane", "ekrano", "monitoriu", "monitorius", "monitoriuje", "monitoriaus",
                "screen", "ekranai", "ekranu"}
HALF = {"puse", "pusei", "pusen", "half", "side"}
LEFT_WORDS = {"kaire", "kairen", "kaireje", "kairei", "left"}
RIGHT_WORDS = {"desine", "desinen", "desineje", "desinei", "right"}
_JOIN = re.compile(r"\s(ir|su|and)\s")


def _center(rect: Rect) -> tuple[float, float]:
    return (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2


class WindowLayout:
    def __init__(
        self,
        windows: WindowManager,
        areas: Callable[[], list[tuple[Rect, Rect]]] = work_areas,
        undo=None,
    ):
        self.windows = windows
        self.desktop = windows.desktop
        self._areas = areas
        self.undo = undo  # UndoLog: ankstesnė langų padėtis „atšauk“ komandai

    # ---------- ekranai ----------

    def _screens(self) -> list[tuple[Rect, Rect]]:
        try:
            screens = list(self._areas() or [])
        except Exception:
            screens = []
        if not screens:
            raise ToolError("Nepavyko nustatyti ekranų (veikia tik Windows kompiuteryje).")
        return screens

    def _screen_of(self, hwnd: int, screens) -> int:
        rect = self.desktop.rect(hwnd)
        if not rect:
            return 0
        cx, cy = _center(rect)
        for i, (mon, _work) in enumerate(screens):
            if mon[0] <= cx < mon[2] and mon[1] <= cy < mon[3]:
                return i
        # Centras už visų ekranų: artimiausias monitorius
        return min(range(len(screens)), key=lambda i: abs(_center(screens[i][0])[0] - cx))

    def _pick_screen(self, screen: str, current: int, screens) -> int:
        s = normalize(screen)
        s = SCREEN_WORDS.get(s, s)
        if s in ("", "0", "current"):
            return current
        by_x = sorted(range(len(screens)), key=lambda i: screens[i][0][0])
        if s == "left":
            return by_x[0]
        if s == "right":
            return by_x[-1]
        if s == "middle":
            if len(screens) < 3:
                raise ToolError(f"Ekranų yra {len(screens)}, vidurinio nėra.")
            return by_x[len(by_x) // 2]
        if s == "next":
            return by_x[(by_x.index(current) + 1) % len(by_x)]
        if s.isdigit() and 1 <= int(s) <= len(screens):
            return int(s) - 1
        raise ToolError(f"Ekranų yra {len(screens)}: rinkis 1–{len(screens)}, kairį, dešinį"
                        + (" ar vidurinį." if len(screens) > 2 else "."))

    # ---------- langai ----------

    def _find(self, query: str) -> Window:
        q = normalize(query)
        if len(q) < 2:
            raise ToolError("Kurį langą? Pasakyk programą ar lango pavadinimą.")
        # Lietuviškos galūnės: „Chromą“ -> „chrom“, „Wordą“ -> „word“
        tries = [q] + [q[:-n] for n in (1, 2) if len(q) - n >= 4]
        for attempt in tries:
            found = [w for w in self.windows.find(attempt) if w.process.lower() not in TERMINAL_WINDOWS
                     or "jarvis" not in normalize(w.title)]
            if found:
                return found[0]
        raise ToolError(f"Lango „{query}“ neradau.")

    def _others(self, skip: int) -> Window | None:
        protected = self.windows._protected_windows(self.desktop.windows())
        for w in self.desktop.windows():
            if w.hwnd != skip and w.hwnd not in protected and not w.minimized:
                return w
        return None

    def _remember(self, wins: list[Window]) -> None:
        if self.undo is None:
            return
        before = [(w.hwnd, self.desktop.rect(w.hwnd), self.desktop.is_maximized(w.hwnd)) for w in wins]

        def back() -> str:
            for hwnd, rect, maximized in before:
                if rect:
                    self.desktop.place(hwnd, rect)
                if maximized:
                    self.desktop.maximize(hwnd)
            return "Grąžinau langus, kur buvo."

        self.undo.push("langų išdėstymą", back)

    # ---------- veiksmai ----------

    def act(self, action: str, window: str = "", window2: str = "", screen: str = "") -> str:
        if action not in ACTIONS:
            raise ToolError(f"Nežinomas veiksmas: {action}")
        screens = self._screens()
        if action == "split":
            first = self._find(window) if window.strip() else (self.desktop.foreground() or self._others(0))
            if first is None:
                raise ToolError("Nėra atidarytų langų.")
            second = self._find(window2) if window2.strip() else self._others(first.hwnd)
            if second is None or second.hwnd == first.hwnd:
                raise ToolError("Antro lango neradau. Pasakyk, kuriuos du langus padėti šalia.")
            idx = self._pick_screen(screen, self._screen_of(first.hwnd, screens), screens)
            left, top, right, bottom = screens[idx][1]
            mid = (left + right) // 2
            self._remember([first, second])
            self.desktop.place(first.hwnd, (left, top, mid, bottom))
            self.desktop.place(second.hwnd, (mid, top, right, bottom))
            return f"Padėjau šalia: {_name(first)} kairėje, {_name(second)} dešinėje."
        target = self._find(window)
        idx = self._pick_screen(screen, self._screen_of(target.hwnd, screens), screens)
        left, top, right, bottom = screens[idx][1]
        self._remember([target])
        where = f"{idx + 1} ekrane" if len(screens) > 1 else "ekrane"
        if action == "snap_left":
            self.desktop.place(target.hwnd, (left, top, (left + right) // 2, bottom))
            return f"{_name(target)} – kairėje pusėje."
        if action == "snap_right":
            self.desktop.place(target.hwnd, ((left + right) // 2, top, right, bottom))
            return f"{_name(target)} – dešinėje pusėje."
        # move_to_screen ir maximize: perkeliame į ekraną ir išdidiname
        self.desktop.place(target.hwnd, (left, top, right, bottom))
        self.desktop.maximize(target.hwnd)
        return f"{_name(target)} – {where}." if action == "move_to_screen" else f"Išdidinau {_name(target)}."

    # ---------- greitos komandos be AI ----------

    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        """„perkelk Chrome į kairį ekraną“, „Word į dešinę pusę“, „padalink ekraną pusiau“."""
        from ..quick import FILLER

        words = [w for w in normalize(text).split() if w not in FILLER]
        if len(words) < 2:
            return None
        if words[0] in SPLIT_VERBS:
            rest = [w for w in words[1:] if w not in SCREEN_NOUNS and w not in HALF
                    and w not in ("pusiau", "per", "i", "dvi", "puses", "tarp", "langus", "langu")]
            joined = " ".join(rest)
            parts = [p.strip() for p in _JOIN.split(f" {joined} ") if p.strip() and p.strip() not in ("ir", "su", "and")]
            if not rest:
                return "window_layout", {"action": "split", "window": "", "window2": "", "screen": ""}
            if len(parts) == 2:
                return "window_layout", {"action": "split", "window": parts[0], "window2": parts[1], "screen": ""}
            return None
        verb = words[0] in MOVE_VERBS
        body = words[1:] if verb else words
        if len(body) < 2:
            return None
        # „... į kairę pusę“, „... kairėje“
        tail = [w for w in body[-3:] if w in LEFT_WORDS | RIGHT_WORDS]
        if tail and (verb or any(w in HALF for w in body)):
            side = "snap_left" if tail[-1] in LEFT_WORDS else "snap_right"
            name = [w for w in body if w not in LEFT_WORDS | RIGHT_WORDS | HALF and w not in ("i", "in", "to")]
            if name:
                return "window_layout", {"action": side, "window": " ".join(name), "window2": "", "screen": ""}
            return None
        # „perkelk Chrome į kairį ekraną“, „perkelk Word į 2 ekraną“
        if verb and body[-1] in SCREEN_NOUNS and len(body) >= 3 and body[-2] in SCREEN_WORDS:
            name = [w for w in body[:-2] if w not in ("i", "in", "to")]
            if name:
                return "window_layout", {"action": "move_to_screen", "window": " ".join(name), "window2": "",
                                         "screen": SCREEN_WORDS[body[-2]]}
        return None

    def tool(self) -> Tool:
        return tool(
            "window_layout",
            "Išdėsto programų langus ekranuose. move_to_screen – perkelti langą į kitą monitorių (ten išdidinamas); "
            "snap_left / snap_right – padėti langą į kairę ar dešinę ekrano pusę; split – du langus šalia "
            "(window kairėje, window2 dešinėje; tušti – aktyvus ir kitas viršutinis langas); maximize – išdidinti. "
            "window – programa ar lango pavadinimo dalis (pvz. „chrome“, „word“). screen – „1“, „2“, „3“, "
            "„left“, „right“, „middle“, „next“ arba tuščia (tas pats ekranas). „Jarvis, atšauk“ grąžina atgal.",
            {
                "action": {"type": "string", "enum": list(ACTIONS)},
                "window": {"type": "string"},
                "window2": {"type": "string", "description": "Tik split: antras langas (dešinėje)."},
                "screen": {"type": "string"},
            },
            lambda a: self.act(str(a.get("action", "")), str(a.get("window", "")), str(a.get("window2", "")),
                               str(a.get("screen", ""))),
        )


def _name(window: Window) -> str:
    if window.process.lower() == "applicationframehost.exe":
        return window.title
    return window.process.removesuffix(".exe").removesuffix(".EXE") or window.title
