from __future__ import annotations

import email.message
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from jarvis.daily import Daily
from jarvis.google import Calendar, Gmail, Google
from jarvis.phone import PHONE_ONLY, is_phone_command
from jarvis.reminders import Announcer
from jarvis.server import create_app
from jarvis.tools.base import ToolError
from jarvis.weather import Weather

from .test_daily import fake_fetch
from .test_jarvis import TOKEN, make_settings

TZ = timezone(timedelta(hours=2))
NOW = datetime(2026, 12, 14, 9, 36, tzinfo=TZ)  # pirmadienis

ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Google Inc//Google Calendar 70.9054//EN
BEGIN:VEVENT
UID:standup
DTSTART:20261201T070000Z
DTEND:20261201T071500Z
RRULE:FREQ=DAILY
SUMMARY:Rytinis pasitarimas
END:VEVENT
BEGIN:VEVENT
UID:lunch
DTSTART;TZID=Europe/Vilnius:20261214T140000
DTEND;TZID=Europe/Vilnius:20261214T150000
SUMMARY:Susitikimas su Jonu
LOCATION:Kavinė
END:VEVENT
BEGIN:VEVENT
UID:bday
DTSTART;VALUE=DATE:20261214
DTEND;VALUE=DATE:20261215
SUMMARY:Mamos gimtadienis
END:VEVENT
BEGIN:VEVENT
UID:cancelled
DTSTART;TZID=Europe/Vilnius:20261214T170000
DTEND;TZID=Europe/Vilnius:20261214T180000
STATUS:CANCELLED
SUMMARY:Atšauktas
END:VEVENT
BEGIN:VEVENT
UID:dentist
DTSTART;TZID=Europe/Vilnius:20261217T103000
DTEND;TZID=Europe/Vilnius:20261217T110000
SUMMARY:Odontologas
END:VEVENT
END:VCALENDAR
"""


class Clock:
    def __init__(self, now=NOW):
        self.value = now

    def __call__(self):
        return self.value


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def calendar(clock):
    fetched = []

    def fetch(url):
        fetched.append(url)
        return ICS

    cal = Calendar(["https://calendar.google.com/x/basic.ics"], now=clock, fetch=fetch)
    cal.fetched = fetched
    return cal


def test_today_lists_remaining_events(calendar):
    # Rytinis pasitarimas (9:00–9:15) jau praėjo, todėl „dar“
    assert calendar.day_text("today") == (
        "Šiandien dar 2 įvykiai: visą dieną Mamos gimtadienis; 14:00 Susitikimas su Jonu."
    )


def test_tomorrow_and_week(calendar):
    assert calendar.day_text("tomorrow") == "Rytoj kalendoriuje 1 įvykis: 9:00 Rytinis pasitarimas."
    week = calendar.day_text("week")
    assert week.startswith("Per savaitę ")
    assert "ketvirtadienį 10:30 Odontologas" in week
    assert "šiandien 14:00 Susitikimas su Jonu" in week


def test_next_event(calendar, clock):
    assert calendar.day_text("next") == "Kitas įvykis šiandien 14:00: Susitikimas su Jonu, Kavinė."
    clock.value = NOW.replace(hour=13, minute=20)
    assert calendar.day_text("next") == "Kitas įvykis po 40 minučių: Susitikimas su Jonu, Kavinė."


def test_calendar_is_cached(calendar):
    calendar.day_text("today")
    calendar.day_text("tomorrow")
    assert len(calendar.fetched) == 1


def test_calendar_not_configured():
    with pytest.raises(ToolError, match="JARVIS_CALENDAR_ICS"):
        Calendar([]).day_text("today")


def test_calendar_network_error_is_tool_error(clock):
    def fail(url):
        raise OSError("no net")

    with pytest.raises(ToolError, match="Nepavyko gauti kalendoriaus"):
        Calendar(["https://x"], now=clock, fetch=fail).day_text("today")


def test_meeting_reminder_announced_once(calendar, clock):
    ann = Announcer()
    g = Google(calendar, Gmail("", ""), announcer=ann, remind_minutes=10)
    clock.value = NOW.replace(hour=13, minute=50)
    g.tick()
    g.tick()
    items = ann.since(0)["items"]
    assert [i["text"] for i in items] == ["Po 10 minučių prasideda: Susitikimas su Jonu, Kavinė."]
    assert items[0]["kind"] == "calendar"


# ---------------- Gmail ----------------

def raw_mail(sender: str, subject: str, body: str = "") -> bytes:
    msg = email.message.EmailMessage()
    msg["From"] = sender
    msg["Subject"] = subject
    msg.set_content(body or "Sveiki")
    return msg.as_bytes()


class FakeImap:
    def __init__(self, mails: dict[int, bytes], fail_login=False):
        self.mails = mails
        self.fail_login = fail_login
        self.calls = []

    def login(self, user, password):
        import imaplib

        self.calls.append(("login", user, password))
        if self.fail_login:
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")

    def select(self, box, readonly=False):
        self.calls.append(("select", box, readonly))
        return "OK", [b"1"]

    def uid(self, cmd, *args):
        self.calls.append(("uid", cmd) + args)
        if cmd == "SEARCH":
            return "OK", [" ".join(str(u) for u in sorted(self.mails)).encode()]
        uid = int(args[0])
        return "OK", [(f"{uid} (BODY[] {{1}}".encode(), self.mails[uid]), b")"]

    def logout(self):
        self.calls.append(("logout",))


def make_gmail(mails, **kw):
    imap = FakeImap(mails, **kw)
    g = Gmail("as@gmail.com", "abcd efgh ijkl mnop", connect=lambda: imap)
    g.imap = imap
    return g


def test_unread_summary_is_read_only():
    g = make_gmail({
        5: raw_mail("Jonas Jonaitis <jonas@example.com>", "Susitikimas rytoj"),
        7: raw_mail("=?utf-8?q?R=C5=ABta?= <ruta@example.com>", "Nuotraukos"),
    })
    assert g.unread_text() == (
        "Turite 2 neperskaitytus laiškus. Naujausi: nuo Rūta: Nuotraukos; nuo Jonas Jonaitis: Susitikimas rytoj."
    )
    calls = g.imap.calls
    assert ("login", "as@gmail.com", "abcdefghijklmnop") in calls
    assert ("select", "INBOX", True) in calls
    assert ("uid", "SEARCH", "X-GM-RAW", '"is:unread category:primary"') in calls
    assert all("PEEK" in c[3] for c in calls if c[:2] == ("uid", "FETCH"))


def test_unread_one_and_none():
    assert make_gmail({}).unread_text() == "Naujų laiškų nėra."
    one = make_gmail({3: raw_mail("lina@example.com", "Labas")})
    assert one.unread_text() == "Turite 1 neperskaitytą laišką. Nuo lina: Labas."


def test_read_latest_email_body():
    g = make_gmail({
        1: raw_mail("Senas <a@b.lt>", "Senas"),
        2: raw_mail("Tomas <t@b.lt>", "Planai", "Ar einam šeštadienį į kiną?\n> cituojamas senas laiškas"),
    })
    assert g.read(1) == "Laiškas nuo Tomas, tema: Planai. Ar einam šeštadienį į kiną?"
    assert g.read(5) == "Neperskaitytų laiškų tik 2."


def test_gmail_errors():
    with pytest.raises(ToolError, match="JARVIS_GMAIL_ADDRESS"):
        Gmail("", "").unread_text()
    with pytest.raises(ToolError, match="programos slaptažodį"):
        make_gmail({}, fail_login=True).unread_text()


def test_new_mail_announced_after_first_check(calendar):
    g = make_gmail({1: raw_mail("a@b.lt", "Senas")})
    ann = Announcer()
    google = Google(Calendar([]), g, announcer=ann, mail_check_minutes=1)
    google.tick()  # pirmas patikrinimas tik įsimena
    assert ann.since(0)["items"] == []
    g.imap.mails[4] = raw_mail("Ona <ona@b.lt>", "Sveiki")
    google._last_mail_check = 0
    google.tick()
    assert [i["text"] for i in ann.since(0)["items"]] == ["Naujas laiškas nuo Ona: Sveiki."]


# ---------------- Greitos komandos ----------------

@pytest.mark.parametrize("text,expected", [
    ("Kas šiandien kalendoriuje?", ("calendar_events", {"day": "today"})),
    ("Jarvis, kas mano kalendoriuje rytoj", ("calendar_events", {"day": "tomorrow"})),
    ("kokie mano susitikimai šią savaitę", ("calendar_events", {"day": "week"})),
    ("kada kitas susitikimas", ("calendar_events", {"day": "next"})),
    ("ar gavau naujų laiškų", ("gmail_unread", {})),
    ("ar yra naujų laiškų?", ("gmail_unread", {})),
    ("patikrink paštą", ("gmail_unread", {})),
    ("perskaityk paskutinį laišką", ("read_email", {"which": 1})),
    ("parašyk laišką Jonui", None),
    ("pridėk į kalendorių susitikimą", None),
])
def test_quick_commands(text, expected):
    assert Google(Calendar([]), Gmail("", "")).match(text) == expected


def daily_with(tmp_path, calendar, gmail, clock):
    google = Google(calendar, gmail)
    return Daily(tmp_path, weather=Weather("Vilnius", fetch=fake_fetch([])), now=clock, google=google)


def test_daily_routes_calendar_and_morning(tmp_path, calendar, clock):
    gmail = make_gmail({1: raw_mail("a@b.lt", "x"), 2: raw_mail("c@b.lt", "y")})
    d = daily_with(tmp_path, calendar, gmail, clock)
    assert d.match("kas šiandien kalendoriuje") == ("calendar_events", {"day": "today"})
    # priminimai pirmiau už laiškus
    assert d.match("primink po 10 min parašyti laišką")[0] == "set_reminder"
    summary = d.morning_summary()
    assert "Kalendoriuje šiandien 2 įvykiai" in summary
    assert "Pašte 2 neperskaityti laiškai." in summary
    names = {t.name for t in d.tools()}
    assert {"calendar_events", "gmail_unread", "read_email"} <= names
    assert "calendar_events" in d.context()


def test_server_answers_calendar_without_claude(tmp_path, calendar, clock):
    d = daily_with(tmp_path, calendar, Gmail("", ""), clock)
    c = TestClient(create_app(make_settings(tmp_path), daily=d))
    r = c.post("/command", json={"text": "ar gavau naujų laiškų"}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert "JARVIS_GMAIL_ADDRESS" in r.json()["reply"]
    r = c.post("/command", json={"text": "Kas rytoj kalendoriuje"}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.json()["reply"] == "Rytoj kalendoriuje 1 įvykis: 9:00 Rytinis pasitarimas."


# ---------------- Telefono komandos ----------------

@pytest.mark.parametrize("text,expected", [
    ("Paskambink mamai", True),
    ("Jarvis, paskambink Jonui Jonaičiui", True),
    ("parašyk mamai žinutę, kad vėluosiu", True),
    ("įjunk žibintuvėlį", True),
    ("kiek telefone baterijos", True),
    ("kiek baterijos liko", True),
    ("paskambink", False),
    ("parašyk laišką Jonui", False),
    ("paleisk Raid", False),
])
def test_is_phone_command(text, expected):
    assert is_phone_command(text) is expected


def test_server_leaves_phone_commands_to_phone(tmp_path):
    c = TestClient(create_app(make_settings(tmp_path)))
    auth = {"Authorization": f"Bearer {TOKEN}"}
    r = c.post("/command", json={"text": "paskambink mamai"}, headers={**auth, "X-Jarvis-Source": "phone"})
    assert r.json() == {"reply": "", "actions": [], "duplicate": False, "phone": True}
    r = c.post("/command", json={"text": "paskambink mamai"}, headers=auth)
    assert r.json()["reply"] == PHONE_ONLY and r.json()["phone"] is False
