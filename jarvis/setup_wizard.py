"""Atsarginių kopijų ir Gmail nustatymas klausimais: `python -m jarvis.setup_wizard` (arba `nustatyti.bat`).

Atidaro reikiamus puslapius, paklausia tik to, ką gali žinoti savininkas, ir į `.env` įrašo tik tai, kas patikrinta:
- kopija tikrai įkelta į privačią GitHub saugyklą ir ją pavyksta iššifruoti;
- prie Gmail tikrai pavyksta prisijungti.
Pabaigoje paprašo veikiančio Jarvio persikrauti su naujais nustatymais (žr. run.py). Paleidus dar kartą, tai, kas
jau nustatyta, praleidžiama. Slaptažodžiai niekur nesiunčiami ir į žurnalus nerašomi.
"""

from __future__ import annotations

import re
import secrets
import sys
import webbrowser
from pathlib import Path
from typing import Callable
from urllib.parse import unquote

import httpx
from dotenv import dotenv_values, set_key

from .backup import MIN_PASSWORD, Backup, BackupError, RepoTarget, decrypt, git, server_running
from .config import ROOT
from .google import Gmail
from .run import RESTART_FILE
from .tools.base import ToolError

REPO_NAME = "jarvis-backup"
NEW_REPO_URL = f"https://github.com/new?name={REPO_NAME}&visibility=private"
NEW_TOKEN_URL = ("https://github.com/settings/personal-access-tokens/new"
                 "?name=Jarvio+kopijos&expires_in=365&contents=write")
APP_PASSWORDS_URL = "https://myaccount.google.com/apppasswords"
# Be panašių simbolių (0/O, 1/l/I), kad būtų lengva perrašyti ranka
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
GITHUB_REPO = re.compile(r"github\.com[/:]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


def new_password() -> str:
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(5))


def gmail_address_from_ics(urls: str) -> str:
    """Google iCal adrese yra pašto adresas, tad jo galima nebeklausti."""
    found = re.search(r"/calendar/ical/([^/]+)/", urls or "")
    address = unquote(found.group(1)) if found else ""
    return address if address.endswith("@gmail.com") else ""


def is_public(url: str) -> bool:
    """Ar saugyklą mato bet kas (be prisijungimo)."""
    found = GITHUB_REPO.search(url)
    if not found:
        return False
    r = httpx.get(f"https://api.github.com/repos/{found[1]}/{found[2]}", timeout=15)
    if r.status_code not in (200, 404):
        raise BackupError(f"Nepavyko patikrinti, ar saugykla privati (GitHub atsakė {r.status_code}).")
    return r.status_code == 200


