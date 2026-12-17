"""Google kalendorius ir Gmail: „kas šiandien kalendoriuje“, „ar gavau naujų laiškų“, priminimai prieš susitikimus.

Viskas nemokama ir be Google Cloud projekto:
- **Kalendorius** skaitomas per slaptą iCal adresą (Google Calendar → Nustatymai → kalendorius →
  „Slaptas adresas iCal formatu“). Tik skaitymas.
- **Gmail** skaitomas per IMAP su programos slaptažodžiu (Google paskyra → Sauga → Programų slaptažodžiai).
  Aplankas atidaromas tik skaitymui, todėl Jarvis laiškų nepažymi perskaitytais ir nieko nesiunčia.

Abu nustatomi .env faile (JARVIS_CALENDAR_ICS, JARVIS_GMAIL_ADDRESS, JARVIS_GMAIL_APP_PASSWORD).
"""

from __future__ import annotations

import email
import imaplib
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta
from email.header import decode_header, make_header
from email.utils import parseaddr
from typing import Any, Callable

import httpx

from .lt import WEEKDAYS, clock, duration_after, plain, plural
from .tools.base import Tool, ToolError, tool

log = logging.getLogger("jarvis")

CALENDAR_SETUP = ("Kalendorius neprijungtas. Į .env failą įrašykite JARVIS_CALENDAR_ICS: slaptą iCal adresą "
                  "iš Google kalendoriaus nustatymų.")
GMAIL_SETUP = ("Gmail neprijungtas. Į .env failą įrašykite JARVIS_GMAIL_ADDRESS ir JARVIS_GMAIL_APP_PASSWORD "
               "(programos slaptažodį iš Google paskyros).")
CALENDAR_CACHE_S = 5 * 60
MAX_SPOKEN = 6
IMPORTANT_CHECK_MIN = 5  # kas kiek minučių ieškoti svarbių laiškų, kai JARVIS_GMAIL_CHECK nenustatytas

DAY_NAMES = {"today": "Šiandien", "tomorrow": "Rytoj", "day_after": "Poryt"}


@dataclass(frozen=True)
class Event:
    start: datetime
    end: datetime
    title: str
    all_day: bool = False
    location: str = ""

    @property
    def key(self) -> str:
        return f"{self.start.isoformat()}|{self.title}"


def _http_text(url: str) -> str:
    r = httpx.get(url, timeout=15, follow_redirects=True)
    r.raise_for_status()
    return r.text


