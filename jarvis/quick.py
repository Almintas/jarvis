"""Dažnos komandos be AI: muzika, garsas, Chrome, YouTube, svetainės, terminalai.

Atpažįstamos tik aiškios, trumpos frazės („pauzė“, „garsiau“, „kita daina“, „paleisk YouTube Believer“,
„atidaryk Delfi“, „uždaryk terminalus“). Visa kita perduodama Claude. Kiekvienas veiksmas vykdomas per tuos
pačius įrankius kaip ir Claude, todėl galioja tie patys saugikliai ir žurnalas.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Any

FUZZY = 0.8

FILLER = {
    "jarvis", "jarvi", "prasau", "pone", "man", "gal", "gali", "galetum", "galite", "please", "jau", "dabar",
    "greitai", "tuoj", "tuojau", "nu", "ok", "okei", "gerai", "labas", "sveikas",
}

# Visa frazė -> (įrankis, argumentai)
PHRASES: dict[str, tuple[str, dict[str, Any]]] = {}


def _add(tool: str, args: dict[str, Any], *phrases: str) -> None:
    for p in phrases:
        PHRASES[p] = (tool, args)


_add("media_control", {"action": "play_pause", "amount": 0},
     "pauze", "padaryk pauze", "uzdek pauze", "sustabdyk", "sustok", "stop", "pause", "play",
     "sustabdyk muzika", "sustabdyk video", "sustabdyk daina", "sustabdyk youtube", "sustabdyk vaizdo irasa",
     "tesk", "testi", "tesk muzika", "tesk video", "grok toliau", "toliau grok", "leisk toliau", "paleisk toliau")
_add("media_control", {"action": "next", "amount": 0},
     "kita daina", "kitas video", "kitas", "kita", "sekanti daina", "sekantis video", "sekantis", "praleisk",
     "praleisk daina", "next", "kitas vaizdo irasas", "kita dainele")
_add("media_control", {"action": "previous", "amount": 0},
     "ankstesne daina", "ankstesnis video", "praeita daina", "praeitas video", "buvusi daina", "previous")
_add("media_control", {"action": "mute", "amount": 0},
     "nutildyk", "tyla", "isjunk garsa", "ijunk garsa", "mute", "unmute")
_add("media_control", {"action": "volume_up", "amount": 10},
     "garsiau", "pagarsink", "daugiau garso", "padidink garsa", "pagarsink garsa", "louder")
_add("media_control", {"action": "volume_down", "amount": 10},
     "tyliau", "patylink", "pritildyk", "sumazink garsa", "maziau garso", "quieter")
_add("chrome_control", {"action": "new_tab", "tab_number": 0},
     "nauja kortele", "atidaryk nauja kortele", "naujas skirtukas", "atidaryk nauja skirtuka")
_add("chrome_control", {"action": "close_tab", "tab_number": 0},
     "uzdaryk kortele", "uzdaryk skirtuka", "uzdaryk sita kortele", "uzdaryk sia kortele", "uzdaryk sita skirtuka")
_add("chrome_control", {"action": "next_tab", "tab_number": 0},
     "kita kortele", "kitas skirtukas", "sekanti kortele")
_add("chrome_control", {"action": "previous_tab", "tab_number": 0},
     "ankstesne kortele", "ankstesnis skirtukas", "buvusi kortele")
_add("chrome_control", {"action": "reopen_tab", "tab_number": 0},
     "atkurk kortele", "grazink kortele", "atidaryk uzdaryta kortele")
_add("chrome_control", {"action": "back", "tab_number": 0}, "atgal", "grizk atgal", "eik atgal")
_add("chrome_control", {"action": "forward", "tab_number": 0}, "pirmyn", "eik pirmyn")
_add("chrome_control", {"action": "reload", "tab_number": 0},
     "perkrauk", "perkrauk puslapi", "atnaujink puslapi", "perkrauk svetaine")
_add("chrome_control", {"action": "fullscreen", "tab_number": 0},
     "pilnas ekranas", "per visa ekrana", "visas ekranas", "fullscreen", "isskleisk per visa ekrana")
_add("chrome_control", {"action": "scroll_down", "tab_number": 0}, "zemyn", "slink zemyn", "slinkti zemyn")
_add("chrome_control", {"action": "scroll_up", "tab_number": 0}, "aukstyn", "slink aukstyn", "slinkti aukstyn")
_add("chrome_control", {"action": "youtube_forward", "tab_number": 0}, "prasuk", "prasuk pirmyn", "persuk pirmyn")
_add("chrome_control", {"action": "youtube_rewind", "tab_number": 0}, "atsuk", "atsuk atgal", "persuk atgal")
_add("window_control", {"action": "show_desktop", "window": ""},
     "parodyk darbalauki", "darbalaukis", "sumazink viska", "sumazink visus langus", "paslepk langus")
_add("close_terminals", {"include_busy": False},
     "uzdaryk terminalus", "uzdaryk terminala", "uzdaryk nereikalingus terminalus", "isjunk terminalus",
     "uzdaryk visus terminalus", "uzdaryk konsoles", "uzdaryk komandines eilutes", "uzdaryk cmd",
     "uzdaryk terminalus kuriu nereikia", "uzdaryk nereikalingus terminalo langus", "uzdaryk terminalu langus")

PLAY_VERBS = {"paleisk", "ijunk", "grok", "pagrok", "uzleisk", "leisk", "uzdek", "parodyk", "rodyk", "play",
              "faliesku", "faleisk", "paliesk"}
OPEN_VERBS = {"atidaryk", "atidarykite", "atidaryti", "eik", "nueik", "open", "ijunk", "paleisk"}
SEARCH_VERBS = {"ieskok", "paieskok", "surask", "rask", "search", "googlink"}
YOUTUBE_WORDS = {"youtube", "youtubeje", "youtubee", "youtuba", "jutube", "jutub", "jutuba", "jutubas", "jutube"}
GOOGLE_WORDS = {"google", "googl", "gugle", "guglas", "googleje"}
MEDIA_NOUNS = {"daina", "dainele", "dainu", "video", "klipa", "filmuka", "vaizdo", "irasa", "muzikos", "muzika"}
STOP_WORDS = {"per", "i", "is", "in", "on", "e", "a"}  # „paleisk per YouTube“, „YouTube'e“

_VOLUME = re.compile(r"^(nustatyk |padaryk )?(garsa|garsas|garsuma|garsumas|volume)( i| iki| ant| to)? (\d{1,3})( procentu| proc| procentus| procentai)?$")
_TAB = re.compile(r"^(eik i |pereik i |atidaryk )?(kortele|skirtuka|skirtukas|kortele nr|tab) (\d)$")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"\byou ?tube\b", "youtube", text)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _is(word: str, options: set[str], cutoff: float = FUZZY) -> bool:
    return word in options or bool(difflib.get_close_matches(word, list(options), n=1, cutoff=cutoff))


class QuickCommands:
    def __init__(self, sites: dict | None = None):
        # svetainės pavadinimas (be lietuviškų raidžių) -> svetainės ID
        self.site_names: dict[str, str] = {}
        for site_id, site in (sites or {}).items():
            for alias in (site_id, site.name, *site.aliases):
                self.site_names[normalize(alias)] = site_id

    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        words = [w for w in normalize(text).split() if w not in FILLER]
        if not words:
            return None
        phrase = " ".join(words)

        if phrase in PHRASES:
            return PHRASES[phrase]
        close = difflib.get_close_matches(phrase, list(PHRASES), n=1, cutoff=0.85)
        if close:
            return PHRASES[close[0]]

        m = _VOLUME.match(phrase)
        if m and int(m.group(4)) <= 100:
            return "media_control", {"action": "set_volume", "amount": int(m.group(4))}
        m = _TAB.match(phrase)
        if m and m.group(3) != "0":
            return "chrome_control", {"action": "go_to_tab", "tab_number": int(m.group(3))}

        return self._youtube(words) or self._google(words) or self._site(words)

    def _youtube(self, words: list[str]) -> tuple[str, dict[str, Any]] | None:
        yt = [i for i, w in enumerate(words) if _is(w, YOUTUBE_WORDS, 0.75)]
        verb = words[0]
        if yt:
            query_words = [w for i, w in enumerate(words) if i not in yt]
            searching = _is(verb, SEARCH_VERBS)
            if _is(verb, PLAY_VERBS) or searching or _is(verb, OPEN_VERBS):
                query_words = query_words[1:]
            elif yt[0] != 0:
                return None  # „YouTube“ kažkur sakinio viduryje – tegul sprendžia Claude
            while query_words and query_words[0] in STOP_WORDS:
                query_words = query_words[1:]
            while query_words and query_words[-1] in STOP_WORDS:
                query_words = query_words[:-1]
            query = " ".join(query_words)
            if not query:
                return "open_website", {"target": "youtube"}
            if searching:
                return "web_search", {"engine": "youtube", "query": query}
            return "youtube_play", {"query": query}
        # „paleisk dainą Believer“
        if len(words) >= 3 and _is(verb, PLAY_VERBS) and words[1] in MEDIA_NOUNS:
            return "youtube_play", {"query": " ".join(words[2:])}
        return None

    def _google(self, words: list[str]) -> tuple[str, dict[str, Any]] | None:
        g = [i for i, w in enumerate(words) if _is(w, GOOGLE_WORDS)]
        if not g:
            return None
        verb = words[0]
        query_words = [w for i, w in enumerate(words) if i not in g]
        if _is(verb, SEARCH_VERBS) or _is(verb, OPEN_VERBS):
            query_words = query_words[1:]
        elif g[0] != 0:
            return None
        query_words = [w for w in query_words if w not in STOP_WORDS]
        if not query_words:
            return "open_website", {"target": "google"}
        return "web_search", {"engine": "google", "query": " ".join(query_words)}

    def _site(self, words: list[str]) -> tuple[str, dict[str, Any]] | None:
        if len(words) < 2 or not _is(words[0], OPEN_VERBS):
            return None
        rest = [w for w in words[1:] if w not in STOP_WORDS]
        name = " ".join(rest)
        if name in self.site_names:
            return "open_website", {"target": self.site_names[name]}
        close = difflib.get_close_matches(name, list(self.site_names), n=1, cutoff=FUZZY)
        return ("open_website", {"target": self.site_names[close[0]]}) if close else None