class Wizard:
    def __init__(self, root: Path = ROOT, ask: Callable[[str], str] = input, say: Callable[[str], None] = print,
                 open_url: Callable[[str], object] = webbrowser.open, git_fn=git,
                 public: Callable[[str], bool] = is_public, gmail: Callable[[str, str], Gmail] = Gmail,
                 running: Callable[[str, int], bool] = server_running):
        self.root = root
        self.env_path = root / ".env"
        self.ask, self.say, self.open_url = ask, say, open_url
        self.git, self.public, self.gmail, self.running = git_fn, public, gmail, running

    # ---- .env ----
    def env(self, key: str, default: str = "") -> str:
        return (dotenv_values(self.env_path, encoding="utf-8").get(key) or default).strip()

    def save(self, **values: str) -> None:
        for key, value in values.items():
            set_key(self.env_path, key, value, encoding="utf-8")

    @property
    def data_dir(self) -> Path:
        path = Path(self.env("JARVIS_DATA_DIR", "data"))
        return path if path.is_absolute() else self.root / path

    # ---- atsarginės kopijos ----
    def default_repo(self) -> str:
        code, out = self.git(["remote", "get-url", "origin"], self.root, "", 10)
        found = GITHUB_REPO.search(out.decode("utf-8", "replace").strip()) if code == 0 else None
        return f"https://github.com/{found[1]}/{REPO_NAME}" if found else ""

    def backup(self, password: str, repo: str, token: str) -> Backup:
        target = RepoTarget(repo, token, self.root / "cache" / "backup-repo", git_fn=self.git)
        return Backup(self.data_dir, password, root=self.root, targets=[target])

    def try_backup(self, password: str, repo: str, token: str) -> str:
        """Padaro kopiją, parsiunčia ją atgal ir iššifruoja. Grąžina, ką pasakyti."""
        if self.public(repo):
            raise BackupError("Ši saugykla vieša! Kopijoms reikia privačios (GitHub: Settings → Change visibility).")
        backup = self.backup(password, repo, token)
        text = backup.run(force=True)
        decrypt(backup.targets[0].load(), password)
        return text

    def ask_password(self) -> str:
        password = new_password()
        self.say(f"\nKopijos bus užšifruotos šiuo slaptažodžiu:\n\n    {password}\n\n"
                 "Išsaugokite jį telefone (pvz. slaptažodžių tvarkyklėje): sugedus kompiuteriui, be jo kopijos "
                 "neatkursite.")
        while True:
            typed = self.ask("Kai išsaugosite, įrašykite paskutinius 4 jo simbolius: ").strip().lower()
            if typed == password[-4:]:
                return password
            self.say("Nesutampa. Pažiūrėkite į slaptažodį dar kartą.")

    def setup_backup(self) -> bool:
        self.say("\n=== 1 iš 2: atsarginės kopijos ===")
        if self.env("JARVIS_BACKUP_REPO") and len(self.env("JARVIS_BACKUP_PASSWORD")) >= MIN_PASSWORD:
            self.say("Jau nustatyta.")
            return False
        password = self.env("JARVIS_BACKUP_PASSWORD")
        if len(password) < MIN_PASSWORD:
            password = self.ask_password()
        self.say("\nAtidarau GitHub. Ten viskas jau užpildyta: patikrinkite, kad pažymėta „Private“, ir spauskite "
                 "„Create repository“.")
        self.open_url(NEW_REPO_URL)
        default = self.default_repo()
        hint = f" (Enter – {default})" if default else ""
        repo = ""
        while not GITHUB_REPO.search(repo):
            repo = self.ask(f"Kai sukursite, įklijuokite saugyklos adresą{hint}: ").strip() or default

        token = self.env("JARVIS_BACKUP_TOKEN")
        while True:
            self.say("Darau pirmą kopiją ir tikrinu, ar ją pavyksta atkurti...")
            try:
                text = self.try_backup(password, repo, token)
                break
            except (BackupError, httpx.HTTPError) as exc:
                self.say(f"Nepavyko: {exc}")
            answer = self.ask("Enter – bandyti dar kartą, r – įvesti GitHub raktą, p – praleisti: ").strip().lower()
            if answer == "p":
                return False
            if answer == "r":
                self.say(f"Atidarau GitHub. Pasirinkite „Only select repositories“ → {REPO_NAME}, patikrinkite, kad "
                         "Contents yra „Read and write“, spauskite „Generate token“ ir nukopijuokite raktą.")
                self.open_url(NEW_TOKEN_URL)
                token = self.ask("Įklijuokite raktą: ").strip()
        values = {"JARVIS_BACKUP_PASSWORD": password, "JARVIS_BACKUP_REPO": repo}
        if token:
            values["JARVIS_BACKUP_TOKEN"] = token
        self.save(**values)
        self.say(f"{text} Ją pavyko parsiųsti ir iššifruoti. Toliau Jarvis kopijas darys pats kasdien.")
        return True

    # ---- Gmail ----
    def setup_gmail(self) -> bool:
        self.say("\n=== 2 iš 2: Gmail ===")
        if self.env("JARVIS_GMAIL_ADDRESS") and self.env("JARVIS_GMAIL_APP_PASSWORD"):
            self.say("Jau nustatyta.")
            return False
        default = self.env("JARVIS_GMAIL_ADDRESS") or gmail_address_from_ics(self.env("JARVIS_CALENDAR_ICS"))
        address = ""
        while "@" not in address:
            address = self.ask(f"Jūsų Gmail adresas{f' (Enter – {default})' if default else ''}: ").strip() or default
        self.say(f"\nAtidarau Google. Prisijunkite kaip {address}, įrašykite pavadinimą „Jarvis“, spauskite „Sukurti“ "
                 "ir nukopijuokite 16 raidžių slaptažodį.\nJei Google rašo, kad nustatymas negalimas, pirma įjunkite "
                 "2 veiksmų patvirtinimą: https://myaccount.google.com/security")
        self.open_url(APP_PASSWORDS_URL)
        while True:
            password = "".join(self.ask("Įklijuokite 16 raidžių slaptažodį (p – praleisti): ").split())
            if password.lower() == "p":
                return False
            if not re.fullmatch(r"[a-zA-Z]{16}", password):
                self.say("Tai ne programos slaptažodis: jame lygiai 16 raidžių. Įprasto Google slaptažodžio nerašykite.")
                continue
            self.say("Jungiuosi prie Gmail...")
            try:
                count, _ = self.gmail(address, password).unread(0)
                break
            except ToolError as exc:
                self.say(str(exc))
        self.save(JARVIS_GMAIL_ADDRESS=address, JARVIS_GMAIL_APP_PASSWORD=password)
        self.say(f"Gmail prijungtas. Neperskaitytų pagrindinių laiškų: {count}.")
        return True

    # ---- viskas kartu ----
    def restart_jarvis(self) -> None:
        port = self.env("JARVIS_PORT", "8765")
        if self.running(self.env("JARVIS_HOST", "127.0.0.1"), int(port)):
            self.data_dir.mkdir(parents=True, exist_ok=True)
            (self.data_dir / RESTART_FILE).write_text("", encoding="utf-8")
            self.say("\nBaigta. Jarvis po kelių sekundžių persikraus su naujais nustatymais.")
        else:
            self.say("\nBaigta. Dabar paleiskite Jarvį.")

    def run(self) -> int:
        if not self.env_path.is_file():
            self.say("Nerandu .env failo. Pirma nustatykite Jarvį (žr. README, „Paleidimas“).")
            return 1
        backup, gmail = self.setup_backup(), self.setup_gmail()
        if gmail and self.env("JARVIS_BACKUP_REPO"):
            # Kad kopijoje būtų ir ką tik įrašyti nustatymai
            try:
                self.backup(self.env("JARVIS_BACKUP_PASSWORD"), self.env("JARVIS_BACKUP_REPO"),
                            self.env("JARVIS_BACKUP_TOKEN")).run()
            except BackupError as exc:
                self.say(f"Naujų nustatymų į kopiją įtraukti nepavyko, Jarvis pabandys vėliau: {exc}")
        if backup or gmail:
            self.restart_jarvis()
        else:
            self.say("\nNieko nepakeista.")
        return 0


def main() -> int:
    try:
        return Wizard().run()
    except (KeyboardInterrupt, EOFError):
        print("\nNutraukta. Paleiskite dar kartą, kai norėsite tęsti.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
