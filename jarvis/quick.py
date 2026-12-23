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

from .lt import read_number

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


# „sustabdyk“ tik sustabdo, „tęsk“ tik tęsia (anksčiau abu perjungdavo, tad sustabdyta muzika vėl pasileisdavo)
_add("media_control", {"action": "pause", "amount": 0},
     "pauze", "padaryk pauze", "uzdek pauze", "sustabdyk", "sustok", "stop", "pause",
     "sustabdyk muzika", "sustabdyk video", "sustabdyk daina", "sustabdyk youtube", "sustabdyk vaizdo irasa",
     "isjunk muzika", "isjunk muzikele", "isjunk daina", "isjunk video", "pristabdyk", "pristabdyk muzika",
     "stabdyk muzika", "uzteks muzikos")
_add("media_control", {"action": "play", "amount": 0},
     "play", "tesk", "testi", "tesk muzika", "tesk video", "grok toliau", "toliau grok", "leisk toliau",
     "paleisk toliau", "paleisk muzika", "ijunk muzika", "grok muzika", "pagrok muzika", "uzleisk muzika",
     "leisk muzika", "paleisk muzikele", "ijunk muzikele", "noriu muzikos", "muzika")
_add("notifications", {"enabled": False},
     "isjunk pranesimus", "nutildyk pranesimus", "netrukdyk", "netrukdymo rezimas", "ijunk netrukdymo rezima",
     "be pranesimu", "uzdrausk pranesimus", "isjunk notifikacijas")
_add("notifications", {"enabled": True},
     "ijunk pranesimus", "grazink pranesimus", "isjunk netrukdymo rezima", "leisk pranesimus", "ijunk notifikacijas")
_add("car_status", {},
     "kur masina", "kur mano masina", "kur pastaciau masina", "kur palikau masina", "kur pastatyta masina",
     "kur stovi masina", "kiek kuro", "kiek kuro masinoje", "kiek liko kuro", "kokia mano masina",
     "masinos bukle", "kaip masina", "kokia masinos rida", "kiek kilometru nuvaziavo masina",
     "ar yra klaidu masinoje", "masinos klaidos", "akumuliatoriaus itampa", "kokia akumuliatoriaus itampa")
_add("find_phone", {},
     "surask telefona", "rask telefona", "kur mano telefonas", "kur telefonas", "kur padejau telefona",
     "paskambink i telefona", "paskambink i mano telefona", "suskambink telefona", "kur dingo telefonas")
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

_add("screenshot", {},
     "ekrano nuotrauka", "padaryk ekrano nuotrauka", "nufotografuok ekrana", "nufotkink ekrana", "screenshot",
     "padaryk screenshot", "padaryk skrinsota", "skrinsotas", "nuotrauka ekrano")
_add("power_control", {"action": "lock", "confirmed": False},
     "uzrakink kompiuteri", "uzrakink", "uzrakink ekrana", "uzrakink pc", "lock")
_add("power_control", {"action": "sleep", "confirmed": False},
     "uzmigdyk kompiuteri", "uzmigdyk", "uzmigdyk pc", "miego rezimas")
_add("power_control", {"action": "shutdown", "confirmed": False},
     "isjunk kompiuteri", "isjunk pc", "isjunk kompa", "issijunk", "isjunk sistema")
_add("power_control", {"action": "restart", "confirmed": False},
     "perkrauk kompiuteri", "perkrauk pc", "perkrauk kompa", "restartuok kompiuteri", "restartuok")
_add("power_control", {"action": "confirm", "confirmed": False},
     "taip", "taip isjunk", "taip perkrauk", "patvirtinu", "tikrai", "taip tikrai", "jo", "yes")
_add("power_control", {"action": "cancel", "confirmed": False},
     "atsauk isjungima", "neisjunk", "neisjunk kompiuterio", "atsauk perkrovima", "nereikia isjungti")
_add("discord_control", {"action": "mute"},
     "nutildyk mikrofona", "isjunk mikrofona", "ijunk mikrofona", "nutildyk mane", "discord mute",
     "isjunk mikrofona discord", "ijunk mikrofona discord", "nutildyk discord mikrofona", "mute discord")
_add("discord_control", {"action": "deafen"},
     "nutildyk discord", "isjunk discord garsa", "ijunk discord garsa", "deafen", "discord deafen", "apkurtink discord")
_add("game_mode", {"action": "start"},
     "zaidimu rezimas", "ijunk zaidimu rezima", "zaidimu rezima", "gaming rezimas", "game mode", "zaidziam",
     "laikas zaisti", "pradek zaidimu rezima", "ijunk game mode")
_add("game_mode", {"action": "stop"},
     "isjunk zaidimu rezima", "baik zaidimu rezima", "baigiam zaisti", "baigiau zaisti", "isjunk game mode",
     "zaidimu rezimas baigtas", "baik game mode")