def _as_local(value: date | datetime, tz) -> tuple[datetime, bool]:
    """iCal DTSTART -> (vietos laikas, ar visos dienos įvykis)."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=tz), False
        return value.astimezone(tz), False
    return datetime.combine(value, dtime(0), tzinfo=tz), True


class Calendar:
    """Google (ar bet kuris kitas) kalendorius per slaptą iCal adresą. Keli adresai – per kablelį."""

    def __init__(
        self,
        urls: list[str],
        now: Callable[[], datetime] | None = None,
        fetch: Callable[[str], str] | None = None,
        clock_s: Callable[[], float] = time.monotonic,
    ):
        self.urls = [u.strip() for u in urls if u.strip()]
        self.now = now or (lambda: datetime.now().astimezone())
        self.fetch = fetch or _http_text
        self.clock_s = clock_s
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, Any]] = {}

    @property
    def configured(self) -> bool:
        return bool(self.urls)

    def _calendars(self) -> list:
        import icalendar

        out = []
        for url in self.urls:
            with self._lock:
                cached = self._cache.get(url)
            if cached and self.clock_s() - cached[0] < CALENDAR_CACHE_S:
                out.append(cached[1])
                continue
            try:
                cal = icalendar.Calendar.from_ical(self.fetch(url))
            except Exception as exc:  # tinklas ar sugadintas failas: naudojame seną kopiją, jei ji yra
                log.warning("Kalendoriaus klaida: %s", exc)
                if cached:
                    out.append(cached[1])
                    continue
                raise ToolError("Nepavyko gauti kalendoriaus. Ar yra internetas ir ar teisingas iCal adresas?") from exc
            with self._lock:
                self._cache[url] = (self.clock_s(), cal)
            out.append(cal)
        return out

    def events(self, start: datetime, end: datetime) -> list[Event]:
        if not self.configured:
            raise ToolError(CALENDAR_SETUP)
        import recurring_ical_events

        tz = start.tzinfo
        found: dict[str, Event] = {}
        for cal in self._calendars():
            for comp in recurring_ical_events.of(cal).between(start, end):
                if str(comp.get("STATUS", "")).upper() == "CANCELLED" or comp.get("DTSTART") is None:
                    continue
                s, all_day = _as_local(comp.get("DTSTART").dt, tz)
                e_raw = comp.get("DTEND")
                e = _as_local(e_raw.dt, tz)[0] if e_raw is not None else s + (timedelta(days=1) if all_day else timedelta(0))
                if (e <= start and s < start) or s >= end:
                    continue
                title = " ".join(str(comp.get("SUMMARY", "")).split()) or "Įvykis be pavadinimo"
                ev = Event(s, e, title, all_day, " ".join(str(comp.get("LOCATION", "")).split()))
                found.setdefault(ev.key, ev)
        return sorted(found.values(), key=lambda ev: (not ev.all_day, ev.start))

    # ---- tekstai balsu ----
    def day_text(self, day: str = "today") -> str:
        now = self.now()
        if day == "next":
            return self.next_text()
        if day == "week":
            return self.week_text()
        offset = {"today": 0, "tomorrow": 1, "day_after": 2}.get(day, 0)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=offset)
        events = self.events(start, start + timedelta(days=1))
        name = DAY_NAMES.get(day, "Šiandien")
        if not events:
            return f"{name} kalendoriuje nieko nėra."
        if day == "today":
            left = [ev for ev in events if ev.all_day or ev.end > now]
            if not left:
                return "Šiandien kalendoriuje daugiau nieko nėra."
            if len(left) < len(events):
                return f"Šiandien dar {_count(len(left))}: {_list(left)}."
        return f"{name} kalendoriuje {_count(len(events))}: {_list(events)}."

    def week_text(self) -> str:
        now = self.now()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        events = [ev for ev in self.events(start, start + timedelta(days=7)) if ev.all_day or ev.end > now]
        if not events:
            return "Per artimiausią savaitę kalendoriuje nieko nėra."
        parts = []
        for ev in sorted(events, key=lambda ev: ev.start)[:MAX_SPOKEN]:
            days = (ev.start.date() - now.date()).days
            when = "šiandien" if days <= 0 else "rytoj" if days == 1 else _weekday_acc(ev.start)
            parts.append(f"{when} {_when(ev)} {ev.title}")
        more = f" ir dar {len(events) - MAX_SPOKEN}" if len(events) > MAX_SPOKEN else ""
        return f"Per savaitę {_count(len(events))}: " + "; ".join(parts) + more + "."

    def next_text(self) -> str:
        now = self.now()
        events = [ev for ev in self.events(now, now + timedelta(days=30)) if not ev.all_day and ev.start > now]
        if not events:
            return "Artimiausią mėnesį kalendoriuje susitikimų nėra."
        ev = min(events, key=lambda ev: ev.start)
        days = (ev.start.date() - now.date()).days
        if ev.start - now < timedelta(hours=2):
            when = duration_after((ev.start - now).total_seconds())
        elif days == 0:
            when = f"šiandien {clock(ev.start)}"
        elif days == 1:
            when = f"rytoj {clock(ev.start)}"
        else:
            when = f"{_weekday_acc(ev.start)} {clock(ev.start)}"
        where = f", {ev.location}" if ev.location else ""
        return f"Kitas įvykis {when}: {ev.title}{where}."

    def today_short(self) -> str:
        """Rytinei santraukai: trumpai, kas šiandien kalendoriuje (tuščia, jei nieko)."""
        now = self.now()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        events = [ev for ev in self.events(start, start + timedelta(days=1)) if ev.all_day or ev.end > now]
        return f"Kalendoriuje šiandien {_count(len(events))}: {_list(events)}." if events else ""

    def starting_soon(self, minutes: int) -> list[Event]:
        now = self.now()
        return [ev for ev in self.events(now, now + timedelta(minutes=minutes, seconds=30))
                if not ev.all_day and now < ev.start <= now + timedelta(minutes=minutes, seconds=30)]


def _weekday_acc(dt: datetime) -> str:
    """„pirmadienis“ -> „pirmadienį“ (kada?)."""
    return WEEKDAYS[dt.weekday()][:-2] + "į"


def _count(n: int) -> str:
    return f"{n} {plural(n, 'įvykis', 'įvykiai', 'įvykių')}"


def _when(ev: Event) -> str:
    return "visą dieną" if ev.all_day else clock(ev.start)


def _list(events: list[Event]) -> str:
    parts = [f"{_when(ev)} {ev.title}" for ev in events[:MAX_SPOKEN]]
    more = f" ir dar {len(events) - MAX_SPOKEN}" if len(events) > MAX_SPOKEN else ""
    return "; ".join(parts) + more


# ---------------- Gmail ----------------

@dataclass(frozen=True)
class Mail:
    uid: int
    sender: str
    subject: str
    body: str = ""


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return " ".join(str(make_header(decode_header(value))).split())
    except Exception:
        return " ".join(value.split())


def _sender(value: str | None) -> str:
    name, addr = parseaddr(_decode(value))
    name = name.strip(' "\'')
    return name or addr.split("@")[0] or "nežinomo siuntėjo"


def _plain_body(msg: email.message.Message, limit: int = 1500) -> str:
    """Laiško tekstas be HTML (pirmi limit simbolių)."""
    part = None
    if msg.is_multipart():
        for p in msg.walk():
            if p.get_content_type() == "text/plain" and "attachment" not in str(p.get("Content-Disposition", "")):
                part = p
                break
        if part is None:
            part = next((p for p in msg.walk() if p.get_content_type() == "text/html"), None)
    else:
        part = msg
    if part is None:
        return ""
    raw = part.get_payload(decode=True) or b""
    text = raw.decode(part.get_content_charset() or "utf-8", errors="replace")
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"&nbsp;?", " ", text)
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith(">")]  # be cituojamo atsakymo
    return " ".join(" ".join(lines).split())[:limit]


class Gmail:
    """Neperskaityti Gmail laiškai per IMAP (tik skaitymas, laiškai nepažymimi perskaitytais)."""

    def __init__(self, address: str, app_password: str, primary_only: bool = True, connect=None):
        self.address = address.strip()
        self.password = app_password.replace(" ", "").strip()
        self.primary_only = primary_only
        self.connect = connect or (lambda: imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=20))
        self._lock = threading.Lock()
        self.last_seen_uid: int | None = None

    @property
    def configured(self) -> bool:
        return bool(self.address and self.password)

    def _session(self):
        if not self.configured:
            raise ToolError(GMAIL_SETUP)
        try:
            imap = self.connect()
            imap.login(self.address, self.password)
        except imaplib.IMAP4.error as exc:
            raise ToolError("Gmail neprisijungė: patikrinkite adresą ir programos slaptažodį .env faile.") from exc
        except OSError as exc:
            raise ToolError("Nepavyko pasiekti Gmail. Ar yra internetas?") from exc
        imap.select("INBOX", readonly=True)
        return imap

    def _unread_uids(self, imap) -> list[int]:
        if self.primary_only:
            # Gmail paieška: tik „Pagrindiniai“, be reklamų ir socialinių tinklų
            status, data = imap.uid("SEARCH", "X-GM-RAW", '"is:unread category:primary"')
        else:
            status, data = imap.uid("SEARCH", None, "UNSEEN")
        if status != "OK":
            raise ToolError("Gmail paieška nepavyko.")
        return sorted(int(x) for x in (data[0] or b"").split())

    def _fetch(self, imap, uid: int, body: bool = False) -> Mail:
        what = "(BODY.PEEK[])" if body else "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])"
        status, data = imap.uid("FETCH", str(uid), what)
        raw = next((part[1] for part in data or [] if isinstance(part, tuple)), b"")
        msg = email.message_from_bytes(raw)
        subject = _decode(msg.get("Subject")) or "be temos"
        return Mail(uid, _sender(msg.get("From")), subject, _plain_body(msg) if body else "")

    def unread(self, limit: int = 5) -> tuple[int, list[Mail]]:
        with self._lock:
            imap = self._session()
            try:
                uids = self._unread_uids(imap)
                return len(uids), [self._fetch(imap, u) for u in reversed(uids[-limit:])] if limit > 0 else []
            finally:
                _logout(imap)

    def unread_text(self) -> str:
        count, mails = self.unread(5)
        if count == 0:
            return "Naujų laiškų nėra."
        n = plural(count, "neperskaitytą laišką", "neperskaitytus laiškus", "neperskaitytų laiškų")
        head = f"Turite {count} {n}."
        items = "; ".join(f"nuo {m.sender}: {m.subject}" for m in mails[:3])
        return f"{head} Naujausi: {items}." if count > 1 else f"{head} Nuo {mails[0].sender}: {mails[0].subject}."

    def read(self, which: int = 1) -> str:
        """which = 1 – naujausias neperskaitytas laiškas, 2 – ankstesnis ir t. t."""
        with self._lock:
            imap = self._session()
            try:
                uids = self._unread_uids(imap)
                if not uids:
                    return "Neperskaitytų laiškų nėra."
                if which < 1 or which > len(uids):
                    return f"Neperskaitytų laiškų tik {len(uids)}."
                m = self._fetch(imap, uids[-which], body=True)
            finally:
                _logout(imap)
        return f"Laiškas nuo {m.sender}, tema: {m.subject}. {m.body or 'Laiške teksto nėra.'}"

    def new_since_last(self) -> list[Mail]:
        """Nauji neperskaityti laiškai nuo paskutinio patikrinimo (pirmas patikrinimas tik įsimena)."""
        with self._lock:
            imap = self._session()
            try:
                uids = self._unread_uids(imap)
                first = self.last_seen_uid is None
                last = self.last_seen_uid or 0
                fresh = [u for u in uids if u > last]
                if uids:
                    self.last_seen_uid = max(last, uids[-1])
                elif first:
                    self.last_seen_uid = 0
                if first or not fresh:
                    return []
                return [self._fetch(imap, u) for u in fresh[-3:]]
            finally:
                _logout(imap)


def _logout(imap) -> None:
    try:
        imap.logout()
    except Exception:
        pass


# ---------------- Kartu: įrankiai, greitos komandos, priminimai ----------------

CAL_WORDS = ("kalendor", "susitikim", "tvarkarast", "planai", "planu", "ivyki", "renginiai", "renginiu", "darbotvark")
MAIL_WORDS = ("laisk", "pasta", "pasto", "pastas", "gmail", "emailu", "emaila", "emailas", "meilu", "meilai", "imeil")
CREATE_VERBS = {"pridek", "sukurk", "irasyk", "itrauk", "suplanuok", "parasyk", "siusk", "issiusk", "nusiusk",
                "atsakyk", "istrink", "perkelk", "pazymek"}
READ_VERBS = {"perskaityk", "skaityk", "paskaityk", "atidaryk", "pasakyk", "ka"}
# Laiškai tikrinami tik kai sakinys tikrai klausia apie paštą („patikrink paštą“, „ar gavau laiškų“).
# Kitaip „sustabdyk jį ir grąžink į bazę“ (Whisper: „...gražiangi pastą“) atidarydavo Gmail.
MAIL_LEAD = READ_VERBS | {"patikrink", "pasitikrink", "tikrink", "ar", "kiek", "kas", "kokie", "rodyk", "parodyk",
                          "nauji", "nauju", "naujas", "neperskaityti", "neperskaitytu", "gavau"}
FILLER = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a", "tai", "man", "mano", "pone"}


class Google:
    """Kalendorius ir Gmail kartu: įrankiai Claude'ui, greitos komandos ir priminimai prieš susitikimus."""

    def __init__(
        self,
        calendar: Calendar,
        gmail: Gmail,
        announcer=None,
        remind_minutes: int = 10,
        mail_check_minutes: int = 0,
        log_actions=None,
    ):
        self.calendar = calendar
        self.gmail = gmail
        self.announcer = announcer
        self.remind_minutes = remind_minutes
        self.mail_check_minutes = mail_check_minutes
        self.log = log_actions
        self._announced: set[str] = set()
        # Svarbūs laiškai (initiative.py): laiškas -> priežastis arba None. Nustatytas – laiškai tikrinami ir kai
        # JARVIS_GMAIL_CHECK=0 (kas IMPORTANT_CHECK_MIN), bet tada pranešama tik apie svarbius.
        self.important: Callable[[Mail], str | None] | None = None
        self.important_only = False
        self._last_mail_check: float | None = None  # None – dar netikrinta
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def configured(self) -> bool:
        return self.calendar.configured or self.gmail.configured

    def context(self) -> str:
        parts = []
        if self.calendar.configured:
            parts.append("Kalendoriui naudok calendar_events (tik skaitymas: įvykių kurti ar keisti negali).")
        if self.gmail.configured:
            parts.append("Laiškams naudok gmail_unread ir read_email (tik skaitymas: laiškų siųsti negali). "
                         "Perskaitęs laišką, pasakyk jo esmę vienu dviem sakiniais.")
        return " ".join(parts)

    def tools(self) -> list[Tool]:
        return [
            tool("calendar_events",
                 "Google kalendoriaus įvykiai: today (likę šiandien), tomorrow, day_after, week (7 dienos) "
                 "arba next (artimiausias susitikimas). Grąžina tekstą, kurį galima pasakyti.",
                 {"day": {"type": "string", "enum": ["today", "tomorrow", "day_after", "week", "next"]}},
                 lambda a: self.calendar.day_text(str(a.get("day", "today")))),
            tool("gmail_unread", "Kiek neperskaitytų Gmail laiškų (Pagrindiniai) ir nuo ko naujausi.", {},
                 lambda a: self.gmail.unread_text()),
            tool("read_email",
                 "Perskaito neperskaitytą Gmail laišką (1 – naujausias, 2 – ankstesnis...). Laiškas lieka neperskaitytas.",
                 {"which": {"type": "integer", "description": "1 – naujausias neperskaitytas"}},
                 lambda a: self.gmail.read(int(a.get("which", 1) or 1))),
        ]

    def match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        words = [plain(w) for w in text.split()]
        words = [w for w in words if w and w not in FILLER]
        if not words or len(words) > 8 or words[0] in CREATE_VERBS:
            return None  # kurti, siųsti ar ilgi sakiniai – tegul sprendžia Claude
        is_cal = any(w.startswith(CAL_WORDS) for w in words)
        is_mail = any(w.startswith(MAIL_WORDS) for w in words)
        if is_mail and not is_cal and (words[0] in MAIL_LEAD or words[0].startswith(MAIL_WORDS)):
            if words[0] in READ_VERBS and any(w.startswith(("paskutin", "naujausi", "pirm")) for w in words) \
                    and not any(w.startswith("laiskus") for w in words):
                return "read_email", {"which": 1}
            return "gmail_unread", {}
        if is_cal and not is_mail:
            day = "today"
            if "rytoj" in words:
                day = "tomorrow"
            elif "poryt" in words:
                day = "day_after"
            elif any(w.startswith("savait") for w in words):
                day = "week"
            elif any(w in ("kitas", "kita", "artimiausias", "artimiausia", "sekantis", "kada") for w in words):
                day = "next"
            return "calendar_events", {"day": day}
        return None

    def morning_parts(self) -> list[str]:
        parts = []
        if self.calendar.configured:
            try:
                short = self.calendar.today_short()
                parts.append(short or "Kalendoriuje šiandien nieko nėra.")
            except ToolError:
                parts.append("Kalendoriaus gauti nepavyko.")
        if self.gmail.configured:
            try:
                count, _ = self.gmail.unread(0)
                if count:
                    n = plural(count, "neperskaitytas laiškas", "neperskaityti laiškai", "neperskaitytų laiškų")
                    parts.append(f"Pašte {count} {n}.")
            except ToolError:
                pass
        return parts

    # ---- fone: priminimai prieš susitikimus ir nauji laiškai ----
    def tick(self) -> None:
        if self.announcer is None:
            return
        if self.calendar.configured and self.remind_minutes > 0:
            for ev in self.calendar.starting_soon(self.remind_minutes):
                if ev.key in self._announced:
                    continue
                self._announced.add(ev.key)
                secs = (ev.start - self.calendar.now()).total_seconds()
                where = f", {ev.location}" if ev.location else ""
                self.announcer.add(f"{duration_after(secs).capitalize()} prasideda: {ev.title}{where}.", kind="calendar")
        every = self.mail_check_minutes or (IMPORTANT_CHECK_MIN if self.important is not None else 0)
        if self.gmail.configured and every > 0:
            only_important = self.important_only or not self.mail_check_minutes
            now = time.monotonic()
            # Ne „now - 0“: ką tik paleistame kompiuteryje time.monotonic() gali būti mažesnis už intervalą
            if self._last_mail_check is None or now - self._last_mail_check >= every * 60:
                self._last_mail_check = now
                for m in self.gmail.new_since_last():
                    why = self.important(m) if self.important is not None else None
                    if why:
                        self.announcer.add(f"Gavai svarbų laišką nuo {m.sender}: {m.subject}.", kind="important_mail")
                    elif not only_important:
                        self.announcer.add(f"Naujas laiškas nuo {m.sender}: {m.subject}.", kind="mail")

    def start(self, interval: float = 30.0) -> None:
        if self._thread is not None or not self.configured:
            return

        def run() -> None:
            while True:
                try:
                    self.tick()
                except Exception:  # tinklo klaida neturi sustabdyti gijos
                    log.exception("Google kalendoriaus ar Gmail klaida")
                if self._stop.wait(interval):
                    return

        self._thread = threading.Thread(target=run, name="jarvis-google", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
