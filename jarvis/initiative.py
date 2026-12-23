"""Iniciatyva: Jarvis pats pasiūlo ir praneša, o ne tik laukia komandų.

1. **Įpročiai.** Jarvis peržiūri komandų žurnalą (logs/actions.jsonl) ir pastebi, ką darai reguliariai tuo pačiu
   metu, pvz. darbo dienomis apie 19:30 įjungi televizorių. Kai ateina tas laikas, esi namie, o šiandien to dar
   nepadarei, jis paklausia: „Jau 19:25. Paprastai tokiu metu prašai „įjunk televizorių“. Padaryti?“
   Po „taip“ (balsu ar telefono mygtuku) veiksmą atlieka tuo pačiu įrankiu. Du „ne“ iš eilės – tą įprotį dvi
   savaites nesiūlo, „nesiūlyk to daugiau“ – nebesiūlo visai.
2. **Pomėgiai ir kalendorius.** Jei atmintyje yra pomėgis („Vakarais žiūri Žalgirio rungtynes“), o kalendoriuje
   (taip pat prenumeruotame, pvz. komandos tvarkaraštyje) yra jį atitinkantis įvykis, likus JARVIS_INTEREST_LEAD
   minučių Jarvis praneša: „Po 20 minučių prasideda Žalgiris – Rytas. Įjungti televizorių?“
3. **Gimtadieniai iš atminties.** „Mama vardu Rasa, gimtadienis gegužės 3“ -> dieną prieš ir tą dieną rytą primena.
4. **Svarbūs laiškai.** Laiškas nuo žmogaus iš atminties (šeima, draugai) ar su žodžiais „skubu“, „sąskaita“,
   „terminas“ pranešamas atskirai: „Gavai svarbų laišką nuo Rasos: ...“ (google.py, kviečia mail_importance).
5. **Užrašai su data.** „Užsirašyk, kad rytoj 18 val. susitikimas“ -> „Užsirašiau. Priminti rytoj 17:00?“
   (note_reminders.py). Telefone ar seniau įrašytiems užrašams tai pasiūloma atskiru pranešimu.

Saugikliai: siūlomi tik saugūs, lengvai atšaukiami veiksmai (televizorius, siurblys, programos, muzika,
svetainės, rutinos); niekas nevykdoma be „taip“; ne daugiau kaip MAX_PER_DAY pasiūlymų per dieną ir ne dažniau
nei kas MIN_GAP_S; nieko nesiūloma, kai telefonas sako, kad esi ne namie. „Išjunk pasiūlymus“ viską sustabdo.
Būsena saugoma data/initiative.json.
"""

from __future__ import annotations

import json
import logging
import re
import statistics
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from . import note_reminders
from .lt import clock, duration_after, plain, plural, tokens
from .memory import HABIT_STEMS, LIKE_STEMS, PERSON_STEMS, Memory
from .tools.base import Tool, tool

log = logging.getLogger("jarvis")

# Įrankiai, kurių veiksmus galima pasiūlyti pakartoti (saugu, lengva atšaukti)
OFFER_TOOLS = {"lg_tv", "vacuum", "launch_app", "open_program", "youtube_play", "spotify_search", "open_website",
               "run_routine", "game_mode"}
# Šių veiksmų įpročiais nelaikome (garsas, kanalų perjungimas, būsenos klausimai)
SKIP_ACTIONS = {"volume_up", "volume_down", "set_volume", "mute", "unmute", "channel_up", "channel_down", "play",
                "pause", "status", "list", "stop", "where", "info", "find", "battery", "list_apps", "inputs"}
NOT_ARGS = {"tool", "ok", "via", "error", "request", "time", "event", "_at"}

