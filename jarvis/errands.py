"""Laiškų siuntimas, įvykių kūrimas kalendoriuje ir užsakymai (maistas, pirkiniai, bilietai).

Saugumas:
- **Laiškas** išsiunčiamas tik vartotojui pačiam balsu atsakius „taip“ į klausimą, kuriame Jarvis pasako gavėją,
  adresą, temą ir tekstą. Claude pats šio patvirtinimo duoti negali (griežtas patvirtinimas, tools/confirm.py).
- **Užsakymas ar pirkimas** – taip pat: prieš galutinį „Užsakyti“ ar „Apmokėti“ Claude kviečia request_purchase,
  Jarvis pasako, ką ir už kiek perkame, ir tik vartotojui pasakius „taip“ leidžia paspausti mygtuką.
  Banko kortelės duomenų ir slaptažodžių Jarvis niekada neįveda: naudojama svetainėje jau išsaugota mokėjimo priemonė.
- **Įvykis kalendoriuje** be pakviestų žmonių sukuriamas iškart (jį galima atšaukti „ištrink paskutinį įvykį“);
  su pakviestaisiais – tik po „taip“, nes jiems išsiunčiami kvietimai.

Laiškai siunčiami per Gmail SMTP tuo pačiu programos slaptažodžiu, kuriuo jie skaitomi (JARVIS_GMAIL_*).
Įvykiai kuriami per jūsų paties Google Apps Script (config/google_calendar_script.gs), be Google Cloud projekto.
Kol kas kas nors nenustatyta, Jarvis atidaro Chrome su užpildytu laišku ar įvykiu: belieka paspausti mygtuką.
"""

from __future__ import annotations

import email
import json
import logging
import re
import smtplib
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import getaddresses, make_msgid, parseaddr
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote_plus, urlencode

import httpx

from .google import Calendar, Gmail, _decode, _logout, _weekday_acc
from .lt import clock, plain


def plain_text(text: str) -> str:
    """„Apmokėjimas – Wolt“ -> „apmokejimas wolt“ (mažosios raidės, be lietuviškų ženklų, tarpai išlieka)."""
    return " ".join(p for p in (plain(w) for w in text.split()) if p)
from .tools.base import Tool, ToolError, tool
from .tools.confirm import Confirmations

log = logging.getLogger("jarvis")

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
MAX_SPOKEN_BODY = 220
GMAIL_COMPOSE = "https://mail.google.com/mail/?view=cm&fs=1&"
CALENDAR_TEMPLATE = "https://calendar.google.com/calendar/render?action=TEMPLATE&"


def _short(text: str, limit: int = MAX_SPOKEN_BODY) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def name_forms(name: str) -> list[str]:
    """Vardas bet kuriuo linksniu -> spėjami vardininkai: „Tomui“ -> tomui, tomas, tomis, tomus; „Ingridai“ -> ingrida."""
    word = plain(name)
    out = [word]
    for end, repls in (("iui", ("ius", "is")), ("ui", ("as", "is", "us")), ("ai", ("a",)), ("ei", ("e",)),
                       ("ams", ("as",)), ("o", ("as",)), ("os", ("a",)), ("a", ("as",)), ("ą", ("as", "a"))):
        if word.endswith(end) and len(word) > len(end) + 2:
            out.extend(word[: -len(end)] + r for r in repls)
            break
    return [w for i, w in enumerate(out) if w and w not in out[:i]]


def _stem(word: str) -> str:
    """Bendra vardo šaknis palyginimui: „tomas“, „tomui“, „tomo“ -> „tom“."""
    word = plain(word)
    return word[: max(3, len(word) - 2)] if len(word) > 3 else word