PAUSE = PHRASES["pauze"]
PLAY = PHRASES["tesk"]

PLAY_VERBS = {"paleisk", "ijunk", "grok", "pagrok", "uzleisk", "leisk", "uzdek", "parodyk", "rodyk", "play",
              "faliesku", "faleisk", "paliesk"}
OPEN_VERBS = {"atidaryk", "atidarykite", "atidaryti", "eik", "nueik", "open", "ijunk", "paleisk"}
SEARCH_VERBS = {"ieskok", "paieskok", "surask", "rask", "search", "googlink"}
SPOTIFY_WORDS = {"spotify", "spotifai", "spotifaj", "spotifyje", "spotifajuje", "spotifa", "spotifajus", "spotifaju"}
SWITCH_VERBS = {"perjunk", "persijunk", "pereik"}
YOUTUBE_WORDS = {"youtube", "youtubeje", "youtubee", "youtuba", "jutube", "jutub", "jutuba", "jutubas", "jutube"}
GOOGLE_WORDS = {"google", "googl", "gugle", "guglas", "googleje"}
MEDIA_NOUNS = {"daina", "dainele", "dainu", "video", "klipa", "filmuka", "vaizdo", "irasa", "muzikos", "muzika"}
# Žodžiai, reiškiantys „tą patį“ įrašą: „paleisk jį“, „tęsk vaizdo įrašą“ – tai ne paieška
GENERIC_MEDIA = {
    "vaizdo", "vaizdu", "irasa", "irasas", "irasu", "video", "klipa", "dabartini", "dabartinis", "si", "sita", "ta", "ji", "jo", "toliau", "atgal", "vel", "youtube",
}
# „išjunk YouTube“: „isjunk“ panašus į „ijunk“, todėl šie žodžiai niekada nereiškia „atidaryk/paleisk“
CLOSE_LIKE = {"isjunk", "isjunkite", "isjungti", "uzdaryk", "uzdarykite", "uzdaryti", "isciunk", "isciung"}
PAUSE_VERBS = {"sustabdyk", "pristabdyk", "stabdyk", "sustok", "pauze"}
VOLUME_STARTS = ("gars", "pagarsin", "pritild", "patild", "patylin", "sumazin", "padidin", "tyliau")
PC_PLACE = ("kompiuter", "kompa", "kompe", "kompu")
STOP_WORDS = {"per", "i", "is", "in", "on", "e", "a"}  # „paleisk per YouTube“, „YouTube'e“

_VOLUME = re.compile(r"^(nustatyk |padaryk )?(garsa|garsas|garsuma|garsumas|volume)( i| iki| ant| to)? (\d{1,3})( procentu| proc| procentus| procentai)?$")
_TAB = re.compile(r"^(eik i |pereik i |atidaryk )?(kortele|skirtuka|skirtukas|kortele nr|tab) (\d)$")


def _generic(words: list[str]) -> bool:
    """Ar likę žodžiai tik „vaizdo įrašą“, „jį“, „dabartinį“ ir pan. (ir kreivai atpažinti, pvz. „vaidrėšą“)."""
    if not words:
        return False
    if all(w in GENERIC_MEDIA or difflib.get_close_matches(w, list(GENERIC_MEDIA), n=1, cutoff=0.7) for w in words):
        return True
    if len(words) > 2:
        return False
    return difflib.SequenceMatcher(None, " ".join(words), "vaizdo irasa").ratio() >= 0.6


def volume_level(words: list[str]) -> int | None:
    """„pritildyk kompiuterį iki penkiasdešimt“, „nustatyk garsą šešiasdešimt procentų“ -> 50, 60.
    Kiekvienas žodis turi būti suprastas: kitaip (pvz. „... ir paleisk muziką“) sprendžia Claude."""
    volume = to = False
    level = None
    i = 0
    while i < len(words):
        w = words[i]
        number = read_number(words, i)
        if number is not None:
            if level is not None:
                return None  # „šešis dešimt“: šešiasdešimt ar dešimt – neaišku
            level, used = number
            i += used
            continue
        if w.startswith(VOLUME_STARTS):
            volume = True
        elif w in ("iki", "ties", "ant"):
            to = True
        elif not (w.startswith(PC_PLACE + ("procent",)) or w in ("nustatyk", "padaryk", "i", "per", "proc")):
            return None
        i += 1
    named = any(w.startswith("gars") and not w.startswith("garsiau") for w in words)
    # „patildyk penkiais“ – žingsnis, ne lygis: be „garsą“ būtinas „iki“
    return level if level is not None and level <= 100 and volume and (to or named) else None


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"\byou ?tube\b", "youtube", text)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _is(word: str, options: set[str], cutoff: float = FUZZY) -> bool:
    return word in options or bool(difflib.get_close_matches(word, list(options), n=1, cutoff=cutoff))