LOOKBACK_DAYS = 21
MIN_DAYS = 3  # bent tiek skirtingų dienų panašiu metu, kad tai būtų įprotis
MIN_SHARE = 0.35  # ir bent tokia dalis dienų, kai Jarvis apskritai buvo naudojamas
WINDOW_MIN = 60  # kiek plačiu laiko langu ieškome to paties meto (±30 min.)
OFFER_BEFORE_MIN = 5  # pasiūlyti kiek anksčiau nei įprastas laikas
OFFER_AFTER_MIN = 25  # ir dar tiek laiko po jo
DONE_BEFORE_MIN = 90  # jei jau padarei per tiek laiko iki įprasto meto – nesiūlome
MAX_PER_DAY = 4
MIN_GAP_S = 20 * 60
DECLINES_TO_SNOOZE = 2
SNOOZE_DAYS = 14
ACCEPTS_TO_SUGGEST_RULE = 3
RECOMPUTE_S = 60 * 60
NOTES_KEY = "notes"  # „nesiūlyk to daugiau“ po priminimo iš užrašo
NOTE_WAIT_S = 60  # pokalbyje įrašytam užrašui klausimas užduodamas iškart, todėl fone jo neskubame
NOTE_HOURS = (8, 22)  # fone apie užrašus klausiame tik dieną
MORNING_HOUR = 9  # gimtadienių priminimai – ne anksčiau

DAY_KIND_TEXT = {"workdays": "darbo dienomis", "weekend": "savaitgaliais", "daily": "kasdien"}
WATCH_STEMS = ("ziur", "rungtyn", "varzyb", "serial", "film", "laid", "transliac", "televiz", "krepsin", "futbol",
               "ledo", "tenis", "formul", "eurolyg", "lkl", "nba")
URGENT_STEMS = ("skub", "svarb", "urgent", "important", "saskait", "mokejim", "skola", "terminas", "termino",
                "deadline", "invoice", "isspejim", "bauda", "teism", "asap")
GENERIC_WORDS = {"mano", "jo", "jos", "yra", "is", "nuo", "ir", "su", "svarbus", "svarbu", "laiskai", "laiskus",
                 "laiskas", "vardu", "vardas", "gimtadienis", "gimtadieni", "kai", "kada", "per", "apie"}
MONTHS = ("saus", "vasar", "kov", "baland", "geguz", "birzel", "liep", "rugpj", "rugs", "spal", "lapkr", "gruod")

HABIT_PHRASES = {"kokie mano iprociai", "kokius mano iprocius zinai", "mano iprociai", "ka zinai apie mano iprocius",
                 "ka pastebejai apie mano iprocius", "kokius iprocius pastebejai", "kokie mano iprociai zinai",
                 "kokius turiu iprocius", "ka as darau kasdien"}
MUTE_PHRASES = {"nesiulyk to daugiau", "daugiau to nesiulyk", "daugiau nesiulyk", "nebesiulyk to", "nebesiulyk",
                "to daugiau nesiulyk", "nustok tai siulyti", "nesiulyk daugiau", "nebesiulyk sito", "nesiulyk sito"}
OFF_PHRASES = {"nustok siulyti", "isjunk pasiulymus", "isjunk iniciatyva", "nebesiulyk nieko", "nieko nesiulyk",
               "nereikia pasiulymu", "isjunk savo pasiulymus", "baik siulyti"}
ON_PHRASES = {"ijunk pasiulymus", "ijunk iniciatyva", "vel siulyk", "gali siulyti", "siulyk pats", "vel ijunk pasiulymus"}
LEAD = {"jarvis", "jarvi", "prasau", "gal", "gali", "nu", "ok", "o", "a", "tai", "pone"}


@dataclass
class Habit:
    key: str  # įrankis ir argumentai (JSON)
    tool: str
    args: dict[str, Any]
    phrase: str  # kaip vartotojas tai paprastai sako
    minute: int  # įprastas laikas (minutės nuo vidurnakčio)
    days: int  # kiek dienų pastebėta
    day_kind: str  # workdays | weekend | daily

    @property
    def at_text(self) -> str:
        return f"{self.minute // 60}:{self.minute % 60:02d}"

    def describe(self) -> str:
        return f"{DAY_KIND_TEXT[self.day_kind]} apie {self.at_text} prašai „{self.phrase}“"

    def fits(self, day: date) -> bool:
        if self.day_kind == "workdays":
            return day.weekday() < 5
        if self.day_kind == "weekend":
            return day.weekday() >= 5
        return True


