from __future__ import annotations

import email.message
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from jarvis.errands import CalendarWriter, Contacts, Mailer, Orders, name_forms
from jarvis.google import Gmail
from jarvis.server import create_app
from jarvis.tools.base import ToolError
from jarvis.tools.confirm import Confirmations

from .test_google import FakeImap
from .test_jarvis import TOKEN, make_settings

TZ = timezone(timedelta(hours=2))
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=TZ)  # ketvirtadienis


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeSmtp:
    def __init__(self, fail=False):
        self.sent = []
        self.logins = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, password):
        self.logins.append((user, password))

    def send_message(self, msg):
        self.sent.append(msg)


def mail(sender, subject, to="as@gmail.com", msg_id="<orig@x>"):
    m = email.message.EmailMessage()
    m["From"] = sender
    m["To"] = to
    m["Subject"] = subject
    m["Message-ID"] = msg_id
    m.set_content("Sveiki")
    return m.as_bytes()


class LookupImap(FakeImap):
    def list(self):
        return "OK", [b'(\\HasNoChildren \\All) "/" "[Gmail]/Visi laiskai"', b'(\\HasNoChildren) "/" "INBOX"']


def make_mailer(tmp_path, mails=None, gmail=True):
    imap = LookupImap(mails or {})
    g = Gmail("as@gmail.com", "abcd efgh ijkl mnop", connect=lambda: imap) if gmail else Gmail("", "")
    smtp = FakeSmtp()
    opened = []
    conf = Confirmations(clock=Clock())
    m = Mailer(g, Contacts(tmp_path / "contacts.json"), conf, opened.append, smtp=lambda: smtp)
    return m, conf, smtp, opened, imap


def say(conf: Confirmations, text: str) -> str:
    """Vartotojas pasako frazę: greita komanda be AI, kaip tai daro maršrutizatorius."""
    found = conf.match(text)
    assert found is not None, text
    return conf.confirm() if found[1]["action"] == "confirm" else conf.cancel()


def test_name_forms():
    assert "tomas" in name_forms("Tomui")
    assert "ingrida" in name_forms("Ingridai")
    assert name_forms("Jonas")[0] == "jonas"


def test_email_is_sent_only_after_spoken_yes(tmp_path):
    m, conf, smtp, _, _ = make_mailer(tmp_path)
    q = m.compose("tomas@example.com", "Vėluoju", "Labas, vėluosiu 10 minučių.")
    assert q.startswith("Ar tikrai išsiųsti laišką tomas@example.com, tema „Vėluoju“")
    assert "vėluosiu 10 minučių" in q
    assert smtp.sent == []
    assert say(conf, "taip, siųsk") == "Laiškas išsiųstas: tomas@example.com."
    msg = smtp.sent[0]
    assert msg["To"] == "tomas@example.com" and msg["From"] == "as@gmail.com" and msg["Subject"] == "Vėluoju"
    assert smtp.logins == [("as@gmail.com", "abcdefghijklmnop")]


def test_claude_cannot_confirm_email_itself(tmp_path):
    m, conf, smtp, _, _ = make_mailer(tmp_path)
    m.compose("tomas@example.com", "Tema", "Tekstas")
    with pytest.raises(ToolError, match="balsu"):
        conf.confirm()  # Claude kviečia confirm_action be vartotojo „taip“
    assert smtp.sent == []
    assert conf.active() is not None  # klausimas vis dar laukia vartotojo atsakymo
    assert say(conf, "ne") == "Gerai, nieko nedarau."
    assert smtp.sent == []


def test_spoken_yes_expires(tmp_path):
    m, conf, smtp, _, _ = make_mailer(tmp_path)
    m.compose("tomas@example.com", "Tema", "Tekstas")
    assert conf.match("taip") == ("confirm_action", {"action": "confirm"})
    conf._clock.t += 30  # „taip“ buvo seniai, o patvirtinti bando Claude
    with pytest.raises(ToolError):
        conf.confirm()
    assert smtp.sent == []


def test_long_no_goes_to_claude(tmp_path):
    m, conf, _, _, _ = make_mailer(tmp_path)
    m.compose("tomas@example.com", "Tema", "Tekstas")
    assert conf.match("ne, parašyk mandagiau ir pridėk linkėjimus") is None
    assert conf.match("nesiųsk") == ("confirm_action", {"action": "cancel"})


