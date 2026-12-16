"""Google Chrome valdymas: svetainės, paieška, YouTube ir kortelės.

Veikia su vartotojo įprastu Chrome (su visais prisijungimais), be nuotolinio derinimo prievado:
- adresai atidaromi paleidžiant chrome.exe su adresu (nauja kortelė esamame lange);
- kortelės ir YouTube valdomos Chrome klavišų kombinacijomis (Ctrl+T, Ctrl+W, K, F ...);
- „paleisk YouTube <daina>“ suranda pirmą vaizdo įrašą YouTube paieškoje ir jį atidaro.
Atidaromi tik http/https adresai: jokių file:, javascript: ar programų.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import quote_plus, urlsplit

from .base import Tool, ToolError, tool
from .desktop import Desktop

YOUTUBE_SEARCH = "https://www.youtube.com/results?search_query={q}"
YOUTUBE_WATCH = "https://www.youtube.com/watch?v={id}"
GOOGLE_SEARCH = "https://www.google.com/search?q={q}"
# Tik vaizdo įrašai (be kanalų ir grojaraščių)
YOUTUBE_VIDEOS_ONLY = "&sp=EgIQAQ%3D%3D"


@dataclass(frozen=True)
class Site:
    site_id: str
    name: str
    url: str
    aliases: tuple[str, ...] = ()


def load_sites(path: Path) -> dict[str, Site]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    sites = {}
    for site_id, entry in data.get("sites", {}).items():
        url = check_url(entry["url"])
        sites[site_id] = Site(site_id, entry.get("name", site_id), url, tuple(entry.get("aliases") or ()))
    return sites


_DOMAIN = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+(:\d+)?(/\S*)?$", re.I)


def check_url(url: str) -> str:
    """Grąžina saugų http/https adresą arba kelia ToolError. „delfi.lt“ -> „https://delfi.lt“."""
    url = url.strip()
    if not url or len(url) > 2000 or any(c.isspace() or ord(c) < 32 for c in url):
        raise ToolError("Netinkamas adresas.")
    if "://" not in url:
        if not _DOMAIN.match(url):
            raise ToolError("Netinkamas adresas.")
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ToolError("Galiu atidaryti tik interneto (http ar https) adresus.")
    return url


def find_chrome() -> str | None:
    candidates = []
    for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
    for path in candidates:
        if path.exists():
            return str(path)
    return None


def _default_open(url: str) -> None:
    """Atidaro adresą Chrome (nauja kortelė), o jei Chrome nėra – numatytoje naršyklėje."""
    chrome = find_chrome() if sys.platform == "win32" else None
    if chrome:
        kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([chrome, url], shell=False, **kwargs)
    elif sys.platform == "win32":
        os.startfile(url)  # type: ignore[attr-defined]
    else:
        import webbrowser

        webbrowser.open(url)


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _default_fetch(url: str) -> str:
    import ssl

    import httpx

    r = httpx.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "lt,en;q=0.8"},
        cookies={"SOCS": "CAI"},  # praleidžia slapukų sutikimo puslapį
        timeout=6,
        follow_redirects=True,
        # Windows sertifikatų saugykla: antivirusai (pvz. AVG) perima HTTPS su savo sertifikatu
        verify=ssl.create_default_context(),
    )
    r.raise_for_status()
    return r.text