def _local(stamp: str) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp).astimezone()
    except (TypeError, ValueError):
        return None


def action_key(entry: dict) -> tuple[str, dict] | None:
    """Įrankio kvietimas -> (raktas, argumentai) arba None, jei tai ne siūlytinas veiksmas."""
    name = entry.get("tool")
    if name not in OFFER_TOOLS or not entry.get("ok"):
        return None
    args = {k: v for k, v in entry.items() if k not in NOT_ARGS}
    if str(args.get("action", "")).lower() in SKIP_ACTIONS:
        return None
    return json.dumps({"tool": name, **args}, ensure_ascii=False, sort_keys=True), args


def clean_phrase(text: str) -> str:
    words = text.strip().strip(" .!?").split()
    while words and plain(words[0]) in LEAD:
        words = words[1:]
    out = " ".join(words).strip(" ,.!?")
    return (out[:1].lower() + out[1:]) if out else ""


def read_entries(path: Path, since: datetime) -> list[dict]:
    """Žurnalo įrašai nuo since: tik įrankių kvietimai ir automatizacijų komandos (kitų neskaitome)."""
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if '"tool_call"' not in line and '"automation_command"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                at = _local(str(entry.get("time", "")))
                if at is not None and at >= since:
                    entry["_at"] = at
                    out.append(entry)
    except OSError:
        return []
    return out


def _cluster(points: list[tuple[date, int]]) -> list[tuple[date, int]]:
    """Didžiausia grupė dienų, kai veiksmas atliktas per WINDOW_MIN tuo pačiu paros metu (pirmas kartas per dieną)."""
    best: list[tuple[date, int]] = []
    pts = sorted(points, key=lambda p: p[1])
    for i, (_, start) in enumerate(pts):
        group: dict[date, int] = {}
        for d, m in pts[i:]:
            if m - start > WINDOW_MIN:
                break
            group.setdefault(d, m)
        if len(group) > len(best):
            best = sorted(group.items())
    return best


def find_habits(entries: list[dict], today: date, lookback_days: int = LOOKBACK_DAYS) -> list[Habit]:
    """Pasikartojantys veiksmai panašiu paros metu skirtingomis dienomis."""
    start = today - timedelta(days=lookback_days)
    auto_texts: dict[str, list[datetime]] = {}
    per_request: dict[tuple[str, date], int] = {}
    calls = []
    for e in entries:
        at = e["_at"]
        if not start <= at.date() < today:
            continue
        if e.get("event") == "automation_command":
            auto_texts.setdefault(str(e.get("text", "")), []).append(at)
            continue
        req = str(e.get("request", ""))
        per_request[(req, at.date())] = per_request.get((req, at.date()), 0) + 1
        calls.append(e)
    active = {e["_at"].date() for e in calls}
    by_key: dict[str, dict] = {}
    for e in calls:
        found = action_key(e)
        if found is None:
            continue
        req = str(e.get("request", ""))
        at = e["_at"]
        if any(abs((at - t).total_seconds()) < 120 for t in auto_texts.get(req, ())):
            continue  # tai padarė automatizacija, ne žmogus
        key, args = found
        item = by_key.setdefault(key, {"tool": e["tool"], "args": args, "points": [], "phrases": []})
        item["points"].append((at.date(), at.hour * 60 + at.minute))
        phrase = clean_phrase(req)
        if phrase and per_request.get((req, at.date()), 0) == 1 and len(phrase.split()) <= 8:
            item["phrases"].append(phrase)
    habits = []
    for key, item in by_key.items():
        group = _cluster(item["points"])
        if len(group) < MIN_DAYS or not item["phrases"]:
            continue
        days = [d for d, _ in group]
        if all(d.weekday() < 5 for d in days):
            kind = "workdays"
            pool = [d for d in active if d.weekday() < 5]
        elif all(d.weekday() >= 5 for d in days):
            kind = "weekend"
            pool = [d for d in active if d.weekday() >= 5]
        else:
            kind, pool = "daily", list(active)
        if len(days) < MIN_SHARE * len(pool):
            continue
        # Dažniausia frazė, o lygiomis – trumpiausia
        phrase = min(set(item["phrases"]), key=lambda p: (-item["phrases"].count(p), len(p)))
        minute = int(statistics.median(m for _, m in group))
        habits.append(Habit(key, item["tool"], item["args"], phrase, minute, len(days), kind))
    habits.sort(key=lambda h: h.minute)
    return habits