def test_recipient_found_in_gmail_history_and_remembered(tmp_path):
    mails = {3: mail("Tomas Petraitis <tomas.p@example.com>", "Labas"), 4: mail("Rūta <ruta@example.com>", "X")}
    m, conf, smtp, _, imap = make_mailer(tmp_path, mails)
    q = m.compose("Tomui", "Susitikimas", "Ar rytoj 15 val. tinka?")
    assert "Tomas Petraitis (tomas.p@example.com)" in q
    assert ("select", '"[Gmail]/Visi laiskai"', True) in imap.calls
    search = next(c for c in imap.calls if c[:2] == ("uid", "SEARCH"))
    assert "from:tomas" in search[3]
    say(conf, "taip")
    assert smtp.sent[0]["To"] == "tomas.p@example.com"
    saved = json.loads((tmp_path / "contacts.json").read_text(encoding="utf-8"))
    assert any(c["address"] == "tomas.p@example.com" for c in saved.values())
    # Kitą kartą adresas randamas kontaktuose, Gmail neklausiant
    imap.calls.clear()
    assert m.resolve("Tomas") == ("Tomas Petraitis", "tomas.p@example.com")
    assert imap.calls == []


def test_ambiguous_or_unknown_recipient_asks(tmp_path):
    mails = {1: mail("Tomas A <tomas.a@example.com>", "1"), 2: mail("Tomas B <tomas.b@example.com>", "2")}
    m, _, _, _, _ = make_mailer(tmp_path, mails)
    with pytest.raises(ToolError, match="kelis"):
        m.compose("Tomas", "T", "B")
    m2, _, _, _, _ = make_mailer(tmp_path / "x", {})
    with pytest.raises(ToolError, match="Neradau"):
        m2.compose("Jonui", "T", "B")


def test_reply_threads_to_original(tmp_path):
    mails = {9: mail("Jonas <jonas@example.com>", "Susitikimas", msg_id="<abc@example.com>")}
    m, conf, smtp, _, _ = make_mailer(tmp_path, mails)
    q = m.reply(1, "Sutinku.")
    assert "Jonas (jonas@example.com)" in q
    say(conf, "taip")
    msg = smtp.sent[0]
    assert msg["Subject"] == "Re: Susitikimas" and msg["In-Reply-To"] == "<abc@example.com>"


def test_without_gmail_opens_prefilled_compose(tmp_path):
    m, conf, smtp, opened, _ = make_mailer(tmp_path, gmail=False)
    text = m.compose("tomas@example.com", "Labas", "Kaip sekasi?")
    assert "Chrome" in text and conf.active() is None and smtp.sent == []
    assert opened[0].startswith("https://mail.google.com/mail/?view=cm") and "tomas%40example.com" in opened[0]


# ---------------- kalendorius ----------------

def make_writer(tmp_path, url="https://script.google.com/macros/s/x/exec", mailer=None):
    posts, opened = [], []

    def post(u, payload):
        posts.append(payload)
        return {"ok": True, "id": "ev1"} if payload["key"] == "k" else {"ok": False, "error": "bad key"}

    conf = mailer.confirmations if mailer else Confirmations(clock=Clock())
    w = CalendarWriter(url, "k", conf, opened.append, tmp_path, mailer=mailer, now=lambda: NOW, post=post)
    return w, posts, opened, conf


def test_calendar_event_created_via_script(tmp_path):
    w, posts, _, conf = make_writer(tmp_path)
    text = w.add("Susitikimas su Jonu", "2026-12-18 15:00", 30, "Kavinė", 60)
    assert text == "Įrašiau į kalendorių: rytoj 15:00 Susitikimas su Jonu. Primins prieš 60 min."
    p = posts[0]
    assert p["action"] == "create" and p["start"] == "2026-12-18T15:00:00+02:00"
    assert p["end"] == "2026-12-18T15:30:00+02:00" and p["location"] == "Kavinė" and p["guests"] == ""
    assert conf.active() is None  # be kvietimų – be klausimo
    assert w.delete_last() == "Ištryniau įvykį „Susitikimas su Jonu“."
    assert posts[1] == {"key": "k", "action": "delete", "id": "ev1"}
    with pytest.raises(ToolError):
        w.delete_last()


def test_all_day_event(tmp_path):
    w, posts, _, _ = make_writer(tmp_path)
    assert "visą dieną" in w.add("Mamos gimtadienis", "2026-12-20", 0, "", -1)
    assert posts[0]["all_day"] is True and posts[0]["start"].startswith("2026-12-20T12:00")


def test_event_with_guests_needs_spoken_yes(tmp_path):
    m, conf, _, _, _ = make_mailer(tmp_path)
    w, posts, _, _ = make_writer(tmp_path, mailer=m)
    q = w.add("Planavimas", "2026-12-21 10:00", 60, "", -1, ["jonas@example.com"])
    assert q.startswith("Ar tikrai sukurti įvykį „Planavimas“") and "jonas@example.com" in q
    assert posts == []
    with pytest.raises(ToolError):
        conf.confirm()
    assert "Kvietimai išsiųsti" in say(conf, "taip")
    assert posts[0]["guests"] == "jonas@example.com"


