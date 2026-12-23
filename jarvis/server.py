"""FastAPI serveris. Kiekviena užklausa privalo turėti slaptažodį (Authorization: Bearer <JARVIS_TOKEN>)."""

from __future__ import annotations

import difflib
import os
import re
import secrets
import threading
import time
from typing import Literal

import anthropic
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .activity import Activity, doing_of
from .action_log import ActionLog
from .automations import Automations
from .backup import Backup
from .brain import Brain
from .brain_pro import ProBrain, ProBrainError
from .config import Settings, load_settings
from .daily import Daily
from .dashboard import Dashboard
from .errands import CalendarWriter, Contacts, Errands, Mailer, Orders
from .faces import FaceId, Greeter
from .files import FileFinder, default_roots
from .google import Calendar, Gmail, Google
from .guard import Guard, _camera_photos
from .initiative import Initiative, mail_importance
from .hud import HUD_FILE, STATES, StateHub, show_text_tool
from .jobs import JobWatcher
from .learned import LearnedCommands
from .notes import Notes
from .push import Ntfy, parse_kinds
from .pc_health import PcHealth, SystemProbe
from .personality import Personality
from .car import Car
from .phone import Phone
from .quick import QuickCommands
from .router import CommandRouter, drop_misheard_name
from .tools import build_toolbox
from .tools.base import ToolError, Toolbox
from .tools.launch_app import AppLauncher, load_allowlist
from .translate import LANGS, TranslateCommands, TranslateError, Translator, parse as parse_translate
from .tv import LgTv
from .updater import UpdateCommands, Updater
from .home_assistant import DoorbellWatcher, HomeAssistant
from .vacuum import Vacuum, VacuumWatcher
from .voice.assistant import NOT_HEARD, has_words, split_wake
from .voice.service import MAX_WAV_BYTES, BadAudio, VoiceService, read_wav


class CommandIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class CommandOut(BaseModel):
    reply: str
    actions: list[dict]
    # True – tą pačią komandą ką tik išgirdo ir įvykdė kitas įrenginys (telefonas ar kompiuteris).
    # Antrą kartą ji nevykdoma, o atsakymą jau pasakė pirmasis, tad šis turėtų patylėti.
    duplicate: bool = False
    # Atsakymo kalba, jei ne lietuvių (vertimas): klientas jį taria tos kalbos balsu (/speak su lang)
    lang: str | None = None
    # Gyvas vertimas: kalbos kodas („en“) – pradėti, „off“ – baigti
    interpret: str | None = None


class VoiceOut(CommandOut):
    text: str


class HearOut(BaseModel):
    text: str
    # Ar frazė prasideda „Jarvis“ (t. y. skirta Jarvis)
    addressed: bool
    # Komanda be „Jarvis“; tuščia, jei pasakyta tik „Jarvis“ (tada laukiama komandos atskirai)
    command: str
    # False – kalbėjo ne savininkas (balsas įrašytas ir nesutampa): frazė ignoruojama
    owner: bool = True


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    lang: str | None = Field(default=None, max_length=8)
    # Telefonas: suvienodinti garsumą („reply“), „Minutėlę.“ kol galvojama – tyliau („thinking“)
    level: Literal["reply", "thinking"] | None = None


class TranslateIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    to: str = Field(min_length=2, max_length=8)
    source: str = Field(default="auto", max_length=8)


class TranslateOut(BaseModel):
    text: str
    lang: str
    source: str


class InterpretOut(BaseModel):
    # Ką išgirdo ir kokia kalba; vertimas ir jo kalba. stop – pasakyta „baik vertimą“
    heard: str
    source: str
    text: str
    lang: str
    stop: bool = False


class NotifyIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    kind: str = Field(default="job", pattern="^[a-z_]{1,20}$")


class NotesOpsIn(BaseModel):
    ops: list[dict] = Field(default_factory=list, max_length=200)


class MemoryIn(BaseModel):
    add: list[str] = Field(default_factory=list, max_length=100)
    forget: list[str] = Field(default_factory=list, max_length=100)


class PhoneStatusIn(BaseModel):
    battery: int | None = Field(default=None, ge=0, le=100)
    charging: bool | None = None
    home: bool | None = None


class CarInfoIn(BaseModel):
    make: str | None = Field(default=None, max_length=60)
    model: str | None = Field(default=None, max_length=60)
    year: int | None = Field(default=None, ge=1950, le=2100)
    fuel_pct: float | None = Field(default=None, ge=0, le=100)
    range_km: float | None = Field(default=None, ge=0, le=5000)
    odometer_km: float | None = Field(default=None, ge=0, le=5_000_000)
    # OBDeleven (OBD-II iš variklio bloko)
    coolant_c: float | None = Field(default=None, ge=-60, le=200)
    rpm: float | None = Field(default=None, ge=0, le=20_000)
    speed_kmh: float | None = Field(default=None, ge=0, le=400)
    voltage: float | None = Field(default=None, ge=0, le=40)
    ambient_c: float | None = Field(default=None, ge=-60, le=80)
    dtc_count: int | None = Field(default=None, ge=0, le=127)


class CarLocationIn(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0, le=100_000)


class CarStatusIn(BaseModel):
    connected: bool
    info: CarInfoIn | None = None
    location: CarLocationIn | None = None


class PresenceIn(BaseModel):
    # Telefonas namų Wi-Fi tinkle (true) ar ne (false)
    home: bool


class OfferIn(BaseModel):
    accept: bool


class EnabledIn(BaseModel):
    enabled: bool


class HomeIn(BaseModel):
    action: str = Field(pattern="^[a-z_]{1,20}$")
    value: str = Field(default="", max_length=200)
    amount: int = Field(default=0, ge=0, le=100)


class SyncIn(BaseModel):
    # Kompiuterio atmintis, užrašai ir priminimai; if_hash – būsenos parašas iš /sync/pull
    state: dict
    if_hash: str = Field(max_length=64)


class StateIn(BaseModel):
    state: str = Field(pattern="^(" + "|".join(STATES) + ")$")
    text: str = Field(default="", max_length=2000)
    duration_ms: int | None = Field(default=None, ge=0, le=600_000)


# Per tiek sekundžių ta pati komanda iš kito įrenginio laikoma tuo pačiu pasakymu
DUPLICATE_WINDOW_S = 8.0
# Kiek panašūs turi būti du skirtingų įrenginių tekstai, kad laikytume juos tuo pačiu sakiniu
SIMILAR_RATIO = 0.7
# Kompiuterio balso klientas (jarvis.voice): HUD būseną „kalbu“ praneša pats, kai pradeda groti garsą
VOICE_SOURCE = "voice"