def _matches(name: str, display: str, address: str) -> bool:
    """Ar „Tomui“ tinka kontaktui „Tomas Petraitis <tomas.p@gmail.com>“. Kai pasakyti keli žodžiai
    („Tomui Petraičiui“), turi tikti kiekvienas."""
    said = [_stem(w) for w in name.split() if plain(w)]
    if not said:
        return False
    local = re.split(r"[._+-]", address.split("@")[0].lower())
    words = [plain(w) for w in display.split()] + [plain(w) for w in local]
    return all(any(w.startswith(s) for w in words if w) for s in said)


class Contacts:
    """Vardai ir el. pašto adresai: data/contacts.json (išmokstama po kiekvieno išsiųsto laiško)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self) -> dict[str, dict[str, str]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, name: str, address: str) -> None:
        name = " ".join(name.split()).strip()
        if not name or not EMAIL_RE.match(address):
            return
        with self._lock:
            data = self._load()
            data[plain(name.replace(" ", "_")) or address] = {"name": name, "address": address}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def find(self, name: str) -> list[tuple[str, str]]:
        return [(c["name"], c["address"]) for c in self._load().values()
                if isinstance(c, dict) and c.get("address") and _matches(name, c.get("name", ""), c["address"])]


class Mailer:
    """Laiškų rašymas ir siuntimas per Gmail. Siunčiama tik vartotojui pačiam pasakius „taip“."""

    def __init__(
        self,
        gmail: Gmail,
        contacts: Contacts,
        confirmations: Confirmations,
        open_url: Callable[[str], None],
        smtp: Callable[[], Any] | None = None,
        log_actions=None,
    ):
        self.gmail = gmail
        self.contacts = contacts
        self.confirmations = confirmations
        self.open_url = open_url
        self.smtp = smtp or (lambda: smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20))
        self.log = log_actions

    @property
    def configured(self) -> bool:
        return self.gmail.configured

    # ---- gavėjai ----
    def _gmail_lookup(self, name: str) -> list[tuple[str, str]]:
        """Ieško vardo laiškų antraštėse (gauti ir išsiųsti laiškai). Dažniausi adresai pirmi."""
        forms = [f for f in name_forms(name.split()[0]) if len(f) >= 3]
        if not forms or not self.gmail.configured:
            return []
        query = " OR ".join(f"from:{f} OR to:{f}" for f in forms[:4])
        with self.gmail._lock:
            imap = self.gmail._session()
            try:
                folder = _all_mail_folder(imap)
                if folder:
                    imap.select(folder, readonly=True)
                status, data = imap.uid("SEARCH", "X-GM-RAW", f'"{query}"')
                uids = (data[0] or b"").split() if status == "OK" and data else []
                seen: Counter = Counter()
                names: dict[str, str] = {}
                for uid in uids[-30:]:
                    st, parts = imap.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (FROM TO CC)])")
                    raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), b"")
                    msg = email.message_from_bytes(raw)
                    fields = [_decode(v) for k in ("From", "To", "Cc") for v in msg.get_all(k, [])]
                    for disp, addr in getaddresses(fields):
                        addr = addr.strip().lower()
                        if addr == self.gmail.address.lower() or not EMAIL_RE.match(addr):
                            continue
                        if _matches(name, disp, addr):
                            seen[addr] += 1
                            if disp.strip(' "\'') and addr not in names:
                                names[addr] = disp.strip(' "\'')
            finally:
                _logout(imap)
        return [(names.get(a, a.split("@")[0]), a) for a, _ in seen.most_common(5)]

    def resolve(self, to: str) -> tuple[str, str]:
        """Gavėjas (adresas arba vardas) -> (kaip vadinti, adresas). Neaišku – ToolError su klausimu."""
        to = " ".join(to.split()).strip(" ,.")
        if not to:
            raise ToolError("Kam siųsti? Pasakyk vardą arba el. pašto adresą.")
        name, addr = parseaddr(to)
        if addr and EMAIL_RE.match(addr):
            return (name or addr), addr
        found = self.contacts.find(to)
        if not found:
            try:
                found = self._gmail_lookup(to)
            except ToolError:
                found = []
        unique = list(dict.fromkeys(a for _, a in found))
        if not unique:
            raise ToolError(f"Neradau {to} el. pašto adreso. Paklausk vartotojo adreso ir išsaugok jį su save_contact.")
        if len(unique) > 1:
            options = "; ".join(f"{n} ({a})" for n, a in found[:3])
            raise ToolError(f"Radau kelis adresus: {options}. Paklausk vartotojo, kuriam siųsti.")
        return found[0]

    # ---- siuntimas ----
    def compose(self, to: str, subject: str, body: str) -> str:
        """Paruošia laišką ir paklausia „Ar tikrai išsiųsti?“. Be Gmail – atidaro paruoštą laišką Chrome."""
        subject = " ".join(subject.split()) or "be temos"
        body = body.strip()
        if not body:
            raise ToolError("Laiškas tuščias. Ką parašyti?")
        if not self.configured:
            name, addr = ("", "")
            try:
                name, addr = self.resolve(to)
            except ToolError:
                pass
            self.open_url(GMAIL_COMPOSE + urlencode({"to": addr, "su": subject, "body": body}, quote_via=quote_plus))
            return ("Gmail siuntimui neprijungtas, todėl atidariau paruoštą laišką Chrome: peržiūrėk ir spausk "
                    "„Siųsti“." + ("" if addr else " Gavėją įrašyk pats."))
        name, addr = self.resolve(to)
        who = name if name == addr else f"{name} ({addr})"

        def send() -> str:
            self._send(addr, subject, body)
            if name != addr:
                self.contacts.save(name if name != addr.split("@")[0] else to, addr)
            return f"Laiškas išsiųstas: {name}."

        return self.confirmations.ask(f"išsiųsti laišką {who}, tema „{subject}“: „{_short(body)}“", send, strict=True)

    def reply(self, which: int, body: str) -> str:
        """Atsakymas į neperskaitytą laišką (1 – naujausias). Siunčiama tik po vartotojo „taip“."""
        body = body.strip()
        if not body:
            raise ToolError("Ką atsakyti?")
        if not self.configured:
            raise ToolError("Gmail neprijungtas, atsakyti negaliu.")
        orig = self._original(which)
        disp, addr = parseaddr(orig.get("Reply-To") or orig.get("From") or "")
        disp = _decode(disp) or addr
        if not EMAIL_RE.match(addr or ""):
            raise ToolError("Šiam laiškui atsakyti negaliu: nėra siuntėjo adreso.")
        subject = _decode(orig.get("Subject")) or ""
        if not subject.lower().startswith("re:"):
            subject = f"Re: {subject}".strip()
        msg_id = (orig.get("Message-ID") or "").strip()
        refs = " ".join(x for x in ((orig.get("References") or "").strip(), msg_id) if x)

        def send() -> str:
            self._send(addr, subject, body, in_reply_to=msg_id, references=refs)
            return f"Atsakymas išsiųstas: {disp}."

        return self.confirmations.ask(f"atsakyti {disp} ({addr}): „{_short(body)}“", send, strict=True)

    def _original(self, which: int) -> email.message.Message:
        with self.gmail._lock:
            imap = self.gmail._session()
            try:
                uids = self.gmail._unread_uids(imap)
                if not uids:
                    raise ToolError("Neperskaitytų laiškų nėra, todėl nežinau, į kurį atsakyti.")
                if which < 1 or which > len(uids):
                    raise ToolError(f"Neperskaitytų laiškų tik {len(uids)}.")
                status, data = imap.uid("FETCH", str(uids[-which]),
                                        "(BODY.PEEK[HEADER.FIELDS (FROM REPLY-TO SUBJECT MESSAGE-ID REFERENCES)])")
                raw = next((p[1] for p in data or [] if isinstance(p, tuple)), b"")
            finally:
                _logout(imap)
        return email.message_from_bytes(raw)

    def _send(self, to: str, subject: str, body: str, in_reply_to: str = "", references: str = "") -> None:
        msg = EmailMessage()
        msg["From"] = self.gmail.address
        msg["To"] = to
        msg["Subject"] = subject
        msg["Message-ID"] = make_msgid(domain=self.gmail.address.split("@")[-1] or None)
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = references or in_reply_to
        msg.set_content(body)
        try:
            with self.smtp() as smtp:
                smtp.login(self.gmail.address, self.gmail.password)
                smtp.send_message(msg)
        except smtplib.SMTPAuthenticationError as exc:
            raise ToolError("Gmail neleido išsiųsti: patikrinkite programos slaptažodį .env faile.") from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise ToolError("Laiško išsiųsti nepavyko. Ar yra internetas?") from exc
        if self.log is not None:
            self.log.write("email_sent", to=to, subject=subject)

    def save_contact(self, name: str, address: str) -> str:
        address = address.strip()
        if not EMAIL_RE.match(address):
            raise ToolError("Tai nepanašu į el. pašto adresą.")
        if not name.strip():
            raise ToolError("Kieno tai adresas?")
        self.contacts.save(name, address)
        return f"Įsiminiau: {name.strip()} – {address}."

    def tools(self) -> list[Tool]:
        return [
            tool("send_email",
                 "Parašo ir (vartotojui patvirtinus) išsiunčia laišką per Gmail. to – el. pašto adresas arba vardas "
                 "vardininku (pvz. „Tomas“, „Tomas Petraitis“): adresas randamas kontaktuose ir laiškų istorijoje. "
                 "Laiškas NEišsiunčiamas iškart: įrankis grąžina klausimą „Ar tikrai išsiųsti ...?“, kurį perduok "
                 "vartotojui. Išsiunčiama tik jam pačiam pasakius „taip“.",
                 {"to": {"type": "string"}, "subject": {"type": "string"},
                  "body": {"type": "string", "description": "Visas laiško tekstas, mandagiai, kaip rašytų vartotojas"}},
                 lambda a: self.compose(str(a.get("to", "")), str(a.get("subject", "")), str(a.get("body", "")))),
            tool("reply_email",
                 "Atsako į neperskaitytą Gmail laišką (which: 1 – naujausias). Kaip ir send_email, išsiunčiama tik "
                 "vartotojui pačiam pasakius „taip“.",
                 {"which": {"type": "integer"}, "body": {"type": "string"}},
                 lambda a: self.reply(int(a.get("which", 1) or 1), str(a.get("body", "")))),
            tool("save_contact", "Įsimena žmogaus el. pašto adresą („Tomo paštas tomas@gmail.com“).",
                 {"name": {"type": "string", "description": "Vardas vardininku"}, "address": {"type": "string"}},
                 lambda a: self.save_contact(str(a.get("name", "")), str(a.get("address", "")))),
        ]


def _all_mail_folder(imap) -> str | None:
    """Gmail aplankas „Visi laiškai“ (pavadinimas priklauso nuo kalbos, todėl ieškoma pagal \\All žymą)."""
    try:
        status, lines = imap.list()
    except Exception:
        return None
    for line in lines or []:
        text = line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line)
        if "\\All" in text:
            m = re.search(r'"([^"]+)"\s*$', text) or re.search(r"(\S+)\s*$", text)
            if m:
                return f'"{m.group(1)}"'
    return None


# ---------------- Kalendorius: įvykių kūrimas ----------------

def parse_start(value: str, tz) -> tuple[datetime, bool]:
    """„2026-12-20 15:00“ -> (laikas, False); „2026-12-20“ -> (vidurnaktis, True – visos dienos)."""
    value = value.strip().replace("T", " ")
    for fmt, all_day in (("%Y-%m-%d %H:%M", False), ("%Y-%m-%d %H:%M:%S", False), ("%Y-%m-%d", True)):
        try:
            return datetime.strptime(value[:19] if not all_day else value[:10], fmt).replace(tzinfo=tz), all_day
        except ValueError:
            continue
    raise ToolError("Nesupratau įvykio laiko. Reikia formato YYYY-MM-DD HH:MM.")


class CalendarWriter:
    """Įvykių kūrimas Google kalendoriuje per vartotojo Apps Script; nenustačius – užpildytas įvykis Chrome."""

    def __init__(
        self,
        script_url: str,
        script_key: str,
        confirmations: Confirmations,
        open_url: Callable[[str], None],
        data_dir: Path,
        calendar: Calendar | None = None,
        mailer: Mailer | None = None,
        now: Callable[[], datetime] | None = None,
        post: Callable[[str, dict], dict] | None = None,
        log_actions=None,
    ):
        self.url = script_url.strip()
        self.key = script_key.strip()
        self.confirmations = confirmations
        self.open_url = open_url
        self.state_file = Path(data_dir) / "calendar_created.json"
        self.calendar = calendar
        self.mailer = mailer
        self.now = now or (lambda: datetime.now().astimezone())
        self.post = post or _post_json
        self.log = log_actions

    @property
    def configured(self) -> bool:
        return bool(self.url and self.key)

    def _call(self, payload: dict) -> dict:
        try:
            result = self.post(self.url, {"key": self.key, **payload})
        except (httpx.HTTPError, ValueError) as exc:
            raise ToolError("Nepavyko pasiekti Google kalendoriaus. Ar yra internetas?") from exc
        if not isinstance(result, dict) or not result.get("ok"):
            err = result.get("error") if isinstance(result, dict) else ""
            if err == "bad key":
                raise ToolError("Kalendoriaus skriptas nepriėmė rakto: patikrinkite JARVIS_CALENDAR_SCRIPT_KEY.")
            raise ToolError(f"Google kalendorius atsakė klaida{': ' + err if err else ''}.")
        if self.calendar is not None:
            with self.calendar._lock:
                self.calendar._cache.clear()  # kitas „kas rytoj kalendoriuje“ jau matys naują įvykį
        return result

    def add(self, title: str, start: str, duration_minutes: int = 60, location: str = "",
            reminder_minutes: int = -1, guests: list[str] | None = None, description: str = "") -> str:
        title = " ".join(title.split())
        if not title:
            raise ToolError("Kaip pavadinti įvykį?")
        begin, all_day = parse_start(start, self.now().tzinfo)
        duration = max(5, min(int(duration_minutes or 60), 14 * 24 * 60))
        end = begin + (timedelta(days=1) if all_day else timedelta(minutes=duration))
        when = _spoken_when(begin, all_day, self.now())
        resolved = []
        for g in guests or []:
            if g.strip():
                if self.mailer is None:
                    raise ToolError("Pakviesti žmonių negaliu: Gmail neprijungtas.")
                resolved.append(self.mailer.resolve(g))

        if not self.configured:
            dates = (f"{begin:%Y%m%d}/{end:%Y%m%d}" if all_day else f"{begin:%Y%m%dT%H%M%S}/{end:%Y%m%dT%H%M%S}")
            params = {"text": title, "dates": dates, "details": description, "location": location}
            if resolved:
                params["add"] = ",".join(a for _, a in resolved)
            self.open_url(CALENDAR_TEMPLATE + urlencode({k: v for k, v in params.items() if v}, quote_via=quote_plus))
            return (f"Atidariau Google kalendorių su užpildytu įvykiu „{title}“ {when}: spausk „Išsaugoti“. "
                    "Kad įrašyčiau pats, nustatykite kalendoriaus skriptą (README).")

        payload = {"action": "create", "title": title, "all_day": all_day,
                   "start": (begin.replace(hour=12) if all_day else begin).isoformat(),
                   "end": end.isoformat(), "location": location, "description": description,
                   "reminder_minutes": int(reminder_minutes), "guests": ",".join(a for _, a in resolved)}

        def create() -> str:
            result = self._call(payload)
            self._remember(str(result.get("id", "")), title)
            if self.log is not None:
                self.log.write("calendar_created", title=title, start=payload["start"])
            remind = f" Primins prieš {reminder_minutes} min." if reminder_minutes and reminder_minutes > 0 else ""
            invited = f" Kvietimai išsiųsti: {', '.join(n for n, _ in resolved)}." if resolved else ""
            return f"Įrašiau į kalendorių: {when} {title}.{remind}{invited}"

        if resolved:
            who = ", ".join(f"{n} ({a})" for n, a in resolved)
            return self.confirmations.ask(f"sukurti įvykį „{title}“ {when} ir išsiųsti kvietimus: {who}", create,
                                          strict=True)
        return create()

    def _remember(self, event_id: str, title: str) -> None:
        if not event_id:
            return
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps({"id": event_id, "title": title}, ensure_ascii=False), encoding="utf-8")

    def delete_last(self) -> str:
        if not self.configured:
            raise ToolError("Kalendoriaus skriptas nenustatytas, todėl įvykio ištrinti negaliu.")
        try:
            last = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ToolError("Nėra mano sukurto įvykio, kurį galėčiau ištrinti.") from None
        self._call({"action": "delete", "id": last.get("id", "")})
        self.state_file.unlink(missing_ok=True)
        return f"Ištryniau įvykį „{last.get('title', '')}“."

    def tools(self) -> list[Tool]:
        return [
            tool("calendar_add_event",
                 "Sukuria įvykį Google kalendoriuje. start – „YYYY-MM-DD HH:MM“ vietos laiku (visos dienos įvykiui – "
                 "tik „YYYY-MM-DD“). duration_minutes – trukmė (numatyta 60). reminder_minutes – priminimas telefone "
                 "prieš tiek minučių (-1 – kalendoriaus numatytasis). guests – pakviestųjų vardai ar adresai (tuščias "
                 "sąrašas, jei nieko nekviečiama); su kvietimais Jarvis pirma paklaus „Ar tikrai?“.",
                 {"title": {"type": "string"}, "start": {"type": "string"},
                  "duration_minutes": {"type": "integer"}, "location": {"type": "string"},
                  "reminder_minutes": {"type": "integer"},
                  "guests": {"type": "array", "items": {"type": "string"}},
                  "description": {"type": "string"}},
                 lambda a: self.add(str(a.get("title", "")), str(a.get("start", "")),
                                    int(a.get("duration_minutes", 60) or 60), str(a.get("location", "")),
                                    int(a.get("reminder_minutes", -1) if a.get("reminder_minutes") is not None else -1),
                                    [str(g) for g in a.get("guests") or []], str(a.get("description", "")))),
            tool("calendar_delete_last_event", "Ištrina paskutinį Jarvio sukurtą kalendoriaus įvykį („atšauk tą įvykį“).",
                 {}, lambda a: self.delete_last()),
        ]


def _spoken_when(dt: datetime, all_day: bool, now: datetime) -> str:
    days = (dt.date() - now.date()).days
    day = ("šiandien" if days == 0 else "rytoj" if days == 1 else "poryt" if days == 2
           else _weekday_acc(dt) if 0 < days < 7 else f"{dt:%m-%d}")
    return f"{day} visą dieną" if all_day else f"{day} {clock(dt)}"


def _post_json(url: str, payload: dict) -> dict:
    # Apps Script atsako nukreipimu (302) į rezultatą – jį reikia sekti GET užklausa (httpx taip ir daro)
    r = httpx.post(url, json=payload, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return r.json()


# ---------------- Užsakymai ir pirkiniai ----------------

SHOPS = {
    "wolt": ("Wolt", "https://wolt.com/lt/ltu/{city}", "wolt.com"),
    "bolt_food": ("Bolt Food", "https://food.bolt.eu/", "food.bolt.eu"),
    "barbora": ("Barbora", "https://barbora.lt/", "barbora.lt"),
    "rimi": ("Rimi", "https://www.rimi.lt/e-parduotuve", "rimi.lt"),
    "tickets": ("bilietų svetainės", "https://www.bilietai.lt/", "bilietai.lt OR site:tiketa.lt OR site:kakava.lt"),
}
APPROVAL_S = 180
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "chrome", "msedge", "firefox"}
# Puslapio pavadinimo (naršyklės lango antraštės) žodžiai, rodantys atsiskaitymą ar banką. Tokiame puslapyje
# computer įrankis nespaudžia, nerašo ir nespaudžia klavišų, kol vartotojas balsu nepatvirtino pirkimo.
CHECKOUT_WORDS = (
    "checkout", "check out", "payment", "pay now", "place order", "order summary", "review order", "billing",
    "atsiskait", "apmoke", "apmokej", "mokejim", "uzsakymo patvirtin", "patvirtinti uzsakym", "pirkimo patvirtin",
    "uzsakymo apzvalg", "paypal", "paysera", "montonio", "stripe", "klarna", "3d secure", "swedbank",
    "seb bank", "luminor", "siauliu bank", "citadele", "revolut", "neopay", "banklink", "bankinink",
)
CHECKOUT_EXACT = {"kasa", "3ds", "kevin", "pay"}  # tik kaip atskiri žodžiai


class Orders:
    """Maisto ir pirkinių užsakymai, bilietų paieška. Pirkimas – tik vartotojui pačiam pasakius „taip“."""

    def __init__(self, open_url: Callable[[str], None], confirmations: Confirmations, city: str = "Vilnius",
                 clock_s: Callable[[], float] = time.monotonic, log_actions=None):
        self.open_url = open_url
        self.confirmations = confirmations
        self.city = city
        self.clock_s = clock_s
        self.log = log_actions
        self.approved: tuple[str, float] | None = None  # (kas patvirtinta, iki kada)

    def open_shop(self, service: str, query: str = "") -> str:
        if service not in SHOPS:
            raise ToolError(f"Nežinoma parduotuvė: {service}")
        name, home, domain = SHOPS[service]
        query = " ".join(query.split())
        if query:
            extra = " bilietai" if service == "tickets" else (f" {self.city}" if service == "wolt" else "")
            self.open_url("https://www.google.com/search?q=" + quote_plus(f"site:{domain} {query}{extra}"))
            return f"Ieškau „{query}“ {name}. Toliau naudok computer: atidaryk tinkamą rezultatą ir parodyk vartotojui."
        self.open_url(home.format(city=quote_plus(plain(self.city) or "vilnius")))
        return f"Atidariau {name}."

    def request(self, what: str, total_eur: float, service: str = "") -> str:
        what = " ".join(what.split())
        if not what:
            raise ToolError("Ką perkame? Aprašyk užsakymą.")
        if total_eur <= 0:
            raise ToolError("Pirmiau pažiūrėk krepšelyje galutinę sumą su pristatymu ir tik tada klausk.")
        total = f"{total_eur:.2f}".replace(".", ",")
        where = f" per {SHOPS[service][0]}" if service in SHOPS else ""

        def approve() -> str:
            self.approved = (what, self.clock_s() + APPROVAL_S)
            if self.log is not None:
                self.log.write("purchase_approved", what=what, total_eur=total_eur, service=service)
            return ("Vartotojas patvirtino. Dabar VIENĄ kartą paspausk galutinį užsakymo ar apmokėjimo mygtuką "
                    "(naudok svetainėje išsaugotą mokėjimo būdą, kortelės duomenų neįvesk) ir pasakyk rezultatą.")

        return self.confirmations.ask(f"užsakyti{where}: {what}, iš viso {total} euro", approve, strict=True)

    def is_approved(self) -> bool:
        return self.approved is not None and self.clock_s() < self.approved[1]

    def checkout_gate(self, window) -> str | None:
        """computer įrankio saugiklis: apmokėjimo puslapyje veiksmai leidžiami tik po vartotojo „taip“."""
        if window is None or getattr(window, "process", "").lower() not in BROWSERS:
            return None
        title = plain_text(window.title)
        if not (any(w in title for w in CHECKOUT_WORDS) or CHECKOUT_EXACT & set(title.split())):
            return None
        if self.is_approved():
            return None
        return ("Atidarytas atsiskaitymo ar banko puslapis. Čia spausti ir rašyti galiu tik vartotojui patvirtinus "
                "pirkimą: pirmiau kviesk request_purchase su tikslia suma ir perduok klausimą vartotojui.")

    def tools(self) -> list[Tool]:
        return [
            tool("shop_open",
                 "Atidaro užsakymų ar pirkinių svetainę Chrome (vartotojas joje prisijungęs): wolt, bolt_food (maistas), "
                 "barbora, rimi (maisto prekės), tickets (bilietai: bilietai.lt, tiketa.lt, kakava.lt). query – ko "
                 "ieškoti (restoranas, patiekalas, renginys) arba tuščia. Toliau dirbk su computer.",
                 {"service": {"type": "string", "enum": list(SHOPS)}, "query": {"type": "string"}},
                 lambda a: self.open_shop(str(a.get("service", "")), str(a.get("query", "")))),
            tool("request_purchase",
                 "PRIVALOMA prieš galutinį „Užsakyti“, „Apmokėti“ ar „Pirkti“ paspaudimą. what – kas perkama (patiekalai, "
                 "kiekiai, renginys, data, vietos), total_eur – galutinė suma su pristatymu. Grąžina klausimą, kurį "
                 "perduok vartotojui; pirkti galima tik jam pačiam pasakius „taip“.",
                 {"what": {"type": "string"}, "total_eur": {"type": "number"},
                  "service": {"type": "string", "enum": list(SHOPS) + ["other"]}},
                 lambda a: self.request(str(a.get("what", "")), float(a.get("total_eur", 0) or 0),
                                        str(a.get("service", "")))),
        ]


# ---------------- Viskas kartu ----------------

class Errands:
    def __init__(self, mailer: Mailer, calendar: CalendarWriter, orders: Orders):
        self.mailer = mailer
        self.calendar = calendar
        self.orders = orders

    def tools(self) -> list[Tool]:
        return self.mailer.tools() + self.calendar.tools() + self.orders.tools()

    def context(self) -> str:
        cal = ("Naujus įvykius kurk su calendar_add_event (jei vartotojas nepasakė trukmės – 60 min.; "
               "„primink prieš susitikimą“ – reminder_minutes)." if self.calendar.configured else
               "Naują įvykį kurk su calendar_add_event: Jarvis atidarys užpildytą įvykį Chrome, vartotojas paspaus "
               "„Išsaugoti“.")
        return (
            "Laiškai: rašyk ir siųsk su send_email, atsakyk su reply_email. Laišką parašyk pats pagal vartotojo "
            "žodžius (trumpai, mandagiai, jo vardu), o įrankio klausimą „Ar tikrai išsiųsti ...?“ perduok vartotojui "
            "pažodžiui. Niekada nesakyk, kad laiškas išsiųstas, kol įrankis to nepatvirtino. confirm_action laiškams "
            "ir pirkimams nekviesk: „taip“ vartotojas pasako pats. " + cal + " "
            "Užsakymai ir pirkiniai (maistas, prekės, bilietai): atidaryk su shop_open, krepšelį sudėk su computer, "
            "bet PRIEŠ galutinį „Užsakyti“ ar „Apmokėti“ mygtuką VISADA kviesk request_purchase su tikslia suma ir "
            "perduok klausimą vartotojui. Be vartotojo „taip“ nieko neužsakyk ir nepirk. Kortelės duomenų, "
            "slaptažodžių ir kodų niekada neįvesk: jei svetainė jų prašo, sustok ir paprašyk vartotojo tai padaryti. "
            "Bilietams: rask renginį, pasakyk datą, vietas ir kainą ir paklausk, ar pirkti."
        )