# ---------------- atmintis: pomėgiai, žmonės, gimtadieniai ----------------

def _name_words(fact: str) -> list[str]:
    """Didžiąja raide parašyti žodžiai, kurie nėra bendri (pvz. „Žalgirio“, „Rasa“), normalizuoti."""
    out = []
    for i, (orig, p) in enumerate(tokens(fact)):
        if len(p) < 3 or not orig[:1].isupper() or p in GENERIC_WORDS:
            continue
        if p.startswith(PERSON_STEMS) or any(p.startswith(s.split()[0]) for s in HABIT_STEMS) \
                or p.startswith(LIKE_STEMS):
            continue
        out.append(p)
    return out


def _same_word(a: str, b: str) -> bool:
    """Tas pats žodis kitu linksniu: „Žalgirio“ ir „Žalgiris“, „Rasos“ ir „Rasa“."""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n >= 3 and n >= min(len(a), len(b)) - 2


def _person_names(fact: str) -> list[str]:
    """Vardai žmonių faktuose: pirmas žodis (jei ne „Mama“) ir žodžiai iškart po „brolis“, „vardu“ ir pan.
    „Brolis Tomas gyvena Kaune“ -> ["tomas"] (ne „Kaune“)."""
    toks = tokens(fact)
    out = []
    for i, (orig, p) in enumerate(toks):
        if len(p) < 3 or not orig[:1].isupper() or p in GENERIC_WORDS or p.startswith(PERSON_STEMS):
            continue
        prev = [q for _, q in toks[max(0, i - 2):i]]
        if i == 0 or any(q.startswith(PERSON_STEMS) or q in ("vardu", "vardas") for q in prev):
            out.append(p)
    return out


def matches(keywords: list[str], text: str) -> bool:
    words = [p for _, p in tokens(text) if len(p) >= 3]
    return any(_same_word(k, w) for k in keywords for w in words)


def mail_importance(memory: Memory, sender: str, subject: str) -> str | None:
    """Kodėl laiškas svarbus (siuntėjas iš atminties ar skubūs žodžiai) arba None."""
    people = [w for f in memory.facts_of("person") for w in _person_names(f)]
    people += [w for f in memory.all_facts() if "laisk" in plain(f.replace(" ", "")) for w in _name_words(f)]
    if people and matches(people, sender):
        return "person"
    if any(p.startswith(URGENT_STEMS) for _, p in tokens(subject)):
        return "urgent"
    return None


def birthday(fact: str) -> tuple[int, int] | None:
    """„Mama vardu Rasa, gimtadienis gegužės 3“ -> (5, 3)."""
    toks = [p for _, p in tokens(fact)]
    if not any(p.startswith("gimtad") or p.startswith("gimus") or p.startswith("gimes") for p in toks):
        return None
    for i, p in enumerate(toks):
        month = next((n for n, s in enumerate(MONTHS, 1) if p.startswith(s)), None)
        if month is None:
            continue
        for j in (i + 1, i - 1):
            if 0 <= j < len(toks) and toks[j].isdigit() and 1 <= int(toks[j]) <= 31:
                return month, int(toks[j])
    m = re.search(r"\b(\d{1,2})[-./](\d{1,2})\b", fact)
    if m and 1 <= int(m.group(1)) <= 12 and 1 <= int(m.group(2)) <= 31:
        return int(m.group(1)), int(m.group(2))
    return None


# ---------------- iniciatyva ----------------