def _norm(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower()).strip()


class DuplicateGuard:
    """Telefonas ir kompiuteris dažnai išgirsta tą patį „Jarvis, paleisk Raid“.
    Pirmas vykdo, antras (iš kito šaltinio) palaukia jo rezultato ir gauna jį pažymėtą duplicate."""

    def __init__(self, window_s: float = DUPLICATE_WINDOW_S, clock=time.monotonic):
        self.window_s = window_s
        self.clock = clock
        self._lock = threading.Lock()
        self._recent: dict[str, dict] = {}

    def claim(self, text: str, source: str) -> dict | None:
        """None – vykdykite patys (ir vėliau kvieskite done). Kitaip – pirmojo įrašas, kurio laukti."""
        key, now = _norm(text), self.clock()
        with self._lock:
            for k in [k for k, e in self._recent.items() if now - e["at"] > self.window_s]:
                del self._recent[k]
            entry = self._recent.get(key)
            if entry and entry["source"] != source:
                return entry
            # Tas pats sakinys, kurį vienas įrenginys užrašė kreivai („Pagliauas ka Raid“ ir „Paleisk Raid“)
            for k, e in self._recent.items():
                if e["source"] != source and difflib.SequenceMatcher(None, k, key).ratio() >= SIMILAR_RATIO:
                    return e
            self._recent[key] = {"at": now, "source": source, "done": threading.Event(), "out": None}
            return None

    def done(self, text: str, source: str, out: "CommandOut | None") -> None:
        with self._lock:
            entry = self._recent.get(_norm(text))
            if entry and entry["source"] == source:
                entry["out"] = out
                entry["done"].set()


# Puslapis be slaptažodžio: jame nėra jokių duomenų, o slaptažodį jis klausia pats
# ir siunčia jį su kiekviena /events ir /command užklausa.
PUBLIC_PATHS = {"/hud", "/favicon.ico"}
# HUD kortelės ikonėlė: be jos naršyklė vis klausdavo /favicon.ico ir žurnale kaupėsi „auth_failed“
FAVICON_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><circle cx="16" cy="16" r="14" '
               'fill="#04121c" stroke="#38d6ff" stroke-width="3"/><circle cx="16" cy="16" r="5" fill="#9ff0ff"/></svg>')
# POST užklausos, kurios nėra žmogaus veikla (telefonas kas minutę praneša buvimą namie, skriptų pranešimai)
PASSIVE_POSTS = {"/presence", "/notify", "/phone/status", "/car/status"}


def _build_errands(settings: Settings, toolbox: Toolbox, daily: Daily, log: ActionLog) -> Errands:
    """Laiškai, kalendoriaus įvykiai ir užsakymai su tais pačiais „Ar tikrai?“ patvirtinimais kaip ir kiti įrankiai."""
    from .tools.chrome import _default_open, check_url
    from .tools.confirm import Confirmations

    confirmations = getattr(toolbox, "confirmations", None)
    if confirmations is None:
        confirmations = Confirmations()
        toolbox.confirmations = confirmations
        toolbox.extra.setdefault("confirm_action", confirmations.tool())
        toolbox.matchers.append(confirmations)
    chrome = getattr(toolbox, "chrome", None)
    open_url = chrome.open if chrome is not None else (lambda url: _default_open(check_url(url)))
    data_dir = settings.data_dir or settings.log_file.parent / "data"
    google = daily.google
    gmail = google.gmail if google is not None else Gmail(settings.gmail_address, settings.gmail_app_password)
    calendar = google.calendar if google is not None else None
    mailer = Mailer(gmail, Contacts(data_dir / "contacts.json"), confirmations, open_url, log_actions=log)
    writer = CalendarWriter(settings.calendar_script_url, settings.calendar_script_key, confirmations, open_url,
                            data_dir, calendar=calendar, mailer=mailer, now=daily.now, log_actions=log)
    orders = Orders(open_url, confirmations, settings.city, log_actions=log)
    computer = getattr(toolbox, "computer", None)
    if computer is not None:
        # Galutinis „Užsakyti“ ar „Apmokėti“ paspaudimas užblokuotas kode, kol vartotojas nepasakė „taip“
        computer.checkout_gate = orders.checkout_gate
    return Errands(mailer, writer, orders)


