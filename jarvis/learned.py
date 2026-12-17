"""Jarvis mokosi iš savo patirties: kreivai išgirstas komandas, kurias Claude jau du kartus vienodai
suprato, kitą kartą vykdo iškart, be Claude (greičiau ir be klaidų rizikos).

Pvz. Whisper „paleisk Raid“ dažnai užrašo „Palaesku Raid.“. Pirmą kartą Claude atspėja, kad tai
launch_app raid (~7 s); kai taip nutinka antrą kartą tuo pačiu būdu, frazė įsimenama ir vėliau
įvykdoma per kelias milisekundes.

Saugikliai: mokomasi tik saugių, lengvai atšaukiamų veiksmų (programos, siurblys, garsas, svetainės),
tik kai Claude iškvietė vieną įrankį ir jis pavyko, ir tik po dviejų vienodų kartų. Jei Claude tą pačią
frazę kitą kartą supranta kitaip, išmokta reikšmė pamirštama. „Pamiršk išmoktas komandas“ išvalo viską.

Mokomasi ir iš vakaro peržiūros (review.py): jei komanda nepavyko, o vartotojas ją iškart pakartojo kitais
žodžiais ir tada pavyko, pirmoji frazė susiejama su pavykusiu veiksmu (teach). Saugūs veiksmai kitą kartą
vykdomi iškart, kiti (YouTube, televizorius, svetainės) – tik paklausus „Ar turėjai omeny „...“?“ (suggest);
po dviejų „taip“ jie irgi vykdomi iškart, o „ne“ išmoktą reikšmę pamiršta.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .router import normalize
from .tools.base import Tool, tool

# Įrankiai, kurių veiksmą saugu pakartoti be Claude
SAFE_TOOLS = {"launch_app", "close_app", "open_program", "close_program", "vacuum", "media_control", "open_website"}
# Iš vakaro peržiūros išmokti, bet prieš vykdant pasitikslinama (lengva atšaukti, bet galima ir suklysti)
ASK_TOOLS = {"youtube_play", "lg_tv", "spotify_search", "chrome_control", "web_search", "open_file", "find_file"}
CONFIRMATIONS = 2  # kiek kartų Claude turi vienodai suprasti frazę, kol ji išmokstama
MAX_ENTRIES = 300
MIN_WORDS, MAX_WORDS = 2, 8
SKIP_KEYS = {"tool", "ok", "via", "error", "request"}


class LearnedCommands:
    def __init__(self, path: Path, log=None, now=datetime.now):
        self.path = Path(path)
        self.log = log
        self.now = now
        self._lock = threading.Lock()
        self._items: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._items, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass  # mokymasis niekada neturi sugadinti atsakymo

    @staticmethod
    def _key(text: str) -> str | None:
        words = normalize(text).split()
        if not MIN_WORDS <= len(words) <= MAX_WORDS:
            return None  # vienas žodis („Atidaryk.“) priklauso nuo pokalbio, ilgi sakiniai – per daug įvairūs
        return " ".join(words)

    # ---- greitos komandos (router.early) ----
    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        key = self._key(text)
        with self._lock:
            item = self._items.get(key) if key else None
            if not item or item.get("seen", 0) < CONFIRMATIONS or item.get("ask"):
                return None
            item["used"] = item.get("used", 0) + 1
            self._save()
            return item["tool"], dict(item["args"])

    def peek(self, text: str) -> tuple[str, dict[str, Any]] | None:
        """Kaip match, bet nieko nekeičia (vakaro peržiūra tikrina, ar komanda jau atpažįstama)."""
        key = self._key(text)
        with self._lock:
            item = self._items.get(key) if key else None
            if not item or item.get("seen", 0) < CONFIRMATIONS or item.get("ask"):
                return None
            return item["tool"], dict(item["args"])

    def suggest(self, text: str) -> tuple[str, str, tuple[str, dict[str, Any]]] | None:
        """(raktas, ką vartotojas tada sakė, veiksmas) – jei frazė išmokta iš peržiūros, bet dar reikia paklausti."""
        key = self._key(text)
        with self._lock:
            item = self._items.get(key) if key else None
            if not item or not item.get("ask"):
                return None
            return key, item["ask"], (item["tool"], dict(item["args"]))

    def answered(self, key: str, yes: bool) -> None:
        """Atsakymas į „Ar turėjai omeny ...?“: „taip“ du kartus – vykdoma be klausimo, „ne“ – pamirštama."""
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return
            if not yes:
                del self._items[key]
            else:
                item["yes"] = item.get("yes", 0) + 1
                if item["yes"] >= CONFIRMATIONS:
                    item.pop("ask", None)
                    item["seen"] = max(item.get("seen", 0), CONFIRMATIONS)
            self._save()

    # ---- mokymasis iš vakaro peržiūros ----
    def teach(self, text: str, name: str, args: dict[str, Any], said: str = "") -> str | None:
        """Nepavykusi frazė -> veiksmas, kuris pavyko vartotojui pakartojus. „run“ – vykdoma iškart,
        „ask“ – vykdoma paklausus, None – neišmokta (nesaugus veiksmas ar netinkamas ilgis)."""
        key = self._key(text)
        if key is None or name not in SAFE_TOOLS | ASK_TOOLS:
            return None
        args = {k: v for k, v in args.items() if k not in SKIP_KEYS}
        with self._lock:
            item = {"tool": name, "args": args, "seen": CONFIRMATIONS, "from": "review",
                    "last": self.now().isoformat(timespec="seconds")}
            if name not in SAFE_TOOLS:
                item["ask"] = said or text
            self._items[key] = item
            self._save()
        if self.log is not None:
            self.log.write("learned", text=text, tool=name, via="review", **args)
        return "ask" if name not in SAFE_TOOLS else "run"

    # ---- mokymasis iš Claude atsakymų ----
    def observe(self, text: str, actions: list[dict[str, Any]]) -> None:
        key = self._key(text)
        if key is None:
            return
        ok = [a for a in actions if a.get("ok")]
        single = len(actions) == 1 and len(ok) == 1 and ok[0].get("tool") in SAFE_TOOLS
        with self._lock:
            item = self._items.get(key)
            if not single:
                if item and actions:  # Claude šį kartą elgėsi kitaip – nebepasitikime išmokta reikšme
                    del self._items[key]
                    self._save()
                return
            name = ok[0]["tool"]
            args = {k: v for k, v in ok[0].items() if k not in SKIP_KEYS}
            if item and item["tool"] == name and item["args"] == args:
                item.pop("ask", None)  # Claude pats suprato taip pat – klausti nebereikia
                item["seen"] = item.get("seen", 1) + 1
                if item["seen"] == CONFIRMATIONS and self.log is not None:
                    self.log.write("learned", text=text, tool=name, **args)
            else:
                item = {"tool": name, "args": args, "seen": 1}
                self._items[key] = item
            item["last"] = self.now().isoformat(timespec="seconds")
            if len(self._items) > MAX_ENTRIES:  # seniausiai matytos lauk
                for old in sorted(self._items, key=lambda k: self._items[k].get("last", ""))[:len(self._items) - MAX_ENTRIES]:
                    del self._items[old]
            self._save()

    def _known(self) -> list[str]:
        return [k for k, v in self._items.items() if v.get("seen", 0) >= CONFIRMATIONS]

    def known(self) -> list[str]:
        with self._lock:
            return self._known()

    def forget(self) -> int:
        with self._lock:
            count = len(self._known())
            self._items = {}
            self._save()
            return count

    def tool(self) -> Tool:
        def run(args: dict[str, Any]) -> str:
            if args.get("action") == "forget":
                return f"Pamiršau išmoktas komandas ({self.forget()})."
            known = self.known()
            if not known:
                return "Kol kas nieko neišmokau."
            return f"Išmokau {len(known)} frazių, pvz.: " + "; ".join(known[:10])

        return tool(
            "learned_commands",
            "Frazės, kurias Jarvis išmoko vykdyti iškart (kreivai išgirstos komandos, kurias Claude du kartus "
            "vienodai suprato). list – parodyti, forget – pamiršti visas (jei vartotojas sako, kad Jarvis "
            "išmoko neteisingai).",
            {"action": {"type": "string", "enum": ["list", "forget"]}},
            run,
        )
