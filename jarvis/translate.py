"""Vertėjas: „kaip angliškai labas rytas“, „išversk į vokiečių kalbą ...“, „ką reiškia thank you“
ir gyvas vertimas pokalbio metu („vertimo režimas anglų kalba“ ... „baik vertimą“).

Verčiama nemokamai, be rakto: Google Translate (viešas naršyklės plėtinių adresas), o jam neveikiant –
MyMemory. Vertimas ištariamas tos kalbos balsu (Edge neuroniniai balsai), kad skambėtų natūraliai.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from .lt import plain

log = logging.getLogger("jarvis")


@dataclass(frozen=True)
class Lang:
    code: str
    name: str  # „angliškai“ – kaip Jarvis pasako
    voice: str  # Edge balsas
    words: tuple[str, ...]  # kaip kalba vadinama komandoje (be diakritikų)


LANGS: dict[str, Lang] = {lang.code: lang for lang in (
    Lang("en", "angliškai", "en-GB-RyanNeural", ("angliskai", "anglu", "anglisku", "angliska", "english")),
    Lang("de", "vokiškai", "de-DE-ConradNeural", ("vokiskai", "vokieciu", "vokisku", "vokiska")),
    Lang("ru", "rusiškai", "ru-RU-DmitryNeural", ("rusiskai", "rusu", "rusisku", "rusiska")),
    Lang("pl", "lenkiškai", "pl-PL-MarekNeural", ("lenkiskai", "lenku", "lenkisku", "lenkiska")),
    Lang("fr", "prancūziškai", "fr-FR-HenriNeural", ("prancuziskai", "prancuzu", "prancuzisku", "prancuziska")),
    Lang("es", "ispaniškai", "es-ES-AlvaroNeural", ("ispaniskai", "ispanu", "ispanisku", "ispaniska")),
    Lang("it", "itališkai", "it-IT-DiegoNeural", ("italiskai", "italu", "italisku", "italiska")),
    Lang("pt", "portugališkai", "pt-PT-DuarteNeural", ("portugaliskai", "portugalu", "portugalisku")),
    Lang("nl", "olandiškai", "nl-NL-MaartenNeural", ("olandiskai", "olandu", "olandisku", "nyderlandu")),
    Lang("lv", "latviškai", "lv-LV-NilsNeural", ("latviskai", "latviu", "latvisku", "latviska")),
    Lang("et", "estiškai", "et-EE-KertNeural", ("estiskai", "estu", "estisku")),
    Lang("fi", "suomiškai", "fi-FI-HarriNeural", ("suomiskai", "suomiu", "suomisku")),
    Lang("sv", "švediškai", "sv-SE-MattiasNeural", ("svediskai", "svedu", "svedisku")),
    Lang("no", "norvegiškai", "nb-NO-FinnNeural", ("norvegiskai", "norvegu", "norvegisku")),
    Lang("da", "daniškai", "da-DK-JeppeNeural", ("daniskai", "danu", "danisku")),
    Lang("cs", "čekiškai", "cs-CZ-AntoninNeural", ("cekiskai", "ceku", "cekisku")),
    Lang("uk", "ukrainietiškai", "uk-UA-OstapNeural", ("ukrainietiskai", "ukrainieciu", "ukrainiskai", "ukrainu")),
    Lang("tr", "turkiškai", "tr-TR-AhmetNeural", ("turkiskai", "turku", "turkisku")),
    Lang("ja", "japoniškai", "ja-JP-KeitaNeural", ("japoniskai", "japonu", "japonisku")),
    Lang("zh", "kiniškai", "zh-CN-YunxiNeural", ("kiniskai", "kinu", "kinisku")),
    Lang("lt", "lietuviškai", "lt-LT-LeonasNeural", ("lietuviskai", "lietuviu", "lietuvisku", "lietuviska")),
)}
LANG_WORDS = {w: lang.code for lang in LANGS.values() for w in lang.words}
GOOGLE_CODES = {"zh": "zh-CN"}

# Komandos pradžia, po kurios eina kalba ir tekstas („kaip angliškai ...“, „išversk į vokiečių ...“)
ASK_PREFIXES = [p.split() for p in (
    "kaip bus", "kaip pasakyti", "kaip pasakyt", "kaip sakoma", "kaip sakyti", "kaip isversti", "kaip yra",
    "kaip", "isversk", "isverskite", "versk", "isverst", "pasakyk",
)]
MEANING_PREFIXES = [p.split() for p in ("ka reiskia zodis", "ka reiskia fraze", "ka reiskia")]
FILLER = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu", "ei", "hey"}
# Ne vertimas, o ekrano vertimas (tą atlieka Claude, pažiūrėjęs į ekraną)
SCREEN_WORDS = ("ekran", "langa", "puslapi", "tai kas", "kas parasyta")

INTERPRET_STARTS = (
    "vertimo rezimas", "vertimo rezima", "vertejo rezimas", "vertejo rezima", "gyvas vertimas", "gyva vertima",
    "busi vertejas", "buk vertejas", "buk mano vertejas", "busi mano vertejas", "versk pokalbi", "versk mano pokalbi",
    "pradek versti", "pradek vertima", "versk viska", "versk ka sakau",
)
INTERPRET_STOPS = (
    "baik vertima", "baik versti", "baik vertimo rezima", "isjunk vertima", "isjunk vertimo rezima", "stop vertimas",
    "uzteks versti", "nebeversk", "sustabdyk vertima", "baigiam vertima", "baik verst", "gana versti",
)
INTERPRET_LEAD = {"ijunk", "pradek", "ijungti", "paleisk", "jarvis", "prasau", "gal", "gali", "nu"}


class TranslateError(RuntimeError):
    pass


def lang_name(code: str) -> str:
    lang = LANGS.get(code)
    return lang.name if lang else code


def voice_for(code: str | None) -> str | None:
    lang = LANGS.get(code or "")
    return lang.voice if lang else None


class Translator:
    """Nemokamas vertimas be rakto. `http` – httpx.Client (testams galima pakeisti)."""

    def __init__(self, http: httpx.Client | None = None, timeout: float = 8.0):
        self._http = http or httpx.Client(timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})

    def translate(self, text: str, to: str, source: str = "auto") -> tuple[str, str]:
        """Grąžina (vertimas, nustatyta originalo kalba)."""
        text = text.strip()
        if not text:
            return "", source
        try:
            return self._google(text, to, source)
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
            log.warning("Google vertimas nepavyko (%s), bandau MyMemory", exc)
        try:
            return self._mymemory(text, to, source)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise TranslateError("nepavyko išversti. Ar yra internetas?") from exc

    def _google(self, text: str, to: str, source: str) -> tuple[str, str]:
        r = self._http.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": GOOGLE_CODES.get(source, source), "tl": GOOGLE_CODES.get(to, to),
                    "dt": "t", "q": text},
        )
        r.raise_for_status()
        data = r.json()
        out = "".join(part[0] for part in data[0] if part and part[0])
        detected = data[2] if len(data) > 2 and isinstance(data[2], str) else source
        if not out:
            raise ValueError("tuščias vertimas")
        return out.strip(), detected.split("-")[0]

    def _mymemory(self, text: str, to: str, source: str) -> tuple[str, str]:
        src = source if source != "auto" else ("lt" if to != "lt" else "en")
        r = self._http.get("https://api.mymemory.translated.net/get", params={"q": text, "langpair": f"{src}|{to}"})
        r.raise_for_status()
        out = r.json()["responseData"]["translatedText"]
        if not out:
            raise ValueError("tuščias vertimas")
        return str(out).strip(), src


@dataclass
class TranslateCommand:
    """Ką vartotojas paprašė: išversti tekstą (`text`) į `to`, pradėti (`interpret`) ar baigti gyvą vertimą."""

    text: str = ""
    to: str = ""
    interpret: str = ""  # kalbos kodas – pradėti gyvą vertimą, „off“ – baigti
    meaning: bool = False  # „ką reiškia ...“ – verčiama į lietuvių


def _words(text: str) -> tuple[list[str], list[str]]:
    """(originalūs žodžiai, normalizuoti), praleidžiant žodžius vien iš skyrybos."""
    orig, norm = [], []
    for word in text.split():
        p = plain(word)
        if p:
            orig.append(word)
            norm.append(p)
    return orig, norm


def _starts(norm: list[str], prefix: list[str]) -> bool:
    return norm[:len(prefix)] == prefix


def _rest(orig: list[str], start: int, end: int | None = None) -> str:
    return " ".join(orig[start:end]).strip(" ,.:;–-„“\"'«»")


def _lang_at(norm: list[str], i: int) -> tuple[str, int] | None:
    """Kalba nuo i-tojo žodžio: „angliškai“, „į anglų (kalbą)“, „anglų kalba“. Grąžina (kodas, žodžių skaičius)."""
    j = i
    if j < len(norm) and norm[j] in ("i", "is"):
        j += 1
    if j >= len(norm) or norm[j] not in LANG_WORDS:
        return None
    code = LANG_WORDS[norm[j]]
    j += 1
    if j < len(norm) and norm[j] in ("kalba", "kalbos", "kalbai"):
        j += 1
    return code, j - i


def parse(text: str) -> TranslateCommand | None:
    """Atpažįsta vertimo komandą. Kitaip None (tada komandą supras kiti arba Claude)."""
    orig, norm = _words(text)
    while norm and norm[0] in FILLER:
        orig, norm = orig[1:], norm[1:]
    if not norm:
        return None
    phrase = " ".join(norm)

    if any(phrase == s or phrase.startswith(s + " ") for s in INTERPRET_STOPS):
        return TranslateCommand(interpret="off")
    lead = 0
    while lead < len(norm) and norm[lead] in INTERPRET_LEAD:
        lead += 1
    tail = " ".join(norm[lead:])
    for start in INTERPRET_STARTS:
        if tail == start or tail.startswith(start + " "):
            rest = norm[lead + len(start.split()):]
            code = next((LANG_WORDS[w] for w in rest if w in LANG_WORDS), "en")
            return TranslateCommand(interpret=code if code != "lt" else "en")

    if any(w in phrase for w in SCREEN_WORDS):
        return None

    for prefix in MEANING_PREFIXES:
        if _starts(norm, prefix) and len(norm) > len(prefix):
            return TranslateCommand(text=_rest(orig, len(prefix)), to="lt", meaning=True)

    for prefix in ASK_PREFIXES:
        if not _starts(norm, prefix):
            continue
        i = len(prefix)
        # „kaip angliškai labas rytas“, „išversk į vokiečių kalbą: aš vėluosiu“
        found = _lang_at(norm, i)
        if found and i + found[1] < len(norm):
            return TranslateCommand(text=_rest(orig, i + found[1]), to=found[0])
        # „kaip bus labas rytas angliškai“, „išversk labas rytas į anglų kalbą“
        for k in range(i + 1, len(norm)):
            found = _lang_at(norm, k)
            if found and k + found[1] == len(norm):
                return TranslateCommand(text=_rest(orig, i, k), to=found[0])
        # „išversk labas rytas“ – be kalbos: į anglų (arba į lietuvių, jei tekstas ne lietuviškas)
        if prefix[0] in ("isversk", "isverskite", "isverst") and len(norm) > i:
            return TranslateCommand(text=_rest(orig, i), to="")
        return None
    return None


class TranslateCommands:
    """Vertimo komandos be AI (router'iui). Atsakymas – pats vertimas, ištariamas tos kalbos balsu."""

    def __init__(self, translator: Translator | None = None, log=None):
        self.translator = translator or Translator()
        self.log = log

    def _write(self, kind: str, **fields) -> None:
        if self.log is not None:
            self.log.write(kind, **fields)

    def handle(self, text: str):
        from .brain import Reply

        cmd = parse(text)
        if cmd is None:
            return None
        if cmd.interpret == "off":
            entry = {"tool": "interpret", "lang": "off", "ok": True, "via": "router"}
            self._write("tool_call", request=text, **entry)
            return Reply("Baigiu vertimą.", [entry], interpret="off")
        if cmd.interpret:
            name = lang_name(cmd.interpret)
            entry = {"tool": "interpret", "lang": cmd.interpret, "ok": True, "via": "router"}
            self._write("tool_call", request=text, **entry)
            return Reply(f"Vertimo režimas. Kalbėkite lietuviškai arba {name}, versiu. "
                         "Kai baigsite, sakykite „baik vertimą“.", [entry], interpret=cmd.interpret)
        to = cmd.to or "en"
        try:
            out, source = self.translator.translate(cmd.text, to)
            if not cmd.to and source not in ("lt", "auto") and to != "lt":
                # „išversk thank you very much“ – tekstas ne lietuviškas, tai verčiame į lietuvių
                to = "lt"
                out, source = self.translator.translate(cmd.text, to, source)
        except TranslateError as exc:
            # Vertimo paslauga nepasiekiama – išvers Claude (atsakys lietuvišku balsu)
            self._write("translate_error", request=text, to=to, message=str(exc))
            return None
        if cmd.meaning and source == "lt":
            return None  # „ką reiškia gyvenimas“ – klausimas Claude, ne vertimas
        entry = {"tool": "translate", "to": to, "source": source, "ok": True, "via": "router"}
        self._write("tool_call", request=text, result=out, **entry)
        return Reply(out, [entry], lang=to if to != "lt" else None)