def create_app(
    settings: Settings,
    brain=None,
    log: ActionLog | None = None,
    launcher: AppLauncher | None = None,
    hub: StateHub | None = None,
    voice: VoiceService | None = None,
    toolbox: Toolbox | None = None,
    daily: Daily | None = None,
    google: Google | None = None,
    vacuum: Vacuum | None = None,
    tv: LgTv | None = None,
    notes: Notes | None = None,
    files: FileFinder | None = None,
    jobs: JobWatcher | None = None,
    translator: Translator | None = None,
    health: PcHealth | None = None,
    guard: Guard | None = None,
    automations: Automations | None = None,
    personality: Personality | None = None,
    faces: FaceId | None = None,
    greeter: Greeter | None = None,
    backup: Backup | None = None,
    updates: UpdateCommands | None = None,
    phone: Phone | None = None,
    home: HomeAssistant | None = None,
    car: Car | None = None,
) -> FastAPI:
    hub = hub or StateHub()
    # Debesies serveris (JARVIS_ROLE=cloud): veikia ir išjungus kompiuterį, bet kompiuterio valdyti negali
    in_cloud = settings.role == "cloud"
    if in_cloud and launcher is None:
        from .cloud import offline_launcher

        launcher = offline_launcher(load_allowlist(settings.apps_file))
    if in_cloud and toolbox is None:
        from .tools.chrome import load_sites

        toolbox = Toolbox(launcher, [], load_sites(settings.sites_file))
    doing = Activity()  # ką Jarvis dabar daro (balsu sakoma, kol laukiama atsakymo)
    dup_guard = DuplicateGuard()
    command_source = {"last": VOICE_SOURCE}  # kas davė paskutinę komandą (kompiuterio balsas ar telefonas)
    voice = voice or VoiceService()
    log = log or ActionLog(settings.log_file)
    launcher = launcher or AppLauncher(load_allowlist(settings.apps_file))
    toolbox = toolbox or build_toolbox(launcher, settings.sites_file)
    # Ilgesnis tekstas (vertimas, perskaitytas ekranas) rodomas HUD, balsu – tik esmė
    toolbox.extra.setdefault("show_text_on_hud", show_text_tool(hub))
    # Atmintis, priminimai, orai ir laikas: įrankiai Claude'ui ir greitos komandos be AI
    if google is None and daily is None:
        google = Google(
            Calendar(list(settings.calendar_ics)),
            Gmail(settings.gmail_address, settings.gmail_app_password, settings.gmail_primary_only),
            remind_minutes=settings.calendar_remind_min,
            mail_check_minutes=settings.gmail_check_min,
        )
    daily = daily or Daily(settings.data_dir or settings.log_file.parent / "data", settings.city,
                           settings.morning_at, log=log, google=google)
    for t in daily.tools():
        toolbox.extra.setdefault(t.name, t)
    # Laiškų siuntimas, įvykių kūrimas ir užsakymai: siuntimas ir pirkimas – tik vartotojui pasakius „taip“
    errands = _build_errands(settings, toolbox, daily, log)
    for t in errands.tools():
        toolbox.extra.setdefault(t.name, t)
    router = CommandRouter(launcher, log, toolbox, QuickCommands(toolbox.sites, toolbox.matchers))
    router.daily = daily
    # Xiaomi siurblys: „įjunk siurblį“, „siurbly, grįžk į bazę“ (neprijungtas – pasako, ką nustatyti)
    vacuum = vacuum or Vacuum(settings.vacuum_ip, settings.vacuum_token, settings.vacuum_name,
                              settings.data_dir or settings.log_file.parent / "data")
    # LG televizorius: „įjunk televizorių“, „televizorius garsiau“, „YouTube televizoriuje …“
    tv = tv or LgTv(settings.tv_ip, settings.tv_mac, settings.tv_key,
                    settings.data_dir or settings.log_file.parent / "data", settings.tv_kind,
                    accounts=settings.tv_youtube_accounts, go3_profiles=settings.tv_go3_profiles,
                    go3_channels=settings.tv_go3_channels)
    if isinstance(tv, LgTv):
        tv.announcer = daily.announcer  # „Televizorius neįsijungė“, jei į įjungimo signalą neatsiliepia
    data_dir = settings.data_dir or settings.log_file.parent / "data"
    if not in_cloud and settings.tv_ip and isinstance(tv, LgTv) and tv.player is None and \
            os.environ.get("JARVIS_TV_YOUTUBE_LINK", "1").strip().lower() not in ("0", "ne", "false"):
        # YouTube ryšys su televizoriumi: Jarvis žino, kas groja, ir paleidžia video, jei nuoroda praleista
        from .yt_screen import YouTubeScreen

        tv.player = YouTubeScreen(data_dir / "youtube_screen.json", tv.ip)
        tv.player.start()
    # Kompiuterio būklė („kaip kompiuteris?“) ir įspėjimai fone (diskas, temperatūra, baterija, Defender)
    health = health or PcHealth(SystemProbe(settings.health_lhm_url), daily.announcer, log,
                                settings.health_check_min, settings.health_cpu_max, settings.health_gpu_max,
                                settings.health_disk_min_gb)
    # Apsaugos režimas („įjunk apsaugą“): paliestas kompiuteris -> kameros nuotrauka į telefoną
    guard = guard or Guard(data_dir, daily.announcer, log, settings.guard_delay_s, settings.guard_lock,
                           camera=lambda: _camera_photos(settings.camera_index))
    # Telefonas skydelyje: ar programėlė prisijungusi, baterija, „Rasti telefoną“
    phone = phone or Phone(data_dir / "phone.json", daily.announcer)
    # Mašina (Android Auto per telefoną): ar važiuojama, kur pastatyta, kuras ir rida, jei mašina praneša
    car = car or Car(data_dir / "car.json", settings.car_name)
    # Home Assistant: šviesos, šildymas, žaliuzės, spynos, kameros („įjunk šviesą virtuvėje“, „šildymas 21“)
    home = home or HomeAssistant(settings.ha_url, settings.ha_token, data_dir)
    # Debesyje siurblio, televizoriaus ir kompiuterio nepasiekiame: juos valdo kompiuteris arba telefonas namie.
    # Home Assistant debesyje veikia, jei jo adresas pasiekiamas iš interneto (pvz. Nabu Casa).
    if in_cloud:
        for t in (phone.tool(), home.tool(), car.tool()):
            toolbox.extra.setdefault(t.name, t)
        router.home = [home]
    else:
        for t in (vacuum.tool(), tv.tool(), health.tool(), guard.tool(), phone.tool(), home.tool(), car.tool()):
            toolbox.extra.setdefault(t.name, t)
        router.home = [vacuum, tv, guard, health, home]
    from .clarify import Clarifier

    # Pasitikslinimai: „Kompiuteryje ar televizoriuje?“ (tik jei televizorius nustatytas), „Ar norėjai ...?“
    router.clarifier = Clarifier(tv if getattr(tv, "configured", False) else None)
    # Užrašai ir sąrašai (bendri su telefonu), failų paieška ir ilgų darbų stebėjimas
    notes = notes or Notes(data_dir / "notes.json")
    files = files or FileFinder(default_roots(settings.file_dirs))
    jobs = jobs or JobWatcher(daily.announcer, launcher=launcher)
    for t in (*notes.tools(), files.tool(), *jobs.tools()):
        toolbox.extra.setdefault(t.name, t)
    if router.quick is not None:
        router.quick.matchers[:0] = [notes, files, jobs]
    # Pranešimai į telefoną: programėlė skaito /announcements; papildomai – ntfy.sh, jei nustatyta
    # Charakteris (humoras pagal nuotaiką) ir veido atpažinimas („išmok mano veidą“ -> pasisveikina prisėdus)
    personality = personality or Personality(settings.humor, settings.owner_name)
    router.personality = personality
    faces = faces or FaceId(data_dir, log=log, camera_index=settings.camera_index)
    if not in_cloud:
        toolbox.extra.setdefault("face_id", faces.tool())
        router.early.append(faces)
    # Mokymasis: kreivai išgirstos komandos, kurias Claude du kartus vienodai suprato, vykdomos iškart
    learned = LearnedCommands(data_dir / "learned_commands.json", log)
    toolbox.extra.setdefault("learned_commands", learned.tool())
    router.early.append(learned)
    router.learned = learned
    greeter = greeter or Greeter(faces, personality, daily.announcer, guard, log,
                                 away_s=settings.greet_away_min * 60, enabled=settings.face_greet)
    if settings.ntfy_topic:
        daily.announcer.listeners.append(Ntfy(settings.ntfy_topic, settings.ntfy_server, parse_kinds(settings.ntfy_kinds)))
    vacuum_watch = VacuumWatcher(vacuum, daily.announcer)
    vacuum.on_command = vacuum_watch.poke
    # Durų skambutis per Home Assistant: „Kažkas skambina į duris.“ + durų kameros nuotrauka telefone
    doorbell = DoorbellWatcher(home, daily.announcer, settings.ha_doorbell, settings.ha_door_camera)
    # Ekrano skydelis (HUD): orai, kalendorius, priminimai, užrašai, kompiuteris ir įrenginiai vienoje vietoje
    dashboard = Dashboard(daily, notes, health, vacuum, tv, guard, phone=phone, car=car)
    # Vertėjas: „kaip angliškai ...“, „vertimo režimas“ (nemokamai, be rakto)
    translator = translator or Translator()
    router.translator = TranslateCommands(translator, log)
    if brain is None:
        if settings.brain == "api":
            brain = Brain(anthropic.Anthropic(), settings.model, launcher, log, toolbox)
        else:
            # Claude laikomas paleistas tarp komandų (~2,5 s greičiau); JARVIS_PRO_KEEP_ALIVE=0 – kaip anksčiau
            keep = os.environ.get("JARVIS_PRO_KEEP_ALIVE", "1").strip().lower() not in ("0", "ne", "false")
            brain = ProBrain(launcher, log, settings.model, toolbox, persistent=keep)
    initiative: Initiative | None = None  # sukuriama žemiau (reikia automatizacijų)
    cloud_note = ""
    if in_cloud:
        from .cloud import CLOUD_CONTEXT

        cloud_note = CLOUD_CONTEXT + "\n\n"
    try:
        brain.context = lambda: (cloud_note + personality.context() + "\n\n" + daily.context() + "\n\n"
                                 + errands.context() + "\n\n" + notes.context()
                                 + ("\n\n" + initiative.context() if initiative is not None else ""))
        if hasattr(brain, "status"):
            brain.status = lambda text: hub.publish("thinking", text)
        if hasattr(brain, "activity"):
            brain.activity = doing.set  # balso klientas pasako: „Ieškau internete.“
        if hasattr(brain, "late"):
            # Rezultatas pasakytas iškart, bet Claude po to dar ką nors atliko: praneša tam, kas davė komandą
            brain.late = lambda text: daily.announcer.add(text, kind="late", only=command_source["last"])
    except AttributeError:
        pass

    # Automatizacijos: „kai išeinu iš namų, įjunk siurblį“, „kasdien 22:00 pasiūlyk nakties režimą“.
    # Komandos vykdomos taip pat, kaip pasakytos balsu (be AI, o jei neatpažintos – per Claude).
    def run_automation_command(text: str) -> str:
        log.write("automation_command", text=text)
        reply = router.handle(text)
        if reply is None:
            reply = brain.handle(text)
        return reply.text

    automations = automations or Automations(
        data_dir / "automations.json", daily.announcer, config_path=settings.automations_file, log=log,
        leave_delay_s=settings.leave_after_min * 60,
    )
    automations.execute = run_automation_command
    router.offers = automations
    if not in_cloud:  # automatizacijos (išėjimas iš namų, laikas) gyvena kompiuteryje
        router.automations = automations
        toolbox.extra.setdefault("automation", automations.tool())
    # Atsarginės kopijos („padaryk atsarginę kopiją“) ir paties Jarvio atnaujinimas („Jarvis, atsinaujink“)
    backup = backup or Backup(data_dir, settings.backup_password, settings.backup_repo, settings.backup_token,
                              settings.backup_dir, settings.backup_hours, announcer=daily.announcer, log_=log)
    updates = updates or UpdateCommands(Updater(data_dir))
    if not in_cloud:  # debesies serverį atnaujina platforma (naujas Docker vaizdas), ne „Jarvis, atsinaujink“
        for t in (backup.tool(), updates.tool()):
            toolbox.extra.setdefault(t.name, t)
        router.early += [updates, backup]

    # Iniciatyva: pasiūlymai pagal įpročius („Paprastai tokiu metu įjungi televizorių. Įjungti?“), pomėgius ir
    # kalendorių („Po 20 min. prasideda Žalgiris“), gimtadieniai iš atminties ir svarbūs laiškai
    def run_offered_tool(name: str, args: dict, phrase: str) -> str:
        from .brain import run_tool

        result, is_error, entry = run_tool(toolbox, name, args)
        entry["via"] = "initiative"
        log.write("tool_call", request=phrase, **entry)
        return f"Atsiprašau, {result}" if is_error else str(result)

    initiative = Initiative(
        data_dir, settings.log_file, daily.memory, propose=automations.propose, announcer=daily.announcer,
        run_tool=run_offered_tool, now=daily.now, home=lambda: automations.presence.home,
        calendar=daily.google.calendar if daily.google is not None else None,
        tv_ready=lambda: bool(getattr(tv, "configured", False)), lead_min=settings.interest_lead_min,
        enabled=settings.initiative, log=log, notes=notes, reminders=daily.reminders,
    )
    notes.offer_reminder = initiative.offer_note
    toolbox.extra.setdefault("initiative", initiative.tool())
    router.early.append(initiative)
    if daily.google is not None:
        daily.google.important = lambda m: mail_importance(daily.memory, m.sender, m.subject)
        daily.google.important_only = settings.gmail_important_only
    if settings.review_at.lower() not in ("off", "0", "ne", "no"):
        from .review import CommandReview, parse_at

        # Kas vakarą: nepavykusios dienos komandos -> data/command_review/ ir santrauka telefonui
        # Pakartojus pavykusios frazės išmokstamos, o visi atvejai kas vakarą patikrinami iš naujo (regresijos)
        review = CommandReview(settings.log_file, data_dir / "command_review", daily.announcer,
                               parse_at(settings.review_at), daily.now, learned=learned, recognize=router.recognize)
        daily.scheduler.extra.append(review.tick)
    cloud_hub = None
    if in_cloud:
        from .cloud import CloudHub

        # Kol kompiuteris įjungtas, priminimus sako jis; debesis juos siunčia telefonui tik be kompiuterio
        cloud_hub = CloudHub(data_dir, daily.memory, notes, daily.reminders)
        cloud_hub.silence_while_pc_online(daily)
    elif settings.cloud_url:
        from .cloud import CloudSync

        # Kompiuteris kas minutę pasiima debesyje padarytus pakeitimus ir nusiunčia savo atmintį, užrašus, priminimus
        CloudSync(settings.cloud_url, settings.cloud_token, daily.memory, notes, daily.reminders, log).start()
    daily.scheduler.start()
    doorbell.start()  # Home Assistant durų skambutis (debesyje – jei HA pasiekiamas iš interneto)
    if daily.google is not None:
        daily.google.start()
    if not in_cloud:
        # Kompiuterio darbai: debesyje nėra nei siurblio tinklo, nei kameros, nei Windows
        vacuum_watch.start()
        jobs.start()
        health.start()
        guard.start()
        automations.start()
        initiative.start()  # įpročių pasiūlymai, pomėgiai, gimtadieniai
        greeter.start()
        backup.start()

    # Jokių /docs ar /openapi.json: serveris neatskleidžia savo struktūros be slaptažodžio
    app = FastAPI(title="Jarvis", docs_url=None, redoc_url=None, openapi_url=None)

    # Ar Jarvis dabar kuo nors užsiėmęs: prižiūrėtojas (python -m jarvis.run) neperkrauna vidury pokalbio
    activity = {"last": time.monotonic(), "inflight": 0}

    @app.middleware("http")
    async def track_activity(request: Request, call_next):
        if request.method != "POST" or request.url.path in PASSIVE_POSTS:
            return await call_next(request)
        activity["inflight"] += 1
        activity["last"] = time.monotonic()
        try:
            return await call_next(request)
        finally:
            activity["inflight"] -= 1
            activity["last"] = time.monotonic()

    @app.get("/activity")
    def get_activity() -> dict:
        now = time.monotonic()
        stuck = now - hub.changed_at > 600  # „kalbu“ be pabaigos (klientas dingo) – nelaikome užimtu
        busy = activity["inflight"] > 0 or (hub.current.get("state") != "idle" and not stuck)
        # + ką Jarvis dabar daro ({"seq": n, "text": "Ieškau internete."}, tuščia – tik galvoja): balso klientas
        # tai pasako, kol laukiama atsakymo. Anksčiau tai buvo antras /activity maršrutas, kurio FastAPI
        # niekada nepasiekdavo (laimi pirmas), todėl Jarvis visada sakydavo tik „Galvoju.“
        out = {"busy": busy, "idle_s": round(now - max(activity["last"], hub.changed_at), 1), **doing.snapshot()}
        if out.get("text"):  # telefonas frazių sąrašų neturi: siunčiame šio veiksmo variantus
            d = doing_of(out["text"])
            out["phrases"] = {"say": list(d.say), "again": list(d.again), "still": list(d.still)}
        return out

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        if request.method == "GET" and request.url.path in PUBLIC_PATHS:
            return await call_next(request)
        header = request.headers.get("authorization", "")
        if request.method == "GET" and request.url.path == "/health" and not header:
            # Naršyklėje (be slaptažodžio) galima patikrinti, ar serveris veikia. Telefonas siunčia
            # slaptažodį – jam neteisingas vis tiek grąžina 401, todėl ryšio patikra telefone lieka tikra.
            return await call_next(request)
        scheme, _, given = header.partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(given.encode(), settings.token.encode()):
            client = request.client.host if request.client else "?"
            log.write("auth_failed", path=request.url.path, client=client)
            return JSONResponse({"detail": "Neteisingas arba trūkstamas slaptažodis"}, status_code=401)
        if source_of(request) == "phone":
            phone.seen()  # programėlė gyva: HUD rodo telefoną kaip prisijungusį
        return await call_next(request)

    def get_brain() -> Brain:
        return brain

    @app.get("/health")
    def health_check() -> dict:
        return {"status": "ok"}

    if cloud_hub is not None:
        @app.get("/sync/pull")
        def sync_pull() -> dict:
            return cloud_hub.pull()

        @app.post("/sync/push")
        def sync_push(body: SyncIn) -> dict:
            if not cloud_hub.push(body.state, body.if_hash):
                raise HTTPException(status.HTTP_409_CONFLICT, "Debesyje yra naujų pakeitimų: pirma /sync/pull")
            return {"ok": True}

    def run_command(text: str, b, announce: bool = True) -> CommandOut:
        """announce=False – kompiuterio balso klientas pats praneš „kalbu“, kai garsas tikrai prasidės
        (kitaip HUD rodydavo „kalbu“ dar ~5 s, kol balsas buvo įgarsinamas)."""
        text = drop_misheard_name(text)
        log.write("command", text=text)
        started = time.monotonic()  # kiek užtrunka atsakymas – žurnale matosi lėtos komandos
        personality.observe(text)
        dashboard.expire("devices", "calendar")
        reply = router.handle(text)
        if reply is not None:
            log.write("reply", text=text, reply=reply.text, via="router", ms=round((time.monotonic() - started) * 1000))
            if announce:
                hub.publish("speaking", reply.text)
            remember_turn(text, reply.text)
            return CommandOut(reply=reply.text, actions=reply.actions, lang=reply.lang, interpret=reply.interpret)
        hub.publish("thinking")
        try:
            reply = b.handle(text)
        except ProBrainError as exc:
            log.write("claude_error", text=text, error="ProBrainError", message=str(exc))
            hub.publish("error", "Claude klaida")
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Claude (Pro planas) klaida: {exc}") from exc
        except anthropic.APIError as exc:
            message = getattr(exc, "message", str(exc))
            log.write("claude_error", text=text, error=type(exc).__name__, message=message)
            hub.publish("error", _explain(exc, message))
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, _explain(exc, message)) from exc
        log.write("reply", text=text, reply=reply.text, via=settings.brain, ms=round((time.monotonic() - started) * 1000),
                  model=getattr(b, "answered_by", "") or settings.model)
        learned.observe(text, reply.actions)
        if announce:
            hub.publish("speaking", reply.text)
        remember_turn(text, reply.text)
        return CommandOut(reply=reply.text, actions=reply.actions)

    def remember_turn(text: str, reply: str) -> None:
        try:
            daily.memory.add_turn(text, reply)
        except OSError as exc:  # atmintis neturi sugadinti atsakymo
            log.write("memory_error", message=str(exc))

    def run_once(text: str, b, source: str) -> CommandOut:
        first = dup_guard.claim(text, source)
        if first is not None:
            log.write("duplicate", text=text, source=source, first=first["source"])
            first["done"].wait(timeout=180)
            out = first["out"]
            return CommandOut(reply=out.reply if out else "", actions=[], duplicate=True,
                              lang=out.lang if out else None, interpret=out.interpret if out else None)
        out = None
        command_source["last"] = source
        doing.reset()
        try:
            out = run_command(text, b, announce=source != VOICE_SOURCE)
            return out
        finally:
            dup_guard.done(text, source, out)

    def source_of(request: Request) -> str:
        return (request.headers.get("x-jarvis-source") or "pc").strip().lower()[:20]

    @app.post("/command", response_model=CommandOut, response_model_exclude_none=True)
    def command(body: CommandIn, request: Request, b: Brain = Depends(get_brain)) -> CommandOut:
        return run_once(body.text, b, source_of(request))

    async def read_audio(request: Request):
        data = await request.body()
        if len(data) > MAX_WAV_BYTES:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Įrašas per ilgas")
        try:
            return read_wav(data)
        except BadAudio as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    async def transcribe(audio, wake: bool = False) -> str:
        try:
            hear = getattr(voice, "transcribe_wake", voice.transcribe) if wake else voice.transcribe
            return await run_in_threadpool(hear, audio)
        except ImportError as exc:
            hub.publish("idle")
            raise HTTPException(
                status.HTTP_501_NOT_IMPLEMENTED, "Balso paketai neįdiegti: pip install -r requirements-voice.txt"
            ) from exc

    @app.post("/hear", response_model=HearOut)
    async def hear(request: Request) -> HearOut:
        """Telefono pažadinimas žodžiu „Jarvis“: frazė (WAV) -> tekstas ir ar ji skirta Jarvis.
        Nieko nevykdo ir nekeičia HUD: telefonas siunčia čia kiekvieną išgirstą frazę."""
        audio = await read_audio(request)
        follow_up = request.query_params.get("follow_up") == "1"
        text = await transcribe(audio, wake=not follow_up)
        command = split_wake(text) if text else None
        if command is None and not (follow_up and text and has_words(text)):
            return HearOut(text=text, addressed=False, command="")
        # Tik savininko balsas (jei įrašytas): televizorius ar svečiai Jarvis nepažadina
        if not await run_in_threadpool(voice.is_owner, audio):
            log.write("not_owner", text=text, source=source_of(request))
            return HearOut(text=text, addressed=False, command="", owner=False)
        # Antra patikra reikalinga tik kai balso patikra neįjungta: savininko balsas (pvz. 0,69) jau įrodo, kad
        # tai ne triukšmas ar TV, o patikra be užuominos kartais atmesdavo tikrą „Hei Jarvis“
        if (command is not None and not follow_up and not voice.owner_verified()
                and not await run_in_threadpool(voice.confirm_wake, audio)):
            # „Jarvis“ girdisi tik su užuomina: tikriausiai triukšmas ar TV, ne kvietimas
            log.write("hear_rejected", text=text, source=source_of(request))
            return HearOut(text=text, addressed=False, command="")
        log.write("hear", text=text, source=source_of(request))
        if command is None:  # pokalbio tęsinys be „Jarvis“
            return HearOut(text=text, addressed=True, command=text)
        return HearOut(text=text, addressed=True, command=command if has_words(command) else "")

    @app.post("/second-ear")
    async def second_ear(request: Request) -> dict:
        """Kompiuterio balso klientas: lietuviškas modelis „Jarvis“ neišgirdo – ar girdi įprastas Whisper?
        Vienas modelis serveryje aptarnauja ir kompiuterį, ir telefoną (dviem vaizdo atminties neužtektų)."""
        audio = await read_audio(request)
        try:
            return {"heard": await run_in_threadpool(voice.second_opinion, audio)}
        except ImportError:
            return {"heard": None}

    @app.delete("/second-ear")
    async def release_second_ear() -> dict:
        await run_in_threadpool(voice.release_second)
        return {"ok": True}

    @app.post("/voice", response_model=VoiceOut, response_model_exclude_none=True)
    async def voice_command(request: Request, b: Brain = Depends(get_brain)) -> VoiceOut:
        """Įrašas (WAV 16 kHz mono 16-bit, Content-Type: audio/wav) -> atpažintas tekstas ir atsakymas."""
        audio = await read_audio(request)
        hub.publish("thinking")
        text = await transcribe(audio)
        log.write("voice", text=text, seconds=round(audio.size / 16000, 1))
        if not text:
            hub.publish("speaking", NOT_HEARD)
            return VoiceOut(text="", reply=NOT_HEARD, actions=[])
        out = await run_in_threadpool(run_once, text, b, source_of(request))
        return VoiceOut(text=text, **out.model_dump())

    @app.post("/speak")
    async def speak(body: SpeakIn) -> Response:
        """Tekstas -> MP3 su Jarvis balsu (audio/mpeg)."""
        lang = body.lang if body.lang in LANGS else None
        try:
            if body.level:
                mp3 = await run_in_threadpool(voice.synthesize, body.text, lang, body.level)
            else:
                mp3 = await run_in_threadpool(voice.synthesize, body.text, lang)
        except ImportError as exc:
            raise HTTPException(
                status.HTTP_501_NOT_IMPLEMENTED, "Balso paketai neįdiegti: pip install -r requirements-voice.txt"
            ) from exc
        except Exception as exc:  # Edge balsui reikia interneto
            log.write("tts_error", error=type(exc).__name__, message=str(exc))
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Nepavyko įgarsinti (ar yra internetas?)") from exc
        voice_id = await run_in_threadpool(voice.voice_id)
        # ASCII antraštė: telefonas, pamatęs kitą balsą, išmeta senus išsaugotus atsakymus
        headers = {"X-Jarvis-Voice": voice_id.encode("ascii", "replace").decode()} if voice_id else None
        return Response(mp3, media_type="audio/mpeg", headers=headers)

    @app.get("/voice/phone")
    async def phone_voice() -> dict:
        """Kompiuterio Gemini balso nustatymai telefonui (per Tailscale su slaptažodžiu, kaip /home/devices),
        kad išjungus kompiuterį telefonas kalbėtų tuo pačiu balsu tiesiai per Gemini."""
        try:
            return await run_in_threadpool(voice.phone_voice)
        except Exception as exc:  # balso nustatymų klaida (pvz. trūksta rakto) – telefonas lieka prie savo
            log.write("tts_error", error=type(exc).__name__, message=str(exc))
            return {"engine": "edge"}

    def translate_or_502(text: str, to: str, source: str = "auto") -> tuple[str, str]:
        try:
            return translator.translate(text, to, source)
        except TranslateError as exc:
            log.write("translate_error", message=str(exc))
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Nepavyko išversti: {exc}") from exc

    @app.post("/translate", response_model=TranslateOut)
    def translate(body: TranslateIn) -> TranslateOut:
        """Tekstas -> vertimas (nemokamai, be rakto)."""
        if body.to not in LANGS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Nežinoma kalba: {body.to}")
        out, source = translate_or_502(body.text, body.to, body.source)
        return TranslateOut(text=out, lang=body.to, source=source)

    @app.post("/interpret", response_model=InterpretOut)
    async def interpret(request: Request, to: str = "en") -> InterpretOut:
        """Gyvas vertimas: frazė (WAV) lietuviškai -> vertimas į `to`, frazė `to` kalba -> į lietuvių."""
        if to not in LANGS or to == "lt":
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Netinkama kalba: {to}")
        audio = await read_audio(request)
        try:
            heard, source = await run_in_threadpool(voice.transcribe_between, audio, ("lt", to))
        except ImportError as exc:
            raise HTTPException(
                status.HTTP_501_NOT_IMPLEMENTED, "Balso paketai neįdiegti: pip install -r requirements-voice.txt"
            ) from exc
        if not heard or not has_words(heard):
            return InterpretOut(heard="", source=source, text="", lang=to)
        if source == "lt":
            cmd = parse_translate(heard)
            if cmd is not None and cmd.interpret == "off":
                log.write("interpret", heard=heard, stop=True)
                return InterpretOut(heard=heard, source=source, text="Baigiu vertimą.", lang="lt", stop=True)
        target = to if source == "lt" else "lt"
        out, _ = await run_in_threadpool(translate_or_502, heard, target, source)
        log.write("interpret", heard=heard, source=source, text=out, lang=target)
        hub.publish("speaking", out)
        return InterpretOut(heard=heard, source=source, text=out, lang=target)

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(FAVICON_SVG, media_type="image/svg+xml", headers={"Cache-Control": "max-age=86400"})

    @app.get("/hud")
    def hud_page() -> FileResponse:
        return FileResponse(HUD_FILE, media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/hud/data")
    def hud_data() -> dict:
        """Skydelio duomenys: orai, kalendorius, priminimai, užrašai, kompiuterio būklė ir įrenginiai."""
        return dashboard.snapshot()

    @app.get("/events")
    async def events() -> StreamingResponse:
        queue = hub.subscribe()
        return StreamingResponse(
            hub.stream(queue),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/state")
    def get_state() -> dict:
        return hub.current

    @app.post("/state")
    def set_state(body: StateIn) -> dict:
        hub.publish(body.state, body.text, body.duration_ms)
        return hub.current

    @app.get("/announcements")
    def announcements(request: Request, after: int = 0) -> dict:
        """Priminimai ir rytinė santrauka, kuriuos balso klientas (laptopas ar telefonas) turi ištarti.
        Klientas kas kelias sekundes klausia su paskutiniu gautu id. Pasisveikinimai skirti tik kompiuteriui."""
        return daily.announcer.since(after, source_of(request))

    @app.post("/notify")
    def notify(body: NotifyIn) -> dict:
        """Pranešimas iš skripto ar programos (pvz. `python -m jarvis.done`): Jarvis pasako jį ir parodo telefone."""
        log.write("notify", text=body.text, kind=body.kind)
        return daily.announcer.add(body.text, kind=body.kind)

    @app.get("/notes")
    def get_notes() -> dict:
        """Užrašai ir sąrašai telefonui."""
        return notes.state()

    @app.post("/notes/ops")
    def notes_ops(body: NotesOpsIn) -> dict:
        """Telefono pakeitimai (pažymėta, pridėta, ištrinta), taip pat susikaupę be ryšio. Grąžina naują būseną."""
        log.write("notes_ops", count=len(body.ops))
        return notes.apply(body.ops)

    @app.get("/memory")
    def get_memory() -> dict:
        """Ką Jarvis įsiminė apie vartotoją: telefonas šiuos faktus žino ir be kompiuterio."""
        return {"facts": daily.memory.all_facts(), "groups": daily.memory.grouped()}

    @app.get("/habits")
    def get_habits() -> dict:
        """Pastebėti įpročiai ir ar Jarvis pats siūlo (iniciatyva)."""
        return initiative.snapshot()

    @app.post("/memory")
    def post_memory(body: MemoryIn) -> dict:
        """Telefone be kompiuterio įsiminti ir pamiršti faktai. Grąžina visus faktus."""
        log.write("memory_sync", added=len(body.add), forgotten=len(body.forget))
        return {"facts": daily.memory.sync(body.add, body.forget)}

    @app.get("/home/devices")
    def home_devices() -> dict:
        """Siurblio ir televizoriaus nustatymai telefonui, kad jis juos valdytų ir be kompiuterio (namų Wi-Fi)."""
        return {"vacuum": vacuum.export(), "tv": tv.export()}

    devices = {"vacuum": vacuum, "tv": tv}

    @app.post("/home/{device}")
    def home_control(device: str, body: HomeIn) -> dict:
        """Siurblys ar televizorius iš bet kur (telefonas per Tailscale): kompiuteris valdo juos namų tinkle."""
        if device not in devices:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Įrenginiai: vacuum, tv")
        args: dict = {"action": body.action}
        if device == "tv":
            args.update(value=body.value, amount=body.amount)
        name = "vacuum" if device == "vacuum" else "lg_tv"
        try:
            text = toolbox.run(name, args)
        except ToolError as exc:
            log.write("home_control", device=device, action=body.action, ok=False, error=str(exc))
            return {"ok": False, "text": f"Atsiprašau, {exc}"}
        log.write("home_control", device=device, action=body.action, ok=True)
        return {"ok": True, "text": str(text)}

    @app.post("/phone/status")
    def phone_status(body: PhoneStatusIn) -> dict:
        """Programėlė kas minutę praneša bateriją ir įkrovimą (HUD įrenginių skydeliui)."""
        return phone.report(body.battery, body.charging, body.home)

    @app.post("/car/status")
    def car_status(body: CarStatusIn, request: Request) -> dict:
        """Telefonas praneša apie mašiną: prijungta per Android Auto ar ne, jos duomenys ir kur ji liko."""
        before = car.status().get("driving")
        info = body.info.model_dump(exclude_none=True) if body.info else None
        loc = body.location.model_dump(exclude_none=True) if body.location else None
        st = car.report(body.connected, info, loc)
        if before != st.get("driving"):
            log.write("car", connected=body.connected, source=source_of(request))
        return st

    @app.get("/car")
    def car_get() -> dict:
        return {**car.status(), "text": car.describe()}

    @app.get("/car/image")
    def car_image() -> FileResponse:
        """Jūsų mašinos hologramos atvaizdas HUD skydeliui (data/car.png: balta su permatomumu, spalvą duoda HUD).
        Saugomas tik kompiuteryje, ne GitHub. Nėra – HUD rodo bendrą mašinos piktogramą."""
        path = data_dir / "car.png"
        if not path.is_file():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Mašinos atvaizdo nėra (data/car.png)")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/phone/ring")
    def phone_ring(request: Request) -> dict:
        """HUD mygtukas „Rasti“: telefonas garsiai suskamba, net begarsiame režime."""
        text = phone.ring()
        log.write("find_phone", source=source_of(request))
        return {"text": text}

    @app.post("/presence")
    def presence(body: PresenceIn, request: Request) -> dict:
        """Telefonas praneša, ar jis namų Wi-Fi tinkle: iš to Jarvis žino, kada išeini ir grįžti."""
        before = automations.presence.home
        state = automations.report_presence(body.home)
        if before != state["home"] or state["leaving"]:
            log.write("presence_report", home=body.home, source=source_of(request))
        return state

    @app.get("/automations")
    def automations_list() -> dict:
        return {"rules": [{**r.to_json(), "source": r.source} for r in automations.rules],
                "presence": automations.presence_state(), "text": automations.listing()}

    @app.post("/automations/{rule_id}/enabled")
    def automation_enabled(rule_id: str, body: EnabledIn) -> dict:
        """Telefono skydelio jungiklis prie automatizacijos."""
        try:
            rule = automations.set_enabled_id(rule_id, body.enabled)
        except KeyError:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tokios automatizacijos nėra") from None
        return {"id": rule.rule_id, "enabled": rule.enabled,
                "text": f"{'Įjungiau' if rule.enabled else 'Išjungiau'}: {rule.name}."}

    @app.post("/automations/{rule_id}/run")
    def automation_run(rule_id: str, request: Request) -> dict:
        """Skydelio mygtukas „Paleisti dabar“: automatizacijos veiksmai įvykdomi iškart."""
        rule = automations.get(rule_id)
        if rule is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tokios automatizacijos nėra")
        log.write("automation_manual", rule=rule_id, source=source_of(request))
        text = automations.run_rule(rule)
        dashboard.expire("devices")
        return {"text": text or "Atlikta."}

    @app.delete("/reminders/{reminder_id}")
    def reminder_cancel(reminder_id: int) -> dict:
        try:
            text = daily.reminders.cancel_id(reminder_id)
        except KeyError:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tokio priminimo nėra") from None
        log.write("reminder_cancel", id=reminder_id)
        return {"text": text}

    @app.get("/panel")
    def phone_panel() -> dict:
        """Telefono valdymo skydelis vienu kartu: įrenginiai, kompiuteris, apsauga, automatizacijos,
        visi priminimai ir užrašų santrauka."""
        out = dashboard.snapshot()
        out["reminders"] = {"items": [
            {"id": r.id, "due": r.due, "text": r.message or ("Laikmatis" if r.timer else "Priminimas"), "timer": r.timer}
            for r in daily.reminders.pending()]}
        out["automations"] = {
            "rules": [{"id": r.rule_id, "name": r.name, "enabled": r.enabled, "source": r.source,
                       "description": automations.describe(r)} for r in automations.rules],
            "presence": automations.presence_state(),
            "error": automations.config_error or None,
        }
        return out

    @app.post("/automations/offers/{offer_id}")
    def automation_offer(offer_id: int, body: OfferIn) -> dict:
        """„Taip“ / „Ne“ mygtukas telefono pranešime „Gal įjungti nakties režimą?“."""
        text = automations.answer_offer(offer_id, body.accept)
        hub.publish("speaking", text)
        return {"text": text}

    @app.get("/pc/health")
    def pc_health(what: str = "all") -> dict:
        """Kompiuterio būklė tekstu (telefonui): what = all, disk, temperature, battery, updates."""
        if what not in ("all", "disk", "temperature", "battery", "updates"):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "what: all, disk, temperature, battery, updates")
        return {"text": health.report(what)}

    @app.get("/security")
    def security_status() -> dict:
        """Apsaugos būsena ir šio įjungimo įvykiai su nuotraukų adresais."""
        return guard.status()

    @app.post("/security/arm")
    def security_arm() -> dict:
        try:
            text = guard.arm()
        except ToolError as exc:
            raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED, str(exc)) from exc
        return {"text": text, **guard.status()}

    @app.post("/security/disarm")
    def security_disarm() -> dict:
        text = guard.disarm()
        return {"text": text, **guard.status()}

    @app.get("/security/photos/{name}")
    def security_photo(name: str) -> FileResponse:
        path = guard.photo_path(name)
        if path is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Nuotraukos nėra")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/home/photos/{name}")
    def home_photo(name: str) -> FileResponse:
        path = home.photo_path(name)
        if path is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Nuotraukos nėra")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/log")
    def recent_log(n: int = 50) -> list[dict]:
        return log.tail(min(max(n, 1), 500))

    app.state.hub = hub
    app.state.daily = daily
    app.state.toolbox = toolbox
    app.state.notes = notes
    app.state.jobs = jobs
    app.state.health = health
    app.state.guard = guard
    app.state.automations = automations
    app.state.personality = personality
    app.state.faces = faces
    app.state.voice = voice
    app.state.greeter = greeter
    app.state.dashboard = dashboard
    app.state.backup = backup
    app.state.updates = updates
    return app