class QuickCommands:
    def __init__(self, sites: dict | None = None, matchers: list | None = None):
        # Papildomi atpažintojai (rutinos, Raid užduotys): tikrinami pirmiausia
        self.matchers = list(matchers or [])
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

        for matcher in self.matchers:
            found = matcher.match(text)
            if found:
                return found

        if phrase in PHRASES:
            return PHRASES[phrase]
        close = difflib.get_close_matches(phrase, list(PHRASES), n=1, cutoff=0.85)
        if close:
            return PHRASES[close[0]]

        # „sustabdyk vaizdo įrašą“, „susitabdyk vaidrėšą“, „pristabdyk YouTube“
        if _is(words[0], PAUSE_VERBS) and _generic(words[1:]):
            return PAUSE

        m = _VOLUME.match(phrase)
        if m and int(m.group(4)) <= 100:
            return "media_control", {"action": "set_volume", "amount": int(m.group(4))}
        level = volume_level(words)
        if level is not None:
            return "media_control", {"action": "set_volume", "amount": level}
        m = _TAB.match(phrase)
        if m and m.group(3) != "0":
            return "chrome_control", {"action": "go_to_tab", "tab_number": int(m.group(3))}

        if words[0] in CLOSE_LIKE:
            return None  # „išjunk YouTube“, „uždaryk Spotify Believer“ – ne paleidimas; tegul sprendžia Claude
        return (
            self._spotify(words) or self._youtube(words) or self._google(words) or self._site(words)
            or self._switch(words)
        )

    def _spotify(self, words: list[str]) -> tuple[str, dict[str, Any]] | None:
        """„paleisk Believer per Spotify“, „Spotify Imagine Dragons“, „ieškok Spotify Queen“."""
        sp = [i for i, w in enumerate(words) if _is(w, SPOTIFY_WORDS, 0.8)]
        if not sp:
            return None
        verb = words[0]
        query_words = [w for i, w in enumerate(words) if i not in sp]
        if _is(verb, PLAY_VERBS) or _is(verb, SEARCH_VERBS) or _is(verb, OPEN_VERBS):
            query_words = query_words[1:]
        elif sp[0] != 0:
            return None
        query_words = [w for w in query_words if w not in STOP_WORDS and w not in MEDIA_NOUNS]
        if not query_words:
            return None  # „paleisk Spotify“ – programos paleidimas (router)
        if _generic(query_words):
            return PAUSE if _is(verb, PAUSE_VERBS) else PLAY
        return "spotify_search", {"query": " ".join(query_words)}

    def _switch(self, words: list[str]) -> tuple[str, dict[str, Any]] | None:
        """„perjunk į Discord“, „pereik į Notepad“ – lango perjungimas."""
        if len(words) < 2 or not _is(words[0], SWITCH_VERBS):
            return None
        rest = [w for w in words[1:] if w not in STOP_WORDS and w not in ("langa", "programa")]
        if not rest:
            return None
        return "window_control", {"action": "focus", "window": " ".join(rest)}

    def _youtube(self, words: list[str]) -> tuple[str, dict[str, Any]] | None:
        yt = [i for i, w in enumerate(words) if _is(w, YOUTUBE_WORDS, 0.75)]
        verb = words[0]
        if yt:
            # „... kompiuteryje“, „per kompiuterį“ – vieta, ne paieškos žodžiai
            query_words = [w for i, w in enumerate(words) if i not in yt and not w.startswith(PC_PLACE)]
            searching = _is(verb, SEARCH_VERBS)
            if _is(verb, PLAY_VERBS) or searching or _is(verb, OPEN_VERBS):
                query_words = query_words[1:]
            elif yt[0] != 0:
                return None  # „YouTube“ kažkur sakinio viduryje – tegul sprendžia Claude
            # „įjunk YouTube ir paleisk Samoškos video“: „ir paleisk“ – ne paieškos dalis
            while query_words and (query_words[0] in STOP_WORDS or query_words[0] in ("ir", "ten", "dabar")
                                   or _is(query_words[0], PLAY_VERBS)):
                query_words = query_words[1:]
            while query_words and query_words[-1] in STOP_WORDS:
                query_words = query_words[:-1]
            query = " ".join(query_words)
            if not query:
                return "open_website", {"target": "youtube"}
            if _generic(query_words) and not searching:
                return PAUSE if _is(verb, PAUSE_VERBS) else PLAY  # „paleisk jo YouTube vaizdo įrašą“ – tęsti, ne ieškoti naujo
            if len(query.replace(" ", "")) < 3:
                return None  # „atidaryk jūtų ba“ – per mažai, kad ieškotume; tegul sprendžia Claude
            if searching:
                return "web_search", {"engine": "youtube", "query": query}
            return "youtube_play", {"query": query}
        if len(words) >= 2 and (_is(verb, PLAY_VERBS) or verb in ("tesk", "testi")) and _generic(words[1:]):
            return PLAY  # „paleisk vaizdo įrašą“, „tęsk dabartinį“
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
