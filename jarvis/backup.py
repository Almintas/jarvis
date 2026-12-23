"""Atsarginės kopijos: užrašai, atmintis, priminimai, automatizacijos, nustatymai – automatiškai ir nemokamai.

Kas saugoma: visas `data/` aplankas (be apsaugos nuotraukų ir atsisiųstų modelių), `config/*.json` ir `.env`.
Viskas supakuojama į vieną ZIP ir **užšifruojama** jūsų slaptažodžiu (AES-256-GCM, raktas iš scrypt), todėl ir
slaptažodžiai iš `.env` kopijoje saugūs. Be slaptažodžio (`JARVIS_BACKUP_PASSWORD`) kopijos nedaromos.

Kur saugoma (galima abu):
- `JARVIS_BACKUP_REPO` – privati GitHub saugykla (pvz. https://github.com/vardas/jarvis-backup). Kiekviena kopija –
  naujas commit'as, tad istorijoje matomos visos ankstesnės versijos. Raktas – `JARVIS_BACKUP_TOKEN`
  (fine-grained token tik tai saugyklai, Contents: Read and write).
- `JARVIS_BACKUP_DIR` – aplankas, pvz. OneDrive (`%OneDrive%\\Jarvis`), kuris pats sinchronizuojamas į debesį.
  Laikomos paskutinės 30 kopijų.

Kopija daroma kas JARVIS_BACKUP_HOURS valandų (numatyta 24) ir tik jei kas nors pasikeitė. Balsu: „padaryk atsarginę
kopiją“, „kada buvo atsarginė kopija“. Atkūrimas: `python -m jarvis.backup restore` (žr. README).
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import io
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Callable

from .config import ROOT
from .lt import plain
from .tools.base import Tool, ToolError, tool

log = logging.getLogger("jarvis.backup")

MAGIC = b"JRVB1\n"
FILE_NAME = "jarvis-backup.jrvb"
STATE_FILE = "backup_state.json"
MIN_PASSWORD = 12
KEEP_FILES = 30
MAX_FILE_MB = 20
# Ko nekopijuoti iš data/: apsaugos nuotraukos, modeliai (atsisiunčiami iš naujo), pačios kopijų ir atnaujinimų būsenos
SKIP_DIRS = {"security", "models", "__pycache__"}
SKIP_FILES = {STATE_FILE, "update_state.json", "update_request", "restart_request"}
ANNOUNCE_ERROR_EVERY_S = 24 * 3600


class BackupError(RuntimeError):
    pass


# ---- šifravimas ----
def _key(password: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode("utf-8"))


def encrypt(data: bytes, password: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(_key(password, salt)).encrypt(nonce, data, MAGIC)


def decrypt(blob: bytes, password: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 28:
        raise BackupError("Tai ne Jarvio atsarginė kopija.")
    salt = blob[len(MAGIC):len(MAGIC) + 16]
    nonce = blob[len(MAGIC) + 16:len(MAGIC) + 28]
    try:
        return AESGCM(_key(password, salt)).decrypt(nonce, blob[len(MAGIC) + 28:], MAGIC)
    except InvalidTag:
        raise BackupError("Neteisingas slaptažodis (arba kopija sugadinta).") from None


# ---- ką kopijuoti ----
def collect(root: Path, data_dir: Path) -> list[tuple[str, Path]]:
    """[(vardas archyve, failas)]: data/..., config/*.json, .env."""
    out: list[tuple[str, Path]] = []
    if data_dir.is_dir():
        for path in sorted(data_dir.rglob("*")):
            rel = path.relative_to(data_dir)
            if not path.is_file() or rel.parts[0] in SKIP_DIRS or path.name in SKIP_FILES:
                continue
            if path.suffix in (".tmp", ".lock") or path.stat().st_size > MAX_FILE_MB * 1024 * 1024:
                continue
            out.append(("data/" + rel.as_posix(), path))
    config = root / "config"
    if config.is_dir():
        out += [("config/" + p.name, p) for p in sorted(config.glob("*.json")) if p.is_file()]
    env = root / ".env"
    if env.is_file():
        out.append((".env", env))
    return out


def archive(files: list[tuple[str, Path]]) -> bytes:
    """Tas pats turinys -> tie patys baitai (fiksuotos datos), kad būtų galima atpažinti, ar kas pasikeitė."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, path in files:
            try:
                data = path.read_bytes()
            except OSError as exc:
                log.warning("Nepavyko perskaityti %s: %s", path, exc)
                continue
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            zf.writestr(info, data)
    return buf.getvalue()


# ---- git (privati GitHub saugykla) ----
def _git_env(token: str) -> dict:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        # Raktas perduodamas per aplinką, ne komandinėje eilutėje ir ne .git/config faile
        env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                    "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}"})
    return env


def git(args: list[str], cwd: Path, token: str = "", timeout: float = 120) -> tuple[int, bytes]:
    try:
        p = subprocess.run(["git", *args], cwd=cwd, env=_git_env(token), capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise BackupError("Nerastas git. Įdiekite Git for Windows.") from None
    except subprocess.TimeoutExpired:
        return 124, b"per ilgai"
    return p.returncode, p.stdout + p.stderr


def _text(out: bytes) -> str:
    return out.decode("utf-8", "replace").strip()


def _hide(text: str, token: str) -> str:
    return text.replace(token, "***") if token else text


class RepoTarget:
    """Kopija – failas privačioje GitHub saugykloje; kiekviena versija – commit'as."""

    def __init__(self, url: str, token: str, work: Path, git_fn=git):
        self.url = url.strip()
        self.token = token.strip()
        self.work = work
        self.git = git_fn

    def _run(self, *args: str, timeout: float = 120) -> bytes:
        code, out = self.git(list(args), self.work, self.token, timeout)
        if code != 0:
            raise BackupError(f"git {args[0]}: {_hide(_text(out), self.token)[-300:]}")
        return out

    def sync(self) -> None:
        if not (self.work / ".git").is_dir():
            self.work.mkdir(parents=True, exist_ok=True)
            self._run("init", "-q")
            self._run("remote", "add", "origin", self.url)
        else:
            self._run("remote", "set-url", "origin", self.url)
        code, out = self.git(["ls-remote", "--heads", "origin", "main"], self.work, self.token, 60)
        if code != 0:
            raise BackupError("Nepavyko pasiekti atsarginių kopijų saugyklos. Patikrinkite JARVIS_BACKUP_REPO ir "
                              f"JARVIS_BACKUP_TOKEN ({_hide(_text(out), self.token)[-200:]}).")
        if out.strip():
            self._run("fetch", "-q", "origin", "main", timeout=300)
            self._run("checkout", "-q", "-B", "main", "FETCH_HEAD")
        else:
            self.git(["checkout", "-q", "-B", "main"], self.work, self.token, 30)

    def save(self, blob: bytes, message: str) -> None:
        self.sync()
        (self.work / FILE_NAME).write_bytes(blob)
        readme = self.work / "README.md"
        if not readme.exists():
            readme.write_text("# Jarvio atsarginės kopijos\n\nUžšifruota (`jarvis-backup.jrvb`). Atkurti: "
                              "`python -m jarvis.backup restore` Jarvio aplanke.\n", encoding="utf-8")
        self._run("add", FILE_NAME, "README.md")
        self._run("-c", "user.name=Jarvis", "-c", "user.email=jarvis@localhost", "commit", "-q", "-m", message)
        self._run("push", "-q", "origin", "main", timeout=300)

    def versions(self) -> list[tuple[str, str]]:
        """[(commit, data)], naujausia pirma."""
        self.sync()
        out = self.git(["log", "--format=%h|%cd", "--date=format:%Y-%m-%d %H:%M", "--", FILE_NAME],
                       self.work, self.token, 60)[1]
        return [tuple(line.split("|", 1)) for line in _text(out).splitlines() if "|" in line]

    def load(self, version: str = "") -> bytes:
        self.sync()
        code, out = self.git(["show", f"{version or 'HEAD'}:{FILE_NAME}"], self.work, self.token, 60)
        if code != 0:
            raise BackupError(f"Tokios kopijos nėra: {version or 'naujausia'}")
        return out


class FolderTarget:
    """Kopija – failas aplanke (pvz. OneDrive), laikomos paskutinės KEEP_FILES."""

    def __init__(self, folder: Path):
        self.folder = folder

    def files(self) -> list[Path]:
        return sorted(self.folder.glob("jarvis-backup-*.jrvb"), reverse=True)

    def save(self, blob: bytes, message: str) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            name = f"jarvis-backup-{datetime.now():%Y%m%d-%H%M%S}.jrvb"
            tmp = self.folder / (name + ".tmp")
            tmp.write_bytes(blob)
            tmp.replace(self.folder / name)
            for old in self.files()[KEEP_FILES:]:
                old.unlink(missing_ok=True)
        except OSError as exc:
            raise BackupError(f"Nepavyko įrašyti į {self.folder}: {exc}") from None

    def versions(self) -> list[tuple[str, str]]:
        out = []
        for p in self.files():
            stamp = p.stem.removeprefix("jarvis-backup-")
            try:
                when = datetime.strptime(stamp, "%Y%m%d-%H%M%S").strftime("%Y-%m-%d %H:%M")
            except ValueError:
                when = stamp
            out.append((p.name, when))
        return out

    def load(self, version: str = "") -> bytes:
        files = self.files()
        path = self.folder / version if version else (files[0] if files else None)
        if path is None or not path.is_file() or path.parent != self.folder:
            raise BackupError(f"Kopijos nėra: {version or self.folder}")
        return path.read_bytes()


# ---- atsarginės kopijos serveryje ----
class Backup:
    def __init__(self, data_dir: Path, password: str = "", repo: str = "", token: str = "", folder: str = "",
                 hours: int = 24, root: Path = ROOT, announcer=None, log_=None,
                 targets: list | None = None, clock: Callable[[], float] = time.time):
        self.data_dir = Path(data_dir)
        self.password = password
        self.root = root
        self.hours = hours
        self.announcer = announcer
        self.log = log_
        self.clock = clock
        if targets is None:
            targets = []
            if repo:
                targets.append(RepoTarget(repo, token, root / "cache" / "backup-repo"))
            if folder:
                targets.append(FolderTarget(Path(os.path.expandvars(os.path.expanduser(folder)))))
        self.targets = targets
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def configured(self) -> bool:
        return bool(self.targets) and len(self.password) >= MIN_PASSWORD

    def problem(self) -> str | None:
        if not self.targets:
            return ("Atsarginės kopijos neįjungtos: .env faile nustatykite JARVIS_BACKUP_REPO (privati GitHub "
                    "saugykla) arba JARVIS_BACKUP_DIR (pvz. OneDrive aplankas) ir JARVIS_BACKUP_PASSWORD.")
        if len(self.password) < MIN_PASSWORD:
            return f"Atsarginėms kopijoms reikia JARVIS_BACKUP_PASSWORD .env faile (bent {MIN_PASSWORD} simbolių)."
        return None

    # ---- būsena ----
    @property
    def state_path(self) -> Path:
        return self.data_dir / STATE_FILE

    def state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_state(self, **changes) -> None:
        state = {**self.state(), **changes}
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    # ---- kopija ----
    def run(self, force: bool = False) -> str:
        problem = self.problem()
        if problem:
            raise BackupError(problem)
        with self._lock:
            files = collect(self.root, self.data_dir)
            plain_zip = archive(files)
            digest = hashlib.sha256(plain_zip).hexdigest()
            state = self.state()
            if not force and digest == state.get("hash"):
                self._save_state(checked_at=self.clock())
                return "Nuo paskutinės atsarginės kopijos niekas nepasikeitė."
            blob = encrypt(plain_zip, self.password)
            message = f"Atsarginė kopija {datetime.fromtimestamp(self.clock()):%Y-%m-%d %H:%M} ({len(files)} failai)"
            errors = []
            for target in self.targets:
                try:
                    target.save(blob, message)
                except BackupError as exc:
                    errors.append(str(exc))
                except OSError as exc:
                    errors.append(f"{type(exc).__name__}: {exc}")
            if len(errors) == len(self.targets):
                self._save_state(error=errors[0][:500], failed_at=self.clock())
                raise BackupError(errors[0])
            self._save_state(hash=digest, ok_at=self.clock(), checked_at=self.clock(), files=len(files),
                             error="; ".join(errors)[:500])
            if self.log is not None:
                self.log.write("backup", files=len(files), size=len(blob), errors=errors)
            from .lt import plural

            text = f"Atsarginė kopija padaryta: {len(files)} {plural(len(files), 'failas', 'failai', 'failų')}."
            return text + (f" Bet: {errors[0]}" if errors else "")

    def due(self) -> bool:
        state = self.state()
        last = max(float(state.get("ok_at") or 0), float(state.get("checked_at") or 0))
        return self.clock() - last >= self.hours * 3600

    def status(self) -> str:
        problem = self.problem()
        if problem:
            return problem
        state = self.state()
        if not state.get("ok_at"):
            return "Atsarginės kopijos dar nebuvo. Sakykite „padaryk atsarginę kopiją“."
        when = datetime.fromtimestamp(float(state["ok_at"])).strftime("%Y-%m-%d %H:%M")
        text = f"Paskutinė atsarginė kopija {when}, {state.get('files', '?')} failai."
        if state.get("error") and float(state.get("failed_at") or 0) > float(state["ok_at"]):
            text += f" Paskutinis bandymas nepavyko: {state['error'][:200]}"
        return text

    # ---- fone ----
    def start(self) -> None:
        if not self.configured or self.hours <= 0 or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="jarvis-backup", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        delay = 300.0  # pirmas patikrinimas po 5 min., kad nestabdytų paleidimo
        while not self._stop.wait(delay):
            delay = 600.0
            if not self.due():
                continue
            try:
                log.info("%s", self.run())
            except Exception as exc:  # noqa: BLE001 – fono gija neturi nulūžti
                log.warning("Atsarginė kopija nepavyko: %s", exc)
                self._announce_error(str(exc))

    def _announce_error(self, error: str) -> None:
        last = float(self.state().get("error_announced_at") or 0)
        if self.announcer is None or self.clock() - last < ANNOUNCE_ERROR_EVERY_S:
            return
        self._save_state(error_announced_at=self.clock())
        self.announcer.add(f"Nepavyko padaryti atsarginės kopijos. {error[:200]}", kind="backup")

    # ---- balsas ir Claude ----
    def tool(self) -> Tool:
        def run(args: dict) -> str:
            if args.get("action") == "now":
                try:
                    return self.run(force=True)
                except BackupError as exc:
                    raise ToolError(str(exc)) from None
            return self.status()

        return tool(
            "backup",
            "Jarvio atsarginės kopijos (užrašai, atmintis, priminimai, nustatymai; užšifruota, privačioje GitHub "
            "saugykloje ar OneDrive): action=now – padaryti dabar, status – kada buvo paskutinė.",
            {"action": {"type": "string", "enum": ["now", "status"]}},
            run,
        )

    def match(self, text: str) -> tuple[str, dict] | None:
        words = [plain(w) for w in text.split()]
        words = [w for w in words if w and w not in ("jarvis", "jarvi", "prasau", "gal", "gali", "galetum")]
        if not words or len(words) > 8:
            return None
        if not any(w.startswith("atsargin") for w in words) or not any(w.startswith(("kopij", "kopijo"))
                                                                         for w in words):
            return None
        if words[0] in ("kada", "ar", "kokia", "kiek") or any(w.startswith("paskutin") for w in words):
            return "backup", {"action": "status"}
        return "backup", {"action": "now"}


# ---- atkūrimas: python -m jarvis.backup restore ----
ALLOWED = ("data/", "config/")


def _safe_name(name: str) -> bool:
    p = Path(name)
    return (name == ".env" or name.startswith(ALLOWED)) and not p.is_absolute() and ".." not in p.parts


def server_running(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host if host not in ("0.0.0.0", "") else "127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def restore_zip(plain_zip: bytes, root: Path, data_dir: Path, with_env: bool = True) -> tuple[list[str], Path | None]:
    """Išskleidžia kopiją. Prieš tai esamus failus, kurie bus perrašyti, išsaugo backups/pre-restore-*.zip."""
    with zipfile.ZipFile(io.BytesIO(plain_zip)) as zf:
        names = [n for n in zf.namelist() if _safe_name(n) and (with_env or n != ".env")]

        def dest(name: str) -> Path:
            return data_dir / name[len("data/"):] if name.startswith("data/") else root / name

        existing = [(n, dest(n)) for n in names if dest(n).is_file()]
        saved = None
        if existing:
            saved = root / "backups" / f"pre-restore-{datetime.now():%Y%m%d-%H%M%S}.zip"
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_bytes(archive(existing))
        for name in names:
            path = dest(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(zf.read(name))
    return names, saved


def _ask(name: str, prompt: str, secret: bool = False) -> str:
    value = os.environ.get(name, "").strip()
    if value or not sys.stdin.isatty():
        return value
    return (getpass.getpass if secret else input)(prompt).strip()


def main(argv: list[str] | None = None) -> int:
    from dotenv import load_dotenv

    parser = argparse.ArgumentParser(prog="python -m jarvis.backup", description="Jarvio atsarginės kopijos")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("now", help="padaryti kopiją dabar")
    sub.add_parser("list", help="parodyti kopijų versijas")
    r = sub.add_parser("restore", help="atkurti iš kopijos")
    r.add_argument("version", nargs="?", default="", help="versija iš `list` (numatyta – naujausia)")
    r.add_argument("--file", help="atkurti iš .jrvb failo")
    r.add_argument("--no-env", action="store_true", help="neperrašyti .env")
    r.add_argument("--force", action="store_true", help="atkurti, net jei Jarvis veikia")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    load_dotenv(ROOT / ".env")

    data_dir = Path(os.environ.get("JARVIS_DATA_DIR", "data") or "data")
    data_dir = data_dir if data_dir.is_absolute() else ROOT / data_dir
    password = _ask("JARVIS_BACKUP_PASSWORD", "Atsarginių kopijų slaptažodis: ", secret=True)
    repo = os.environ.get("JARVIS_BACKUP_REPO", "").strip()
    folder = os.environ.get("JARVIS_BACKUP_DIR", "").strip()
    token = os.environ.get("JARVIS_BACKUP_TOKEN", "").strip()
    if args.cmd != "now" and not getattr(args, "file", None) and not repo and not folder and sys.stdin.isatty():
        # Naujas kompiuteris be .env: paklausiame, iš kur atkurti
        repo = input("GitHub saugykla su kopijomis (tuščia, jei naudojate aplanką): ").strip()
        if not repo:
            folder = input("Aplankas su kopijomis (pvz. C:\\Users\\vardas\\OneDrive\\Jarvis): ").strip()
    if repo and not token and sys.stdin.isatty():
        token = getpass.getpass("GitHub raktas (token): ").strip()
    backup = Backup(data_dir, password, repo, token, folder, root=ROOT)

    try:
        if args.cmd == "now":
            print(backup.run(force=True))
            return 0
        if args.cmd == "list":
            for target in backup.targets:
                print(f"{type(target).__name__.replace('Target', '')}:")
                for version, when in target.versions():
                    print(f"  {version}  {when}")
            return 0
        # restore
        if server_running(os.environ.get("JARVIS_HOST", "127.0.0.1"), int(os.environ.get("JARVIS_PORT", "8765"))) \
                and not args.force:
            print("Jarvis dabar veikia. Uždarykite jo langą ir paleiskite atkūrimą dar kartą (arba --force).")
            return 1
        if len(password) < MIN_PASSWORD:
            raise BackupError("Reikia slaptažodžio, kuriuo kopija buvo užšifruota.")
        if args.file:
            blob = Path(args.file).read_bytes()
        elif backup.targets:
            blob = backup.targets[0].load(args.version)
        else:
            raise BackupError("Nenurodyta, iš kur atkurti: JARVIS_BACKUP_REPO, JARVIS_BACKUP_DIR arba --file.")
        names, saved = restore_zip(decrypt(blob, password), ROOT, data_dir, with_env=not args.no_env)
        print(f"Atkurta {len(names)} failų: {', '.join(names[:12])}{' ...' if len(names) > 12 else ''}")
        if saved:
            print(f"Ankstesni failai išsaugoti: {saved}")
        print("Paleiskite Jarvį iš naujo.")
        return 0
    except BackupError as exc:
        print(f"Klaida: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