_VIDEO = re.compile(r'"videoRenderer":\{"videoId":"([\w-]{11})"')
_TITLE = re.compile(r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"')


def first_video(html: str) -> tuple[str, str] | None:
    """(video ID, pavadinimas) pirmo vaizdo įrašo iš YouTube paieškos puslapio."""
    m = _VIDEO.search(html)
    if not m:
        return None
    t = _TITLE.search(html, m.end(), m.end() + 5000)
    title = ""
    if t:
        try:
            title = json.loads(f'"{t.group(1)}"')
        except ValueError:
            title = t.group(1)
    return m.group(1), title


# „naujausias Samoškos video“: žodžiai, reiškiantys naujausią įrašą (ir kaip juos užrašo Whisper: „naugiausia“)
NEWEST_WORDS = ("naujaus", "naujiaus", "naugiaus", "naujause", "paskutin", "newest", "latest", "naujas", "nauja",
                "nauju", "naujo")
MEDIA_WORDS = ("video", "vaizdo", "klip", "dain", "filmuk", "irasa", "irasas", "irasu")
YOUTUBE_NEWEST = "&sp=CAI%3D"  # YouTube paieška, surikiuota pagal įkėlimo datą
YOUTUBE_FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={id}"
_CHANNEL = re.compile(r'"channelRenderer":\{"channelId":"(UC[\w-]{22})"')
_OWNER = re.compile(r'"browseId":"(UC[\w-]{22})"')
_FEED_ENTRY = re.compile(r"<entry>.*?<yt:videoId>([\w-]{11})</yt:videoId>.*?<title>([^<]*)</title>", re.S)


def _plain(word: str) -> str:
    import unicodedata

    word = unicodedata.normalize("NFKD", word.lower())
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in word if not unicodedata.combining(c)))


def _is_newest(word: str) -> bool:
    w = _plain(word)
    if w.startswith(NEWEST_WORDS):
        return True
    import difflib

    return len(w) >= 6 and difflib.SequenceMatcher(None, w, "naujausia").ratio() >= 0.75


def newest_query(query: str) -> tuple[str, bool]:
    """(paieškos frazė, ar norima naujausio): „naujausias Samoškos video“ -> („Samoškos“, True)."""
    words = query.split()
    if not any(_is_newest(w) for w in words):
        return query, False
    kept = [w for w in words if not _is_newest(w) and not _plain(w).startswith(MEDIA_WORDS)]
    return (" ".join(kept) or query), True


def find_video(query: str, fetch: Callable[[str], str]) -> tuple[str, str] | None:
    """(video ID, pavadinimas). „naujausias X video“ – naujausias X kanalo įrašas: kanalas randamas paieškoje
    (pirmas kanalas arba pirmo įrašo autorius), o naujausias įrašas imamas iš kanalo RSS srauto.
    Vien paieška („naujausias Samoškos video“) duoda populiariausią, ne naujausią įrašą."""
    from urllib.parse import quote_plus

    text, newest = newest_query(query)
    search_url = YOUTUBE_SEARCH.format(q=quote_plus(text))
    if not newest:
        return first_video(fetch(search_url + YOUTUBE_VIDEOS_ONLY))
    html = fetch(search_url)
    video = _VIDEO.search(html)
    channel = _CHANNEL.search(html)
    if channel and (not video or channel.start() < video.start()):
        channel_id = channel.group(1)
    else:
        owner = _OWNER.search(html, video.end(), video.end() + 8000) if video else None
        channel_id = owner.group(1) if owner else ""
    if channel_id:
        try:
            entry = _FEED_ENTRY.search(fetch(YOUTUBE_FEED.format(id=channel_id)))
            if entry:
                import html as html_lib

                return entry.group(1), html_lib.unescape(entry.group(2))
        except Exception:  # srautas nepasiekiamas – paieška pagal datą
            pass
    return first_video(fetch(search_url + YOUTUBE_NEWEST)) or first_video(html)


def short_title(title: str, words: int = 8) -> str:
    """YouTube pavadinimai ilgi: balsu pasakome tik pradžią, be skliaustų (Official Video ir pan.)."""
    title = re.sub(r"[\(\[].*?[\)\]]", "", title)
    title = re.sub(r"[|#].*$", "", title)
    return " ".join(title.split()[:words]).strip(" -–")


