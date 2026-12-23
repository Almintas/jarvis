"""Užrašai ir sąrašai: „užsirašyk, kad rytoj skambinti Tomui“, „sukurk pirkinių sąrašą“,
„pridėk pieną ir duoną į pirkinių sąrašą“, „kas pirkinių sąraše“, „išbrauk pieną iš pirkinių sąrašo“.

Saugoma `data/notes.json` kompiuteryje (ne GitHub'e). Telefonas tuos pačius užrašus mato ir keičia per
`GET /notes` ir `POST /notes/ops`, o be kompiuterio pakeitimus susikaupia ir nusiunčia vėliau, todėl
telefone ir kompiuteryje sąrašai visada tie patys.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .lt import plain, plural, tokens
from .tools.base import Tool, ToolError, tool

log = logging.getLogger("jarvis")

MAX_NOTES = 500
MAX_LISTS = 30
MAX_ITEMS = 200
MAX_TEXT = 500
DEFAULT_LIST = "pirkinių"

FILLER = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "galite", "nu", "ok", "okei", "o", "a", "tai", "pone"}
NOTE_VERBS = {"uzsirasyk", "uzrasyk", "pasizymek", "uzsizymek", "uzsirasykite", "uzrasykite", "pasizymekite",
              "uzfiksuok", "isirasyk"}
NOTE_INTO = {"irasyk", "pridek", "idek", "itrauk", "parasyk", "issaugok"}
READ_VERBS = {"perskaityk", "skaityk", "paskaityk", "parodyk", "pasakyk", "ka", "kas", "kokie", "kokius", "kiek",
              "sakyk", "mano", "atidaryk"}
DELETE_VERBS = {"istrink", "panaikink", "pasalink", "ismesk", "isbrauk", "nubrauk", "isimk", "trink", "isvalyk"}
CREATE_VERBS = {"sukurk", "susikurk", "padaryk", "pradek", "sudaryk", "sukurti", "naujas", "nauja", "sudaryti"}
ADD_VERBS = {"pridek", "idek", "irasyk", "uzrasyk", "uzsirasyk", "itrauk", "prirasyk", "rasyk", "ikelk",
             "pridekite", "idekite", "irasykite", "papildyk", "ispirk", "parasyk", "pazymek"}
REMOVE_VERBS = {"isbrauk", "istrink", "ismesk", "isimk", "pasalink", "nubrauk", "panaikink", "isbraukite",
                "istrinkite", "trink", "nupirkau", "nusipirkau", "turiu", "nupirkom", "nupirkome"}
CLEAR_VERBS = {"isvalyk", "isvalykite", "isvalyti", "nuvalyk", "istustink"}
# Kaip žmonės vadina tą patį sąrašą
LIST_ALIASES = {"pirkimu": "pirkiniu", "apsipirkimo": "pirkiniu", "parduotuves": "pirkiniu", "pirkiniams": "pirkiniu",
                "maisto": "pirkiniu", "produktu": "pirkiniu", "pirkinio": "pirkiniu", "pirkinys": "pirkiniu",
                "darbo": "darbu", "daryti": "darbu", "uzduociu": "darbu"}
NOT_LIST_NAME = {"i", "is", "mano", "kas", "ka", "kokie", "kokius", "musu", "sita", "ta", "si", "tas", "sis",
                 "visa", "visus", "nauja", "naujas", "kiek", "yra", "per", "ir", "kur", "koks", "kokia", "kokiame",
                 "kuris"} | CREATE_VERBS | ADD_VERBS | REMOVE_VERBS | CLEAR_VERBS | READ_VERBS
ITEM_SKIP = {"i", "is", "ir", "kad", "jog", "dar", "taip", "pat", "dabar", "man", "mums", "kelis", "kelias"}


def _toks(text: str) -> list[tuple[str, str]]:
    """Kaip lt.tokens, bet kablelis tampa atskiru „ir“, kad „sūrį, kiaušinius ir obuolius“ būtų trys dalykai."""
    return tokens(text.replace(",", " ir ").replace(";", " ir "))


def _stem_match(a: str, b: str) -> bool:
    """„pieną“ ~ „pienas“ ~ „pieno“: bendra pradžia be galūnės."""
    if a == b:
        return True
    n = min(len(a), len(b))
    if n < 3:
        return False
    common = 0
    while common < n and a[common] == b[common]:
        common += 1
    return common >= max(3, max(len(a), len(b)) - 3, n - 2)


def _words(text: str) -> list[str]:
    return [p for _, p in tokens(text) if p not in ITEM_SKIP]


def _item_matches(query: str, item: str) -> bool:
    q, words = _words(query), _words(item)
    return bool(q) and all(any(_stem_match(w, iw) for iw in words) for w in q)


def _clean(text: str) -> str:
    text = " ".join(str(text).split()).strip(" ,.;")
    if not text:
        raise ToolError("Nepasakei, ką užrašyti.")
    return text[:MAX_TEXT]


def _key(name: str) -> str:
    p = plain(name.split()[0] if name.split() else "") or plain(DEFAULT_LIST)
    return LIST_ALIASES.get(p, p)


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " ir " + items[-1]


@dataclass
class Note:
    id: int
    text: str
    created: str


@dataclass
class NoteList:
    name: str  # kaip sakoma: „pirkinių“ (sąrašas)
    items: list[dict] = field(default_factory=list)  # {"text": ..., "done": bool}

    @property
    def open_items(self) -> list[str]:
        return [i["text"] for i in self.items if not i.get("done")]


class Notes:
    def __init__(self, path: Path, now: Callable[[], datetime] | None = None):
        self.path = path
        self.now = now or (lambda: datetime.now().astimezone())
        self._lock = threading.RLock()
        self.notes: list[Note] = []
        self.lists: dict[str, NoteList] = {}
        self.version = 0
        # Užrašas su data: grąžina klausimą „Priminti rytoj 9:00?“ arba "" (nustato serveris, žr. initiative.py)
        self.offer_reminder: Callable[[Note], str] | None = None
        self._load()

    # ---- failas ----
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for raw in data.get("notes", []):
            try:
                self.notes.append(Note(int(raw["id"]), str(raw["text"]), str(raw.get("created", ""))))
            except (KeyError, TypeError, ValueError):
                continue
        for raw in data.get("lists", []):
            if isinstance(raw, dict) and raw.get("name"):
                items = [{"text": str(i["text"]), "done": bool(i.get("done"))}
                         for i in raw.get("items", []) if isinstance(i, dict) and i.get("text")]
                self.lists[_key(str(raw["name"]))] = NoteList(str(raw["name"]), items)
        self.version = int(data.get("version", 0) or 0)

    def _save(self) -> None:
        self.version += 1
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state(), ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def state(self) -> dict:
        with self._lock:
            return {
                "version": self.version,
                "notes": [asdict(n) for n in self.notes],
                "lists": [{"name": lst.name, "items": [dict(i) for i in lst.items]} for lst in self.lists.values()],
            }

    # ---- užrašai ----
    def add_note(self, text: str) -> str:
        text = _clean(text)
        text = text[0].upper() + text[1:]
        with self._lock:
            nid = max((n.id for n in self.notes), default=0) + 1
            self.notes.append(Note(nid, text, self.now().isoformat(timespec="seconds")))
            self.notes = self.notes[-MAX_NOTES:]
            self._save()
        return "Užsirašiau."

    def add_and_offer(self, text: str) -> str:
        """Užrašas pokalbyje (balsu ar per Claude): jei jame yra data, iškart pasiūlomas priminimas."""
        with self._lock:
            reply = self.add_note(text)
            note = self.notes[-1]
        if self.offer_reminder is None:
            return reply
        try:
            question = self.offer_reminder(note)
        except Exception:  # užrašas jau išsaugotas – pasiūlymo klaida neturi jo sugadinti
            log.exception("Priminimo iš užrašo klaida")
            question = ""
        return f"{reply} {question}".strip()

    def read_notes(self, query: str = "") -> str:
        with self._lock:
            notes = list(self.notes)
        if query.strip():
            notes = [n for n in notes if _item_matches(query, n.text)]
            if not notes:
                return "Tokio užrašo neradau."
        if not notes:
            return "Užrašų nėra."
        recent = list(reversed(notes))[:5]
        n = len(notes)
        head = f"Turi {n} {plural(n, 'užrašą', 'užrašus', 'užrašų')}"
        if n > len(recent):
            head += f", paskutiniai {len(recent)}"
        return head + ": " + "; ".join(x.text.rstrip(".") for x in recent) + "."

    def delete_note(self, which: str) -> str:
        which = (which or "").strip()
        with self._lock:
            if not self.notes:
                return "Užrašų ir taip nėra."
            p = plain(which)
            if p in ("all", "visus", "visi", "viska"):
                n = len(self.notes)
                self.notes = []
                self._save()
                return f"Ištryniau visus užrašus ({n})."
            if p in ("", "last", "paskutini", "paskutinis"):
                target = self.notes[-1]
            else:
                found = [n for n in self.notes if _item_matches(which, n.text)]
                if not found:
                    return "Tokio užrašo neradau."
                target = found[-1]
            self.notes = [n for n in self.notes if n.id != target.id]
            self._save()
        return f"Ištryniau užrašą „{target.text.rstrip('.')}“."

    # ---- sąrašai ----
    def _get(self, name: str, create: bool = False) -> NoteList | None:
        key = _key(name or DEFAULT_LIST)
        lst = self.lists.get(key)
        if lst is None and create:
            if len(self.lists) >= MAX_LISTS:
                raise ToolError("Per daug sąrašų, ištrink kurį nors.")
            display = (name or DEFAULT_LIST).strip().lower()
            if key == "pirkiniu":
                display = DEFAULT_LIST
            lst = self.lists[key] = NoteList(display)
        return lst

    def create_list(self, name: str) -> str:
        with self._lock:
            existed = self._get(name) is not None
            lst = self._get(name, create=True)
            if not existed:
                self._save()
        return f"{lst.name.capitalize()} sąrašas jau yra." if existed else f"Sukūriau {lst.name} sąrašą."

    def add_items(self, name: str, items: list[str]) -> str:
        items = [_clean(i) for i in items if str(i).strip()]
        if not items:
            raise ToolError("Nepasakei, ką įrašyti į sąrašą.")
        with self._lock:
            lst = self._get(name, create=True)
            added = []
            for text in items:
                same = next((i for i in lst.items if plain(i["text"]) == plain(text)), None)
                if same is not None:
                    same["done"] = False
                    continue
                if len(lst.items) >= MAX_ITEMS:
                    raise ToolError("Sąrašas per ilgas.")
                lst.items.append({"text": text, "done": False})
                added.append(text)
            self._save()
        if not added:
            return f"Tai jau yra {lst.name} sąraše."
        return f"Įrašiau į {lst.name} sąrašą: {_join(added)}."

    def show_list(self, name: str = "") -> str:
        with self._lock:
            if not name.strip():
                if not self.lists:
                    return "Sąrašų dar nėra. Sakyk, pavyzdžiui, „sukurk pirkinių sąrašą“."
                parts = [f"{lst.name} ({len(lst.open_items)})" for lst in self.lists.values()]
                return "Tavo sąrašai: " + ", ".join(parts) + "."
            lst = self._get(name)
            if lst is None:
                return f"{name.strip().capitalize()} sąrašo nėra."
            items = lst.open_items
        if not items:
            return f"{lst.name.capitalize()} sąrašas tuščias."
        return f"{lst.name.capitalize()} sąraše: {_join(items)}."

    def remove_items(self, name: str, items: list[str]) -> str:
        queries = [q for q in (str(i).strip() for i in items) if q]
        if not queries:
            raise ToolError("Nepasakei, ką išbraukti.")
        with self._lock:
            lst = self._get(name)
            if lst is None:
                return f"{(name or DEFAULT_LIST).strip().capitalize()} sąrašo nėra."
            removed, missing = [], []
            for q in queries:
                hit = next((i for i in lst.items if _item_matches(q, i["text"])), None)
                if hit is None:
                    missing.append(q)
                    continue
                lst.items.remove(hit)
                removed.append(hit["text"])
            if removed:
                self._save()
        if not removed:
            return f"{lst.name.capitalize()} sąraše to neradau."
        out = f"Išbraukiau: {_join(removed)}."
        if missing:
            out += f" Neradau: {_join(missing)}."
        return out

    def clear_list(self, name: str) -> str:
        with self._lock:
            lst = self._get(name)
            if lst is None:
                return f"{(name or DEFAULT_LIST).strip().capitalize()} sąrašo nėra."
            lst.items = []
            self._save()
        return f"Išvaliau {lst.name} sąrašą."

    # ---- telefonas: pakeitimai iš programėlės ----
    def apply(self, ops: list[dict]) -> dict:
        """Telefono pakeitimai (ir tie, kurie susikaupė be ryšio). Netinkami praleidžiami, kad sinchronizacija nestrigtų."""
        with self._lock:
            for op in ops[:200]:
                if not isinstance(op, dict):
                    continue
                try:
                    self._apply_one(op)
                except (ToolError, KeyError, TypeError, ValueError):
                    continue
            return self.state()

    def _apply_one(self, op: dict) -> None:
        kind = op.get("op")
        if kind == "note_add":
            self.add_note(str(op["text"]))
        elif kind == "note_delete":
            nid = int(op["id"])
            if any(n.id == nid for n in self.notes):
                self.notes = [n for n in self.notes if n.id != nid]
                self._save()
        elif kind == "list_create":
            self.create_list(str(op["list"]))
        elif kind == "list_add":
            self.add_items(str(op.get("list", "")), [str(i) for i in op["items"]])
        elif kind == "list_check":
            lst = self._get(str(op.get("list", "")))
            hit = lst and next((i for i in lst.items if i["text"] == str(op["text"])), None)
            if hit:
                hit["done"] = bool(op.get("done", True))
                self._save()
        elif kind == "list_remove":
            lst = self._get(str(op.get("list", "")))
            texts = {str(t) for t in op["items"]}
            if lst and any(i["text"] in texts for i in lst.items):
                lst.items = [i for i in lst.items if i["text"] not in texts]
                self._save()
        elif kind == "list_clear_done":
            lst = self._get(str(op.get("list", "")))
            if lst and any(i.get("done") for i in lst.items):
                lst.items = [i for i in lst.items if not i.get("done")]
                self._save()
        elif kind == "list_delete":
            key = _key(str(op["list"]))
            if key in self.lists:
                del self.lists[key]
                self._save()

    # ---- Claude įrankiai ----
    def tools(self) -> list[Tool]:
        items_schema = {"type": "array", "items": {"type": "string"}}
        return [
            tool("note_add", "Užsirašo užrašą (pastabą) vartotojui. Užrašai matomi ir telefone.",
                 {"text": {"type": "string"}}, lambda a: self.add_and_offer(str(a.get("text", "")))),
            tool("notes_read", "Perskaito užrašus: query – žodžiai, pagal kuriuos ieškoti, arba \"\" – paskutiniai.",
                 {"query": {"type": "string"}}, lambda a: self.read_notes(str(a.get("query", "")))),
            tool("note_delete", "Ištrina užrašą: which = \"last\", \"all\" arba žodžiai iš užrašo.",
                 {"which": {"type": "string"}}, lambda a: self.delete_note(str(a.get("which", "")))),
            tool("list_create", "Sukuria tuščią sąrašą (list – pavadinimas kilmininku, pvz. \"pirkinių\").",
                 {"list": {"type": "string"}}, lambda a: self.create_list(str(a.get("list", "")))),
            tool("list_add",
                 "Įrašo dalykus į sąrašą (sukuria jį, jei nėra). list – sąrašo pavadinimas kilmininku, "
                 "pvz. \"pirkinių\", \"darbų\", \"filmų\". Sąrašai matomi ir telefone.",
                 {"list": {"type": "string"}, "items": items_schema},
                 lambda a: self.add_items(str(a.get("list", "")), list(a.get("items") or []))),
            tool("list_show", "Ką turi sąrašas (list, pvz. \"pirkinių\"); \"\" – visų sąrašų apžvalga.",
                 {"list": {"type": "string"}}, lambda a: self.show_list(str(a.get("list", "")))),
            tool("list_remove", "Išbraukia dalykus iš sąrašo (nupirkta, padaryta).",
                 {"list": {"type": "string"}, "items": items_schema},
                 lambda a: self.remove_items(str(a.get("list", "")), list(a.get("items") or []))),
            tool("list_clear", "Išvalo visą sąrašą.", {"list": {"type": "string"}},
                 lambda a: self.clear_list(str(a.get("list", "")))),
        ]

    def context(self) -> str:
        return ("Užrašams naudok note_add, notes_read, note_delete; sąrašams (pirkinių ir kt.) – list_add, list_show, "
                "list_remove, list_clear. Tai ne atmintis apie vartotoją (remember). Datą užraše rašyk aiškiai "
                "(„gruodžio 23 d. 19:00“). Jei note_add atsakymas baigiasi klausimu „Priminti ...?“, užduok jį "
                "vartotojui tais pačiais žodžiais; po „taip“ priminimas nustatomas be tavęs.")

    # ---- greitos komandos be AI ----
    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        toks = [t for t in _toks(text) if t[1] not in FILLER]
        while toks and toks[0][1] == "ir":  # „Jarvis, ...“: kablelis po vardo
            toks = toks[1:]
        if not toks or len(toks) > 25:
            return None
        words = [p for _, p in toks]

        at = next((i for i, w in enumerate(words) if w.startswith("saras")), None)
        if at is not None:
            return self._match_list(toks, words, at)

        # „reikia nupirkti pieno“, „ką reikia nupirkti“, „nupirkau pieną“
        if words[:2] in (["reikia", "nupirkti"], ["reiks", "nupirkti"], ["nupirkti", "reikia"]) or \
                words[:3] in (["reikes", "nupirkti"],):
            rest = toks[2:]
            if rest:
                return "list_add", {"list": DEFAULT_LIST, "items": self._split_items(rest)}
            return "list_show", {"list": DEFAULT_LIST}
        if words in (["ka", "reikia", "nupirkti"], ["ka", "nupirkti"], ["ka", "pirkti"], ["ka", "turiu", "nupirkti"]):
            return "list_show", {"list": DEFAULT_LIST}
        if words[0] in ("nupirkau", "nusipirkau", "nupirkom", "nupirkome") and len(words) >= 2:
            return "list_remove", {"list": DEFAULT_LIST, "items": self._split_items(toks[1:])}

        has_notes = any(w.startswith(("uzras", "pastab")) for w in words)
        # Užrašai: „ištrink paskutinį užrašą“, „kokie mano užrašai“
        if has_notes and words[0] in DELETE_VERBS:
            rest = [w for w in words[1:] if not w.startswith("uzras")]
            if any(w in ("visus", "visi", "viska") for w in rest):
                return "note_delete", {"which": "all"}
            if not rest or rest[0].startswith("paskutin"):
                return "note_delete", {"which": "last"}
            query = [o for o, p in toks[1:] if not p.startswith("uzras") and p not in ("apie", "kur", "su")]
            return "note_delete", {"which": " ".join(query)}
        if has_notes and (words[0] in READ_VERBS or len(words) <= 2) and len(words) <= 6 \
                and words[0] not in NOTE_INTO:
            about = next((i for i, (_, p) in enumerate(toks) if p == "apie"), len(toks))
            return "notes_read", {"query": " ".join(o for o, _ in toks[about + 1:])}
        if words in (["ka", "uzsirasiau"], ["ka", "esu", "uzsirases"], ["ka", "esu", "uzsirasiusi"],
                     ["ka", "uzsirasei"]):
            return "notes_read", {"query": ""}

        # „užsirašyk, kad rytoj skambinti Tomui“, „įrašyk į užrašus ...“ (kableliai čia ne sąrašo skyrikliai)
        toks = [t for t in tokens(text) if t[1] not in FILLER]
        if words[0] in NOTE_VERBS and len(words) >= 2:
            rest = toks[1:]
            while rest and rest[0][1] in ("kad", "jog", "man", "sau"):
                rest = rest[1:]
            if rest:
                return "note_add", {"text": " ".join(o for o, _ in rest)}
        if words[0] in NOTE_INTO and has_notes and len(words) >= 4:
            rest = [o for o, p in toks[1:] if p not in ("i",) and not p.startswith("uzras")]
            if rest:
                return "note_add", {"text": " ".join(rest)}
        return None

    def _split_items(self, toks: list[tuple[str, str]]) -> list[str]:
        items, cur = [], []
        for orig, p in toks:
            if p == "ir":
                if cur:
                    items.append(" ".join(cur))
                cur = []
                continue
            if p in ("dar", "kad", "jog", "taip", "pat") and not cur:
                continue
            cur.append(orig)
        if cur:
            items.append(" ".join(cur))
        return [i.strip(" ,.") for i in items if i.strip(" ,.")]

    def _match_list(self, toks, words, at) -> tuple[str, dict[str, Any]] | None:
        name_idx = at - 1 if at > 0 and words[at - 1] not in NOT_LIST_NAME else None
        if name_idx is None and at + 1 < len(words) and words[at + 1] not in NOT_LIST_NAME | ITEM_SKIP \
                and words[at + 1].endswith(("u", "iu")) and len(words) == at + 2:
            name_idx = at + 1  # „sąrašas pirkinių“
        name = toks[name_idx][0].lower() if name_idx is not None else ""
        plural_lists = words[at] in ("sarasai", "sarasus", "sarasu")
        rest = [(o, p) for i, (o, p) in enumerate(toks) if i not in (at, name_idx)]
        verb = next((p for _, p in rest[:2] if p in CREATE_VERBS | ADD_VERBS | REMOVE_VERBS | CLEAR_VERBS), None)
        body = [(o, p) for o, p in rest if p != verb and p not in FILLER | {"i", "is", "mano", "musu", "sita", "si"}]

        if verb is None:
            if not name and plural_lists:
                return "list_show", {"list": ""}
            if name or len(words) <= 3:
                return "list_show", {"list": name or (DEFAULT_LIST if not self.lists or len(self.lists) == 1
                                                      and _key(DEFAULT_LIST) in self.lists else "")}
            return None
        name = name or DEFAULT_LIST
        if verb in CREATE_VERBS:
            if body:
                return "list_add", {"list": name, "items": self._split_items(body)}
            return "list_create", {"list": name}
        if verb in CLEAR_VERBS:
            return "list_clear", {"list": name}
        if verb in REMOVE_VERBS:
            if not body or all(p in ("visa", "visus", "viska") for _, p in body):
                return "list_clear", {"list": name}
            return "list_remove", {"list": name, "items": self._split_items(body)}
        if not body:
            return "list_show", {"list": name}
        return "list_add", {"list": name, "items": self._split_items(body)}