class Initiative:
    def __init__(
        self,
        data_dir: Path,
        log_path: Path,
        memory: Memory,
        propose: Callable[..., Any] | None = None,
        announcer=None,
        run_tool: Callable[[str, dict], str] | None = None,
        now: Callable[[], datetime] | None = None,
        home: Callable[[], bool | None] = lambda: None,
        calendar=None,
        tv_ready: Callable[[], bool] = lambda: False,
        lead_min: int = 20,
        enabled: bool = True,
        log=None,
        notes=None,
        reminders=None,
    ):
        self.path = Path(data_dir) / "initiative.json"
        self.log_path = Path(log_path)
        self.memory = memory
        self.propose = propose  # Automations.propose
        self.announcer = announcer
        self.run_tool = run_tool
        self.now = now or (lambda: datetime.now().astimezone())
        self.home = home
        self.calendar = calendar
        self.tv_ready = tv_ready
        self.lead_min = lead_min
        self.log = log
        self.notes = notes  # užrašai ir priminimai: „Priminti rytoj 9:00?“
        self.reminders = reminders
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._habits: list[Habit] = []
        self._habits_at: datetime | None = None
        self.state: dict[str, Any] = {"enabled": enabled, "habits": {}, "offered": {}, "events": [],
                                      "birthdays": {}, "notes": [], "day": "", "count": 0, "last_at": 0.0, "last_key": ""}
        self._load()
        if not enabled:
            self.state["enabled"] = False

    # ---- saugykla ----
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            self.state.update({k: v for k, v in data.items() if k in self.state})

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            log.exception("Nepavyko išsaugoti %s", self.path)

    def _write(self, event: str, **fields) -> None:
        if self.log is not None:
            self.log.write(event, **fields)

    @property
    def enabled(self) -> bool:
        return bool(self.state.get("enabled", True))

    # ---- įpročiai ----
    def habits(self, refresh: bool = False) -> list[Habit]:
        now = self.now()
        with self._lock:
            stale = self._habits_at is None or (now - self._habits_at).total_seconds() >= RECOMPUTE_S \
                or self._habits_at.date() != now.date()
            if refresh or stale:
                since = (now - timedelta(days=LOOKBACK_DAYS + 1)).replace(hour=0, minute=0, second=0, microsecond=0)
                self._habits = find_habits(read_entries(self.log_path, since), now.date())
                self._habits_at = now
            return list(self._habits)

    def _habit_state(self, key: str) -> dict:
        return self.state["habits"].setdefault(key, {"declines": 0, "accepts": 0, "muted": False, "snooze": ""})

    def _blocked(self, key: str, today: date) -> bool:
        st = self.state["habits"].get(key) or {}
        return bool(st.get("muted")) or (st.get("snooze") or "") > today.isoformat()

    def _done_recently(self, h: Habit, now: datetime) -> bool:
        since = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=h.minute - DONE_BEFORE_MIN)
        for e in read_entries(self.log_path, since):
            found = action_key(e) if e.get("event") == "tool_call" else None
            if found is not None and found[0] == h.key:
                return True
        return False

    def _budget_ok(self, now: datetime) -> bool:
        today = now.date().isoformat()
        if self.state.get("day") != today:
            self.state["day"], self.state["count"] = today, 0
        return self.state["count"] < MAX_PER_DAY and now.timestamp() - float(self.state.get("last_at") or 0) >= MIN_GAP_S

    def _spent(self, now: datetime, key: str) -> None:
        self.state["count"] = int(self.state.get("count") or 0) + 1
        self.state["last_at"] = now.timestamp()
        self.state["last_key"] = key

    def tick_habits(self) -> str | None:
        if self.propose is None or self.run_tool is None:
            return None
        now = self.now()
        minute = now.hour * 60 + now.minute
        today = now.date()
        for h in self.habits():
            if not h.fits(today) or not h.minute - OFFER_BEFORE_MIN <= minute <= h.minute + OFFER_AFTER_MIN:
                continue
            with self._lock:
                if self.state["offered"].get(h.key) == today.isoformat() or self._blocked(h.key, today):
                    continue
                if not self._budget_ok(now):
                    return None
            if self._done_recently(h, now):
                with self._lock:
                    self.state["offered"][h.key] = today.isoformat()  # jau padarei – šiandien nebesiūlome
                    self._save()
                continue
            question = f"Jau {clock(now)}. Paprastai tokiu metu prašai „{h.phrase}“. Padaryti?"
            with self._lock:
                self.state["offered"][h.key] = today.isoformat()
                self.state["offered"] = {k: v for k, v in self.state["offered"].items()
                                         if v >= (today - timedelta(days=2)).isoformat()}
                self._spent(now, h.key)
                self._save()
            self._write("initiative_offer", habit=h.key, question=question)
            self.propose(f"habit:{h.key}", question, lambda h=h: self._run_habit(h), kind="suggestion",
                         on_answer=lambda yes, h=h: self._answered(h, yes), command=h.phrase)
            return question
        return None

    def _run_habit(self, h: Habit) -> str:
        return self.run_tool(h.tool, dict(h.args), h.phrase)

    def _answered(self, h: Habit, yes: bool) -> str | None:
        with self._lock:
            st = self._habit_state(h.key)
            if yes:
                st["declines"] = 0
                st["accepts"] = int(st.get("accepts") or 0) + 1
                note = None
                if st["accepts"] == ACCEPTS_TO_SUGGEST_RULE:
                    note = (f"Jei nori, sakyk „{DAY_KIND_TEXT[h.day_kind]} {h.at_text} {h.phrase}“, "
                            "ir darysiu tai pats, neklausdamas.")
            else:
                st["declines"] = int(st.get("declines") or 0) + 1
                note = None
                if st["declines"] >= DECLINES_TO_SNOOZE:
                    st["declines"] = 0
                    st["snooze"] = (self.now().date() + timedelta(days=SNOOZE_DAYS)).isoformat()
                    note = "Gerai. Dvi savaites to nesiūlysiu."
            self._save()
        self._write("initiative_answer", habit=h.key, accept=yes)
        return note

    # ---- pomėgiai ir kalendorius ----
    def interests(self) -> list[tuple[str, list[str]]]:
        out = []
        for f in self.memory.facts_of("like", "habit"):
            words = _name_words(f)
            if words:
                out.append((f, words))
        return out

    def tick_interests(self) -> str | None:
        cal = self.calendar
        if cal is None or not getattr(cal, "configured", False) or self.announcer is None:
            return None
        interests = self.interests()
        if not interests:
            return None
        now = self.now()
        try:
            events = cal.starting_soon(self.lead_min)
        except Exception:
            return None
        for ev in events:
            fact = next((f for f, words in interests if matches(words, ev.title)), None)
            if fact is None:
                continue
            with self._lock:
                if ev.key in self.state["events"]:
                    continue
                self.state["events"] = (self.state["events"] + [ev.key])[-50:]
                self._save()
            secs = (ev.start - now).total_seconds()
            text = f"{duration_after(secs).capitalize()} prasideda {ev.title}."
            watch = any(p.startswith(WATCH_STEMS) for _, p in tokens(fact))
            self._write("initiative_event", title=ev.title, fact=fact)
            if watch and self.tv_ready() and self.propose is not None and self.run_tool is not None \
                    and self.home() is not False:
                question = f"{text} Įjungti televizorių?"
                self.propose(f"event:{ev.key}", question,
                             lambda: self.run_tool("lg_tv", {"action": "on"}, "įjunk televizorių"),
                             kind="suggestion", command="įjunk televizorių")
                return question
            self.announcer.add(text, kind="suggestion")
            return text
        return None

    # ---- gimtadieniai ----
    def tick_birthdays(self) -> str | None:
        if self.announcer is None:
            return None
        now = self.now()
        if now.hour < MORNING_HOUR:
            return None
        today = now.date()
        said = []
        for f in self.memory.all_facts():
            md = birthday(f)
            if md is None:
                continue
            for offset, word in ((0, "Šiandien"), (1, "Rytoj")):
                day = today + timedelta(days=offset)
                if (day.month, day.day) != md:
                    continue
                mark = f"{day.isoformat()}|{offset}|{plain(f)}"
                with self._lock:
                    if self.state["birthdays"].get(mark):
                        continue
                    self.state["birthdays"][mark] = True
                    self.state["birthdays"] = {k: v for k, v in self.state["birthdays"].items()
                                               if k[:10] >= (today - timedelta(days=3)).isoformat()}
                    self._save()
                said.append(f"{word} gimtadienis: {f.rstrip('.')}.")
        if not said:
            return None
        text = " ".join(said)
        self.announcer.add(text, kind="suggestion")
        return text

    # ---- užrašai su data ----
    @staticmethod
    def _note_key(note) -> str:
        return f"{note.id}|{note.created}"

    def _note_seen(self, note) -> None:
        with self._lock:
            keep = {self._note_key(n) for n in list(self.notes.notes)}
            self.state["notes"] = [k for k in self.state["notes"] if k in keep] + [self._note_key(note)]
            self._save()

    def offer_note(self, note, announce: bool = False) -> str:
        """Klausimas „Priminti rytoj 9:00?“, jei užraše yra data, arba "". announce – pranešti atskirai (fone)."""
        now = self.now()
        if self.propose is None or self.reminders is None or not self.enabled \
                or self._blocked(NOTES_KEY, now.date()):
            return ""
        created = _local(note.created) or now
        if note_reminders.too_early(note.text, created, now):
            return ""  # liks nepažymėtas: pasiūlysime, kai data priartės
        self._note_seen(note)
        plan = note_reminders.plan(note.text, created, now)
        if plan is None or note_reminders.already_set(plan, self.reminders.pending()):
            return ""
        question = f"Priminti {note_reminders.when_text(plan.at, now)}?"
        if announce:
            question = f"Užrašuose yra: „{note.text.rstrip('.')}“. {question}"
        with self._lock:
            if announce:
                self._spent(now, NOTES_KEY)
            else:
                self.state["last_key"] = NOTES_KEY
            self._save()
        self._write("initiative_note", note=note.text, at=plan.at.isoformat(timespec="minutes"))

        def remind() -> str:
            if note_reminders.already_set(plan, self.reminders.pending()):
                return "Toks priminimas jau yra."
            return self.reminders.confirm(self.reminders.add(plan.at, plan.message), False)

        self.propose(f"note:{note.id}", question, remind, kind="suggestion", command="priminti",
                     on_answer=lambda yes: None if yes else "Gerai, nepriminsiu.", announce=announce)
        return question

    def tick_notes(self) -> str | None:
        """Užrašai, apie kuriuos dar neklausta: iš telefono, debesies ar įrašyti anksčiau."""
        if self.notes is None:
            return None
        now = self.now()
        if not NOTE_HOURS[0] <= now.hour < NOTE_HOURS[1] or self._blocked(NOTES_KEY, now.date()):
            return None
        seen = set(self.state["notes"])
        for note in list(self.notes.notes):
            created = _local(note.created)
            if self._note_key(note) in seen or (created and (now - created).total_seconds() < NOTE_WAIT_S):
                continue
            with self._lock:
                if not self._budget_ok(now):
                    return None
            question = self.offer_note(note, announce=True)
            if question:
                return question
        return None

    # ---- fone ----
    def tick(self) -> None:
        if not self.enabled:
            return
        self.tick_birthdays()
        self.tick_interests()
        self.tick_notes()
        if self.home() is not False:
            self.tick_habits()

    def start(self, interval: float = 30.0) -> None:
        if self._thread is not None:
            return

        def run() -> None:
            while not self._stop.wait(interval):
                try:
                    self.tick()
                except Exception:
                    log.exception("Iniciatyvos klaida")

        self._thread = threading.Thread(target=run, name="jarvis-initiative", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ---- balsu ----
    def habits_text(self) -> str:
        seen = self.habits(refresh=True)
        facts = self.memory.facts_of("habit")
        parts = []
        if seen:
            items = [f"{h.describe()} ({h.days} {plural(h.days, 'diena', 'dienos', 'dienų')} per 3 savaites)"
                     for h in seen[:6]]
            parts.append("Pastebėjau: " + "; ".join(items) + ".")
        if facts:
            parts.append("Taip pat žinau: " + "; ".join(f.rstrip(".") for f in facts[-6:]) + ".")
        if not parts:
            return ("Kol kas įpročių nepastebėjau. Kai kelias dienas panašiu metu prašysi to paties, "
                    "pats pasiūlysiu. Gali ir pasakyti, pvz. „prisimink, kad vakarais žiūriu Žalgirį“.")
        if not self.enabled:
            parts.append("Pasiūlymai dabar išjungti: sakyk „įjunk pasiūlymus“.")
        return " ".join(parts)

    def mute_last(self) -> str:
        with self._lock:
            key = str(self.state.get("last_key") or "")
            if not key:
                return "Dar nieko nesiūliau."
            self._habit_state(key)["muted"] = True
            self._save()
        self._write("initiative_muted", habit=key)
        return "Gerai, to daugiau nesiūlysiu."

    def set_enabled(self, on: bool) -> str:
        with self._lock:
            self.state["enabled"] = on
            if on:
                self.state["habits"].pop(NOTES_KEY, None)  # vėl siūlome ir priminimus iš užrašų
            self._save()
        self._write("initiative_enabled", enabled=on)
        if on:
            return "Gerai, vėl pats pasiūlysiu ir pranešiu, kas aktualu."
        return "Gerai, nieko pats nebesiūlysiu. Priminimai ir automatizacijos veikia kaip anksčiau."

    def run(self, action: str) -> str:
        if action == "habits":
            return self.habits_text()
        if action == "mute_last":
            return self.mute_last()
        if action in ("on", "off"):
            return self.set_enabled(action == "on")
        return "Nežinomas veiksmas."

    def tool(self) -> Tool:
        return tool(
            "initiative",
            "Jarvio iniciatyva (pats siūlo pagal įpročius, pomėgius ir kalendorių). habits – kokius įpročius "
            "pastebėjo ir žino; mute_last – nebesiūlyti to, kas ką tik pasiūlyta; off/on – išjungti ar įjungti "
            "visus pasiūlymus.",
            {"action": {"type": "string", "enum": ["habits", "mute_last", "off", "on"]}},
            lambda a: self.run(str(a.get("action", "habits"))),
        )

    def match(self, text: str) -> tuple[str, dict] | None:
        words = [p for _, p in tokens(text) if p not in LEAD]
        phrase = " ".join(words)
        if not words or len(words) > 7:
            return None
        for options, action in ((HABIT_PHRASES, "habits"), (MUTE_PHRASES, "mute_last"), (OFF_PHRASES, "off"),
                                (ON_PHRASES, "on")):
            if phrase in options:
                return "initiative", {"action": action}
        return None

    def context(self) -> str:
        """Claude'ui: pastebėti įpročiai ir kaip būti iniciatyviam."""
        lines = [f"- {h.describe()}" for h in self.habits()[:8]]
        text = ("Būk iniciatyvus: jei iš atminties ar įpročių matai, kas vartotojui dabar aktualu, trumpai "
                "pasiūlyk (pvz. „Gal įjungti televizorių?“), bet be prašymo nieko nedaryk.")
        if lines:
            text += "\nPastebėti įpročiai (iš komandų žurnalo):\n" + "\n".join(lines)
        return text

    def snapshot(self) -> dict:
        """Telefonui ir HUD: įpročiai ir ar pasiūlymai įjungti."""
        today = self.now().date()
        return {
            "enabled": self.enabled,
            "habits": [{"key": h.key, "phrase": h.phrase, "at": h.at_text, "days": h.days, "when": h.day_kind,
                        "muted": self._blocked(h.key, today)} for h in self.habits()],
        }