def _explain(exc: anthropic.APIError, message: str) -> str:
    if "credit balance" in message.lower():
        return "Anthropic paskyroje trūksta kreditų (console.anthropic.com → Billing)"
    if isinstance(exc, anthropic.AuthenticationError):
        return "Neteisingas ANTHROPIC_API_KEY .env faile"
    if isinstance(exc, anthropic.RateLimitError):
        return "Per daug užklausų Claude API, pabandykite po minutės"
    if isinstance(exc, anthropic.APIConnectionError):
        return "Nepavyko prisijungti prie Claude API (interneto ryšys?)"
    return f"Claude API klaida: {message}"


def main() -> None:
    import uvicorn

    import logging.config

    from . import logfile

    log_config = logfile.uvicorn_config("jarvis-server")  # klaidos ir į logs/jarvis-server.log, ne tik į konsolę
    logging.config.dictConfig(log_config)
    logfile.catch_crashes()
    settings = load_settings()
    app = create_app(settings)
    # Whisper įkeliamas iškart, ne per pirmą telefono „Jarvis“ (tada pirmas kvietimas užtrukdavo ~15 s)
    threading.Thread(target=app.state.voice.warm_up, name="jarvis-whisper-warmup", daemon=True).start()
    # HUD laiko atvirą /events ryšį: be ribos uvicorn jo laukdavo, kol prižiūrėtojas po 15 s procesą nužudydavo
    uvicorn.run(app, host=settings.host, port=settings.port, log_config=log_config,
                timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()