# Chrome klavišų kombinacijos. Raktai – veiksmai, kuriuos Claude gali pasirinkti.
KEYS: dict[str, tuple[tuple[str, ...], str]] = {
    "new_tab": (("ctrl", "t"), "Nauja kortelė."),
    "close_tab": (("ctrl", "w"), "Uždariau kortelę."),
    "next_tab": (("ctrl", "tab"), "Gerai."),
    "previous_tab": (("ctrl", "shift", "tab"), "Gerai."),
    "reopen_tab": (("ctrl", "shift", "t"), "Atkūriau kortelę."),
    "back": (("alt", "left"), "Gerai."),
    "forward": (("alt", "right"), "Gerai."),
    "reload": (("f5",), "Perkroviau."),
    "scroll_down": (("pagedown",), "Gerai."),
    "scroll_up": (("pageup",), "Gerai."),
    "zoom_in": (("ctrl", "plus"), "Gerai."),
    "zoom_out": (("ctrl", "minus"), "Gerai."),
    "new_window": (("ctrl", "n"), "Naujas langas."),
    # YouTube (veikia, kai atidaryta YouTube kortelė)
    "youtube_play_pause": (("k",), "Gerai."),
    "youtube_next": (("shift", "n"), "Kitas."),
    "youtube_forward": (("l",), "Gerai."),
    "youtube_rewind": (("j",), "Gerai."),
    "youtube_captions": (("c",), "Gerai."),
}
ACTIONS = sorted(KEYS) + ["fullscreen", "go_to_tab"]


