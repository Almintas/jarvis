"""Nustatymai skaitomi iš .env failo (raktai niekada nerašomi kode)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
MIN_TOKEN_LENGTH = 24
# Opus 5.6 tas pačias komandas supranta taip pat gerai, bet atsako ~2 kartus greičiau (matuota tikromis frazėmis).
# API režime lieka 5.5: ten Jarvis pats trumpina pokalbio istoriją (drop_old_images), o 5.6 tokias užklausas atmeta.
DEFAULT_MODELS = {"pro": "claude-opus-5-6", "api": "claude-opus-5-5"}


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    token: str
    brain: str
    model: str
    host: str
    port: int
    apps_file: Path
    log_file: Path
    sites_file: Path = ROOT / "config" / "sites.json"
    # Atmintis ir priminimai (None – šalia žurnalo, patogu testams)
    data_dir: Path | None = None
    city: str = "Vilnius"
    morning_at: str = ""  # HH:MM – kasdien tuo metu pasakyti rytinę santrauką; tuščia – išjungta
    # Google kalendorius (slapti iCal adresai) ir Gmail (IMAP su programos slaptažodžiu)
    calendar_ics: tuple[str, ...] = ()
    calendar_remind_min: int = 10
    gmail_address: str = ""
    gmail_app_password: str = ""
    gmail_primary_only: bool = True
    gmail_check_min: int = 0
    # Iniciatyva (jarvis/initiative.py): pats siūlo pagal įpročius, pomėgius ir kalendorių
    initiative: bool = True
    interest_lead_min: int = 20
    gmail_important_only: bool = False  # JARVIS_GMAIL_ANNOUNCE=important – pranešti tik apie svarbius laiškus
    # Įvykių kūrimas kalendoriuje per jūsų Google Apps Script (config/google_calendar_script.gs)
    calendar_script_url: str = ""
    calendar_script_key: str = ""
    # Xiaomi siurblys robotas (miio tinkle)
    vacuum_ip: str = ""
    vacuum_token: str = ""
    vacuum_name: str = "Siurbikas"
    # Home Assistant (išmanieji namai: šviesos, šildymas, žaliuzės, spynos, kameros, durų skambutis)
    ha_url: str = ""
    ha_token: str = ""
    ha_doorbell: str = ""
    ha_door_camera: str = ""
    # LG televizorius (webOS arba senas NetCast)
    tv_ip: str = ""
    tv_mac: str = ""
    tv_key: str = ""
    tv_kind: str = "auto"
    # YouTube paskyrų vardai ta tvarka, kaip jie rodomi televizoriaus paskyrų pasirinkime
    tv_youtube_accounts: str = ""
    # Go3: profilių vardai ta tvarka, kaip ekrane, ir kanalai jų numerių tvarka (per kablelį)
    tv_go3_profiles: str = ""
    tv_go3_channels: str = ""
    # Pranešimai į telefoną per nemokamą ntfy.sh (nebūtina: Jarvis programėlė juos gauna ir be to)
    ntfy_topic: str = ""
    ntfy_server: str = "https://ntfy.sh"
    ntfy_kinds: str = ""
    # Vakaro komandų peržiūra (jarvis/review.py): kada peržiūrėti dienos komandas; „off“ – išjungta
    review_at: str = "22:00"
    # Kur ieškoti failų („rask failą ...“); tuščia – Darbalaukis, Dokumentai, Atsisiuntimai ir kt.
    file_dirs: tuple[str, ...] = ()
    # Kompiuterio būklė: kas kiek minučių tikrinti (0 – netikrinti fone) ir įspėjimų ribos
    health_check_min: int = 10
    health_cpu_max: int = 90
    health_gpu_max: int = 85
    health_disk_min_gb: int = 10
    health_lhm_url: str = "http://127.0.0.1:8085/data.json"
    # Apsaugos režimas: po kiek sekundžių įsijungia, ar užrakinti kompiuterį, kurią kamerą naudoti
    guard_delay_s: int = 30
    guard_lock: bool = True
    camera_index: int = 0
    # Automatizacijos („kai išeinu iš namų, įjunk siurblį“) ir po kiek minučių be namų Wi-Fi laikoma, kad išėjai
    automations_file: Path = ROOT / "config" / "automations.json"
    leave_after_min: int = 5
    # Charakteris: 0 – be juokelių, 1 – saikingai, 2 – daugiau; vardas šauksmininku pasisveikinimams
    humor: int = 1
    owner_name: str = ""
    # Mašinos pavadinimas („Audi A6“); tuščia – kaip ją pavadina pati mašina per Android Auto
    car_name: str = ""
    # Veido atpažinimas: pasisveikinti, kai savininkas prisėda po tiek minučių nebuvimo
    face_greet: bool = True
    greet_away_min: int = 10
    # Atsarginės kopijos (užšifruotos): privati GitHub saugykla ir/arba aplankas (OneDrive), kas kiek valandų
    backup_repo: str = ""
    backup_token: str = ""
    backup_password: str = ""
    backup_dir: str = ""
    backup_hours: int = 24
    # „pc“ – kompiuteris (numatyta); „cloud“ – serveris debesyje, veikiantis ir išjungus kompiuterį
    role: str = "pc"
    # Kompiuteryje: debesies serverio adresas ir slaptažodis atminties, užrašų ir priminimų sinchronizacijai
    cloud_url: str = ""
    cloud_token: str = ""


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else ROOT / p


def load_settings(env_file: Path | None = None) -> Settings:
    load_dotenv(env_file or ROOT / ".env")

    token = os.environ.get("JARVIS_TOKEN", "").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        raise ConfigError(
            f"JARVIS_TOKEN .env faile nenustatytas arba per trumpas (bent {MIN_TOKEN_LENGTH} simboliai). "
            'Sugeneruokite: python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )

    brain = os.environ.get("JARVIS_BRAIN", "pro").strip().lower()
    if brain not in ("pro", "api"):
        raise ConfigError("JARVIS_BRAIN turi būti 'pro' (Claude planas) arba 'api' (API kreditai).")
    if brain == "api" and not os.environ.get("ANTHROPIC_API_KEY"):
        raise ConfigError("JARVIS_BRAIN=api, bet .env faile nėra ANTHROPIC_API_KEY.")

    role = os.environ.get("JARVIS_ROLE", "pc").strip().lower() or "pc"
    if role not in ("pc", "cloud"):
        raise ConfigError("JARVIS_ROLE turi būti 'pc' (kompiuteris) arba 'cloud' (serveris debesyje).")
    cloud = role == "cloud"
    # Debesyje (Railway, Fly.io) prievadą nurodo pati platforma per PORT, o klausytis reikia visų adresų
    default_host = "0.0.0.0" if cloud else "127.0.0.1"
    default_port = os.environ.get("PORT", "8765") if cloud else "8765"
    cloud_url = os.environ.get("JARVIS_CLOUD_URL", "").strip().rstrip("/")
    if cloud_url and not cloud_url.startswith("https://"):
        raise ConfigError("JARVIS_CLOUD_URL turi prasidėti https:// (slaptažodis nesiunčiamas nešifruotai).")

    return Settings(
        role=role,
        cloud_url=cloud_url,
        cloud_token=os.environ.get("JARVIS_CLOUD_TOKEN", "").strip() or token,
        token=token,
        brain=brain,
        model=os.environ.get("JARVIS_MODEL", "").strip() or DEFAULT_MODELS[brain],
        host=os.environ.get("JARVIS_HOST", default_host),
        port=int(os.environ.get("JARVIS_PORT", default_port)),
        apps_file=_path(os.environ.get("JARVIS_APPS_FILE", "config/apps.json")),
        log_file=_path(os.environ.get("JARVIS_LOG_FILE", "logs/actions.jsonl")),
        sites_file=_path(os.environ.get("JARVIS_SITES_FILE", "config/sites.json")),
        data_dir=_path(os.environ.get("JARVIS_DATA_DIR", "data")),
        city=os.environ.get("JARVIS_CITY", "Vilnius").strip() or "Vilnius",
        morning_at=os.environ.get("JARVIS_MORNING", "").strip(),
        calendar_ics=tuple(u.strip() for u in os.environ.get("JARVIS_CALENDAR_ICS", "").split(",") if u.strip()),
        calendar_remind_min=_int("JARVIS_CALENDAR_REMIND", 10),
        gmail_address=os.environ.get("JARVIS_GMAIL_ADDRESS", "").strip(),
        gmail_app_password=os.environ.get("JARVIS_GMAIL_APP_PASSWORD", "").strip(),
        gmail_primary_only=os.environ.get("JARVIS_GMAIL_ALL", "").strip().lower() not in ("1", "true", "taip"),
        gmail_check_min=_int("JARVIS_GMAIL_CHECK", 0),
        initiative=os.environ.get("JARVIS_INITIATIVE", "1").strip().lower() not in ("0", "false", "ne", "off"),
        interest_lead_min=_int("JARVIS_INTEREST_LEAD", 20),
        gmail_important_only=os.environ.get("JARVIS_GMAIL_ANNOUNCE", "").strip().lower() in ("important", "svarbus"),
        calendar_script_url=os.environ.get("JARVIS_CALENDAR_SCRIPT_URL", "").strip(),
        calendar_script_key=os.environ.get("JARVIS_CALENDAR_SCRIPT_KEY", "").strip(),
        vacuum_ip=os.environ.get("JARVIS_VACUUM_IP", "").strip(),
        vacuum_token=os.environ.get("JARVIS_VACUUM_TOKEN", "").strip(),
        vacuum_name=os.environ.get("JARVIS_VACUUM_NAME", "Siurbikas").strip() or "Siurbikas",
        ha_url=os.environ.get("JARVIS_HA_URL", "").strip(),
        ha_token=os.environ.get("JARVIS_HA_TOKEN", "").strip(),
        ha_doorbell=os.environ.get("JARVIS_HA_DOORBELL", "").strip(),
        ha_door_camera=os.environ.get("JARVIS_HA_DOOR_CAMERA", "").strip(),
        tv_ip=os.environ.get("JARVIS_TV_IP", "").strip(),
        tv_mac=os.environ.get("JARVIS_TV_MAC", "").strip(),
        tv_key=os.environ.get("JARVIS_TV_KEY", "").strip(),
        tv_kind=os.environ.get("JARVIS_TV_TYPE", "auto").strip().lower() or "auto",
        tv_youtube_accounts=os.environ.get("JARVIS_TV_YOUTUBE_ACCOUNTS", "").strip(),
        tv_go3_profiles=os.environ.get("JARVIS_TV_GO3_PROFILES", "").strip(),
        tv_go3_channels=os.environ.get("JARVIS_TV_GO3_CHANNELS", "").strip(),
        ntfy_topic=os.environ.get("JARVIS_NTFY_TOPIC", "").strip(),
        ntfy_server=os.environ.get("JARVIS_NTFY_SERVER", "").strip() or "https://ntfy.sh",
        ntfy_kinds=os.environ.get("JARVIS_NTFY_KINDS", "").strip(),
        review_at=os.environ.get("JARVIS_REVIEW_AT", "22:00").strip(),
        file_dirs=tuple(p.strip() for p in os.environ.get("JARVIS_FILE_DIRS", "").replace(";", ",").split(",")
                        if p.strip()),
        health_check_min=_int("JARVIS_HEALTH_CHECK", 10),
        health_cpu_max=_int("JARVIS_HEALTH_CPU_MAX", 90),
        health_gpu_max=_int("JARVIS_HEALTH_GPU_MAX", 85),
        health_disk_min_gb=_int("JARVIS_HEALTH_DISK_MIN_GB", 10),
        health_lhm_url=os.environ.get("JARVIS_LHM_URL", "http://127.0.0.1:8085/data.json").strip(),
        guard_delay_s=_int("JARVIS_GUARD_DELAY", 30),
        guard_lock=os.environ.get("JARVIS_GUARD_LOCK", "1").strip().lower() not in ("0", "false", "ne"),
        camera_index=_int("JARVIS_CAMERA", 0),
        automations_file=_path(os.environ.get("JARVIS_AUTOMATIONS_FILE", "config/automations.json")),
        leave_after_min=_int("JARVIS_LEAVE_AFTER", 5),
        humor=min(_int("JARVIS_HUMOR", 1), 2),
        owner_name=os.environ.get("JARVIS_OWNER_NAME", "").strip(),
        car_name=os.environ.get("JARVIS_CAR_NAME", "").strip(),
        face_greet=os.environ.get("JARVIS_FACE_GREET", "1").strip().lower() not in ("0", "false", "ne"),
        greet_away_min=max(_int("JARVIS_GREET_AWAY", 10), 1),
        backup_repo=os.environ.get("JARVIS_BACKUP_REPO", "").strip(),
        backup_token=os.environ.get("JARVIS_BACKUP_TOKEN", "").strip(),
        backup_password=os.environ.get("JARVIS_BACKUP_PASSWORD", "").strip(),
        backup_dir=os.environ.get("JARVIS_BACKUP_DIR", "").strip(),
        backup_hours=_int("JARVIS_BACKUP_HOURS", 24),
    )


def _int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    try:
        return max(int(value), 0) if value else default
    except ValueError:
        raise ConfigError(f"{name} turi būti skaičius.") from None