def test_calendar_without_script_opens_template(tmp_path):
    w, posts, opened, _ = make_writer(tmp_path, url="")
    text = w.add("Odontologas", "2026-12-18 10:30", 30, "", -1)
    assert "Išsaugoti" in text and posts == []
    assert "dates=20261218T103000%2F20261218T110000" in opened[0] and "text=Odontologas" in opened[0]


def test_bad_time_and_bad_key(tmp_path):
    w, _, _, _ = make_writer(tmp_path)
    with pytest.raises(ToolError, match="laiko"):
        w.add("X", "penktadienį", 60, "", -1)
    w.key = "blogas"
    with pytest.raises(ToolError, match="rakto"):
        w.add("X", "2026-12-18 10:00", 60, "", -1)


# ---------------- užsakymai ----------------

def test_purchase_needs_spoken_yes(tmp_path):
    conf = Confirmations(clock=Clock())
    opened = []
    o = Orders(opened.append, conf, "Vilnius", clock_s=Clock())
    assert o.open_shop("wolt") == "Atidariau Wolt."
    assert opened[-1] == "https://wolt.com/lt/ltu/vilnius"
    o.open_shop("tickets", "Žalgiris")
    assert "site%3Abilietai.lt" in opened[-1] and "bilietai" in opened[-1]
    with pytest.raises(ToolError, match="sumą"):
        o.request("2 picos", 0)
    q = o.request("2 picos Margarita", 24.5, "wolt")
    assert q == "Ar tikrai užsakyti per Wolt: 2 picos Margarita, iš viso 24,50 euro? Pasakyk „taip“ arba „ne“."
    with pytest.raises(ToolError):
        conf.confirm()
    assert o.approved is None
    assert "paspausk galutinį" in say(conf, "taip, užsakyk")
    assert o.approved is not None


# ---------------- serveryje ----------------

def test_server_registers_tools_and_context(tmp_path):
    settings = make_settings(tmp_path)
    captured = {}

    class FakeBrain:
        context = None

        def handle(self, text):
            captured["context"] = self.context()
            from jarvis.brain import Reply

            return Reply("Gerai.")

    brain = FakeBrain()
    app = create_app(settings, brain=brain)
    client = TestClient(app)
    r = client.post("/command", json={"text": "parašyk Tomui laišką, kad vėluosiu"},
                    headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert "send_email" in captured["context"] and "request_purchase" in captured["context"]


# ---------------- apmokėjimo puslapių saugiklis ----------------

def test_checkout_click_blocked_until_spoken_yes():
    from jarvis.tools.computer import ComputerControl
    from jarvis.tools.desktop import Window

    class Desk:
        def __init__(self):
            self.win = Window(1, "Wolt – Pica Margarita - Google Chrome", 1, "chrome.exe", False)
            self.clicks = 0

        def foreground(self):
            return self.win

        def mouse_button(self, button, down):
            self.clicks += down

    clock = Clock()
    conf = Confirmations(clock=clock)
    orders = Orders(lambda u: None, conf, clock_s=clock)
    desk = Desk()
    pc = ComputerControl.__new__(ComputerControl)
    pc.desktop = desk
    pc.checkout_gate = orders.checkout_gate
    pc._check_checkout()  # restorano puslapis – galima dėti į krepšelį

    for title in ("Atsiskaitymas | Wolt - Google Chrome", "Checkout - Bolt Food - Google Chrome",
                  "Paysera - Google Chrome", "Swedbank – 3D Secure - Google Chrome", "Kasa – Barbora - Google Chrome"):
        desk.win = Window(1, title, 1, "chrome.exe", False)
        with pytest.raises(ToolError, match="request_purchase"):
            pc.act("click", 10, 10)
        with pytest.raises(ToolError):
            pc.act("key", text="enter")
    assert desk.clicks == 0

    # Ne naršyklė arba „kasa“ žodžio dalis – nesaugoma
    assert orders.checkout_gate(Window(1, "Checkout.py - VS Code", 1, "code.exe", False)) is None
    assert orders.checkout_gate(Window(1, "Kasačių pirkimas - Google Chrome", 1, "chrome.exe", False)) is None

    orders.request("2 picos", 24.5, "wolt")
    with pytest.raises(ToolError):
        conf.confirm()  # Claude pats patvirtinti negali
    assert orders.checkout_gate(desk.win) is not None
    say(conf, "taip")
    assert orders.checkout_gate(desk.win) is None
    clock.t += 200  # patvirtinimas galioja ribotą laiką
    assert orders.checkout_gate(desk.win) is not None


def test_server_wires_checkout_gate(tmp_path):
    from jarvis.tools import build_toolbox
    from jarvis.tools.launch_app import AppLauncher, load_allowlist

    settings = make_settings(tmp_path)
    toolbox = build_toolbox(AppLauncher(load_allowlist(settings.apps_file)), settings.sites_file)
    create_app(settings, brain=object(), toolbox=toolbox)
    assert toolbox.computer.checkout_gate is not None