class ChromeControl:
    def __init__(
        self,
        desktop: Desktop,
        sites: dict[str, Site],
        open_url: Callable[[str], None] = _default_open,
        fetch: Callable[[str], str] = _default_fetch,
        wait: Callable[[float], None] = time.sleep,
    ):
        self.desktop = desktop
        self.sites = sites
        self._open = open_url
        self._fetch = fetch
        self._wait = wait

    # ---------- adresai ----------

    def open(self, url: str) -> None:
        try:
            self._open(check_url(url))
        except OSError as exc:
            raise ToolError(f"Nepavyko atidaryti Chrome: {exc}") from exc

    def open_site(self, target: str) -> str:
        site = self.sites.get(target.strip().lower())
        if site:
            self.open(site.url)
            return f"Atidarau {site.name}."
        url = check_url(target)
        self.open(url)
        return f"Atidarau {urlsplit(url).hostname}."

    def search(self, engine: str, query: str) -> str:
        query = query.strip()
        if not query:
            raise ToolError("Nepasakėte, ko ieškoti.")
        if engine == "youtube":
            self.open(YOUTUBE_SEARCH.format(q=quote_plus(query)))
        elif engine == "google":
            self.open(GOOGLE_SEARCH.format(q=quote_plus(query)))
        else:
            raise ToolError(f"Nežinoma paieška: {engine}")
        return "Ieškau."

    def youtube_play(self, query: str) -> str:
        query = query.strip()
        if not query:
            raise ToolError("Nepasakėte, ką paleisti.")
        search_url = YOUTUBE_SEARCH.format(q=quote_plus(query))
        try:
            found = find_video(query, self._fetch)
        except Exception:  # be interneto ar pasikeitė YouTube puslapis – tiesiog parodome paiešką
            found = None
        if not found:
            self.open(search_url)
            return "Atidariau paiešką YouTube."
        video_id, title = found
        self._show(YOUTUBE_WATCH.format(id=video_id))
        name = short_title(title)
        return f"Leidžiu {name}." if name else "Leidžiu."

    def _chrome_windows(self):
        return [w for w in self.desktop.windows() if w.process.lower() == "chrome.exe"]

    def _show(self, url: str) -> None:
        """YouTube adresą atidaro esamoje YouTube kortelėje (kad negrotų du vaizdo įrašai), kitaip – naujoje."""
        windows = self._chrome_windows()
        top = windows[0] if windows else None
        if top and "youtube" in top.title.lower() and self.desktop.focus(top.hwnd):
            self.desktop.press("ctrl", "l")
            self._wait(0.1)
            self.desktop.type_text(url)
            self.desktop.press("enter")
            return
        self.open(url)

    # ---------- kortelės ir klavišai ----------

    def _focus_chrome(self):
        windows = self._chrome_windows()
        if not windows:
            return None
        if not self.desktop.focus(windows[0].hwnd):
            raise ToolError("Nepavyko perjungti į Chrome langą.")
        self._wait(0.1)
        return windows[0]

    def control(self, action: str, tab_number: int = 0) -> str:
        if action not in ACTIONS:
            raise ToolError(f"Nežinomas Chrome veiksmas: {action}")
        window = self._focus_chrome()
        if window is None:
            if action in ("new_tab", "new_window"):
                self.open(self.sites["google"].url if "google" in self.sites else "https://www.google.com/")
                return "Atidariau Chrome."
            raise ToolError("Chrome neatidarytas.")
        if action == "fullscreen":
            # YouTube vaizdo įrašui – jo paties pilnas ekranas (F), kitaip – Chrome (F11)
            self.desktop.press("f" if "youtube" in window.title.lower() else "f11")
            return "Gerai."
        if action == "go_to_tab":
            if not 1 <= tab_number <= 9:
                raise ToolError("Kortelės numeris turi būti nuo 1 iki 9.")
            self.desktop.press("ctrl", str(tab_number))
            return f"Kortelė {tab_number}."
        keys, reply = KEYS[action]
        self.desktop.press(*keys)
        return reply

    # ---------- įrankiai Claude'ui ----------

    def tools(self) -> list[Tool]:
        listing = ", ".join(f"{s.site_id} ({s.name})" for s in self.sites.values())
        return [
            tool(
                "open_website",
                "Atidaro svetainę vartotojo Google Chrome naršyklėje (nauja kortelė). target – svetainės ID iš "
                f"sąrašo: {listing}; arba pilnas http/https adresas, pvz. https://www.delfi.lt. "
                "Kitokių adresų (file:, programų) atidaryti negalima.",
                {"target": {"type": "string", "description": "Svetainės ID arba http/https adresas."}},
                lambda a: self.open_site(str(a.get("target", ""))),
            ),
            tool(
                "web_search",
                "Atidaro paiešką Chrome naršyklėje, kad vartotojas matytų rezultatus ekrane. "
                "engine: google arba youtube. Jei vartotojas nori, kad video ar daina iškart grotų, naudok youtube_play.",
                {
                    "engine": {"type": "string", "enum": ["google", "youtube"]},
                    "query": {"type": "string", "description": "Ko ieškoti."},
                },
                lambda a: self.search(str(a.get("engine", "")), str(a.get("query", ""))),
            ),
            tool(
                "youtube_play",
                "Suranda YouTube ir iškart paleidžia pirmą tinkamą vaizdo įrašą Chrome naršyklėje "
                "(dainą, klipą, muziką, laidą). query – ko ieškoti, pvz. „Imagine Dragons Believer“ ar „lofi muzika“.",
                {"query": {"type": "string", "description": "Paieškos frazė YouTube."}},
                lambda a: self.youtube_play(str(a.get("query", ""))),
            ),
            tool(
                "chrome_control",
                "Valdo atidarytą Google Chrome klavišų kombinacijomis: new_tab, close_tab (uždaro esamą kortelę), "
                "next_tab, previous_tab, reopen_tab (atkuria uždarytą), go_to_tab (tab_number 1–9), back, forward, "
                "reload, scroll_down, scroll_up, zoom_in, zoom_out, new_window, fullscreen. "
                "YouTube kortelėje: youtube_play_pause, youtube_next (kitas video), youtube_forward (+10 s), "
                "youtube_rewind (−10 s), youtube_captions (subtitrai). Muzikos pauzei ir garsui geriau media_control. "
                "Visam Chrome uždaryti naudok close_app.",
                {
                    "action": {"type": "string", "enum": ACTIONS},
                    "tab_number": {"type": "integer", "description": "Tik go_to_tab: kortelės numeris 1–9. Kitaip 0."},
                },
                lambda a: self.control(str(a.get("action", "")), int(a.get("tab_number") or 0)),
            ),
        ]
