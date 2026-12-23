"""Jarvio prižiūrėtojas: `python -m jarvis.run` (arba `jarvis.bat`).

Vienu langu paleidžia serverį ir balso klientą, juos prižiūri ir pats atsinaujina:
- jei serveris ar balso klientas nulūžta, paleidžia iš naujo (vis rečiau, jei lūžta nuolat);
- kas JARVIS_UPDATE_POLL sekundžių (numatyta 20) pažiūri, ar GitHub `main` šakoje yra nauja versija. Kol laukia
  CI, fone jau paleidžia naujos versijos testus (atskirame aplanke). Kai GitHub patikros (CI) ir testai praeina, palaukia, kol Jarvis baigs kalbėti (pokalbio nepertraukia, ~10 s tylos), atnaujina
  kodą, prireikus paketus, paleidžia testus, perkrauna ir pasako, kas naujo (balsu ir telefone). Jei CI nepraėjo –
  tos versijos nediegia ir praneša. Jei testai nepraeina ar naujas serveris neatsako – grąžina seną versiją;
- JARVIS_UPDATE_POLL=0 – senas būdas: kas JARVIS_UPDATE_CHECK minučių, kai nieko nedaro JARVIS_UPDATE_IDLE s;
- „Jarvis, atsinaujink“ – patikrina iškart.

Išeinant kodu 3 prašoma paleisti prižiūrėtoją iš naujo (pasikeitė jo paties kodas); `jarvis.bat` tai daro.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv

from .config import ROOT, ConfigError, load_settings
from .updater import REQUEST_FILE, Pending, Updater

log = logging.getLogger("jarvis.run")

RESTART_SELF = 3
RESTART_FILE = "restart_request"  # data/ failas: nustatymų vedlys prašo persikrauti su nauju .env
TICK_S = 2.0
QUICK_IDLE_S = 10  # tiek tylos reikia atnaujinti iškart (po CI ar paprašius): tik kad nepertrauktų sakinio
# Jei commit'ui patikrų nėra, tiek palaukiame – gal CI dar neprasidėjo (GitHub jas sukuria per kelias sekundes,
# o nauja versija pastebima tik po sulietimo, todėl ilgai laukti neverta)
CI_NONE_GRACE_S = 30
CI_UNKNOWN_MAX_S = 1800  # GitHub API nepasiekiamas – po pusvalandžio pasikliaujame vietiniais testais


def _env_int(name: str, default: int) -> int:
    try:
        return max(int(os.environ.get(name, "").strip() or default), 0)
    except ValueError:
        return default


class Child:
    """Vienas Jarvio procesas (serveris ar balso klientas)."""

    def __init__(self, name: str, module: str, python: str = sys.executable, root: Path = ROOT,
                 popen: Callable = subprocess.Popen, clock: Callable[[], float] = time.monotonic):
        self.name = name
        self.module = module
        self.python = python
        self.root = root
        self.popen = popen
        self.clock = clock
        self.proc = None
        self.crashes: deque[float] = deque(maxlen=10)
        self.next_start = 0.0
        self.given_up = False

    def start(self) -> None:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)  # kad gautų Ctrl+Break, o ne mūsų Ctrl+C
        log.info("Paleidžiu %s", self.name)
        self.proc = self.popen([self.python, "-m", self.module], cwd=self.root, creationflags=flags)
        self.given_up = False

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self, timeout: float = 15) -> None:
        proc, self.proc = self.proc, None
        if proc is None or proc.poll() is not None:
            return
        log.info("Stabdau %s", self.name)
        try:
            if os.name == "nt":
                proc.send_signal(signal.CTRL_BREAK_EVENT)  # uvicorn tvarkingai baigia darbą
            else:
                proc.terminate()
            proc.wait(timeout)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                pass

    def crashed(self) -> bool:
        """True, jei procesas buvo paleistas ir pats baigėsi (nulūžo)."""
        return self.proc is not None and self.proc.poll() is not None

    def schedule_restart(self) -> float:
        now = self.clock()
        self.crashes.append(now)
        recent = sum(1 for t in self.crashes if now - t < 600)
        delay = min(5 * 2 ** max(recent - 1, 0), 300)
        self.next_start = now + delay
        self.proc = None
        return delay


class Supervisor:
    def __init__(self, updater: Updater, children: list[Child], base_url: str, token: str, data_dir: Path,
                 check_min: int = 60, idle_s: int = 120, ci_poll_s: int = 60, http=None,
                 open_hud: Callable[[], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 spawn: Callable[[Callable[[], None]], None] | None = None):
        self.updater = updater
        self.children = children
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}", "X-Jarvis-Source": "updater"}
        self.data_dir = Path(data_dir)
        self.check_s = check_min * 60
        self.idle_s = idle_s
        self.http = http
        self.open_hud = open_hud
        self.clock = clock
        self.sleep = sleep
        self.next_check = clock() + 120  # pirmas patikrinimas po 2 min., kai viskas jau pasileido
        self.ci_poll_s = ci_poll_s
        self.next_poll = clock() + 30
        self.ci_sha = ""  # GitHub versija, kurios CI laukiame
        self.ci_since = 0.0
        self.ci_done = ""  # versija, dėl kurios jau nuspręsta (nebeklausiame GitHub API kas minutę)
        self.ci_passed = ""  # versija, kurios CI jau praėjo (laukiame tik testų fone)
        # Testai fone: sha -> None (dar vyksta) arba (ok, klaida); ok None – patikrinti nepavyko
        self.pretests: dict[str, tuple[bool | None, str] | None] = {}
        self.spawn = spawn or (lambda fn: threading.Thread(target=fn, name="jarvis-pretest", daemon=True).start())
        self.pending: Pending | None = None
        self.pending_manual = False
        self.exit_code: int | None = None

    # ---- ryšys su serveriu ----
    def _client(self):
        if self.http is None:
            import httpx

            self.http = httpx.Client(timeout=5)
        return self.http

    def _get(self, path: str) -> dict | None:
        try:
            r = self._client().get(self.base_url + path, headers=self.headers)
            return r.json() if r.status_code == 200 else None
        except Exception:
            return None

    def healthy(self) -> bool:
        return (self._get("/health") or {}).get("status") == "ok"

    def quiet(self, idle_s: float) -> bool:
        """Ar galima perkrauti: Jarvis nekalba, negalvoja ir niekas su juo nebendravo bent idle_s sekundžių."""
        act = self._get("/activity")
        if act is None:
            return True  # serveris neatsako – nėra ko pertraukti
        return not act.get("busy") and float(act.get("idle_s", 0)) >= idle_s

    def notify(self, text: str) -> None:
        """Jarvis tai pasako balsu ir parodo telefone (rūšis „update“: telefonas dar pasitikrina programėlės versiją)."""
        log.info("%s", text)
        try:
            self._client().post(self.base_url + "/notify", headers=self.headers,
                                json={"text": text[:500], "kind": "update"})
        except Exception:
            pass

    def wait_healthy(self, timeout: float = 120) -> bool:
        end = self.clock() + timeout
        while self.clock() < end:
            if self.healthy():
                return True
            server = self.children[0]
            if server.crashed():
                return False
            self.sleep(2)
        return False

    # ---- procesai ----
    def start_all(self) -> None:
        for c in self.children:
            c.start()

    def stop_all(self) -> None:
        for c in reversed(self.children):
            c.stop()

    def restart_all(self) -> bool:
        self.stop_all()
        self.start_all()
        return self.wait_healthy()

    def watch_children(self) -> None:
        now = self.clock()
        for c in self.children:
            if c.given_up:
                continue
            if c.crashed():
                code = c.proc.returncode
                delay = c.schedule_restart()
                recent = sum(1 for t in c.crashes if now - t < 600)
                if c.name != "serveris" and recent >= 5:
                    c.given_up = True
                    self.notify(f"Jarvio {c.name} nuolat lūžta (kodas {code}), daugiau nebeperleidžiu. "
                                "Pažiūrėkite Jarvio langą.")
                    continue
                log.warning("%s baigėsi (kodas %s), paleisiu po %d s", c.name, code, delay)
            elif c.proc is None and c.next_start and now >= c.next_start:
                c.next_start = 0.0
                c.start()

    # ---- atnaujinimas ----
    def take_request(self) -> bool:
        flag = self.data_dir / REQUEST_FILE
        if flag.exists():
            try:
                flag.unlink()
            except OSError:
                pass
            return True
        return False

    def reload_settings(self) -> None:
        """Pasikeitė .env (setup_wizard): perkrauna procesus, kai Jarvis tyli."""
        flag = self.data_dir / RESTART_FILE
        if not flag.exists() or not self.quiet(QUICK_IDLE_S):
            return
        try:
            flag.unlink()
        except OSError:
            return  # kitaip persikrautume be galo
        load_dotenv(ROOT / ".env", override=True)  # vaikai paveldi mūsų aplinką, todėl atnaujiname ją
        if self.restart_all():
            self.notify("Nauji nustatymai įjungti.")
        else:
            log.warning("Perkrovus su naujais nustatymais serveris neatsako. Patikrinkite .env")

    def poll_ci(self, now: float) -> None:
        """Ar GitHub yra nauja versija ir ar jos CI jau praėjo. Praėjus – atnaujiname iškart (kai Jarvis tyli)."""
        sha = self.updater.remote_head()
        if not sha or sha == self.ci_done or sha == self.updater.head():
            return
        state = self.updater.state()
        if sha in (state.get("bad"), state.get("ci_failed")):
            return
        if sha != self.ci_sha:
            self.ci_sha, self.ci_since = sha, now
            log.info("GitHub atsirado nauja versija %s, laukiu CI", sha[:7])
            self.start_pretest(sha)
        if self.ci_passed != sha:
            status = self.updater.ci_status(sha)
            waited = now - self.ci_since
            if status == "pending" or (status == "none" and waited < CI_NONE_GRACE_S) or \
                    (status is None and waited < CI_UNKNOWN_MAX_S):
                return
            if status == "failure":
                self.ci_done = sha
                self.updater.save_state(ci_failed=sha)
                self.notify(f"Nauja Jarvio versija {sha[:7]} nepraėjo GitHub patikrų, todėl jos nediegiu.")
                return
            self.ci_passed = sha
        tested = self.pretests.get(sha)
        if sha in self.pretests and tested is None:
            return  # testai fone dar vyksta (~1 min.)
        self.ci_done = sha
        if tested is not None and tested[0] is False:
            self.updater.save_state(bad=sha)
            self.notify(f"Nauja Jarvio versija {sha[:7]} nepraėjo testų, todėl jos nediegiu. {tested[1][-300:]}")
            return
        found = self.updater.check()
        if isinstance(found, str):
            if found != "naujausia":
                log.info("Atnaujinimas praleistas: %s", found)
            return
        if found.new != sha:
            self.ci_done = ""  # kol laukėme, atsirado dar naujesnė – palauksime jos CI
            return
        found.pretested = bool(tested and tested[0])
        log.info("CI%s praėjo, atnaujinu į %s (%d pakeitimai), kai Jarvis baigs kalbėti",
                 " ir testai" if found.pretested else "", sha[:7], found.commits)
        self.pending, self.pending_manual = found, True

    def start_pretest(self, sha: str) -> None:
        """Naujos versijos testai fone, kol laukiama CI: tada perkraunant jų laukti nebereikia."""
        pretest = getattr(self.updater, "pretest", None)
        if not callable(pretest) or sha in self.pretests:
            return
        self.pretests = {sha: None}  # senesnių versijų rezultatai nebeaktualūs

        def run() -> None:
            started = time.monotonic()
            try:
                result = pretest(sha)
            except Exception as exc:
                result = (None, str(exc))
            if result[0] is None:
                log.info("Testų fone nepaleidau (%s) – paleisiu diegdamas", result[1])
            else:
                log.info("Testai fone %s per %.0f s (%s)", "praėjo" if result[0] else "NEPRAĖJO",
                         time.monotonic() - started, sha[:7])
            self.pretests[sha] = result

        self.spawn(run)

    def tick(self) -> None:
        self.watch_children()
        self.reload_settings()
        manual = self.take_request()
        now = self.clock()
        if self.pending is None and not manual and self.ci_poll_s and now >= self.next_poll:
            self.next_poll = now + self.ci_poll_s
            self.poll_ci(now)
        hourly = not self.ci_poll_s and self.check_s and now >= self.next_check
        if self.pending is None and (manual or hourly):
            self.next_check = now + (self.check_s or 3600)
            found = self.updater.check()
            if isinstance(found, str):
                if manual:
                    self.notify("Jarvis jau naujausios versijos." if found == "naujausia" else found)
                elif found != "naujausia":
                    log.info("Atnaujinimas praleistas: %s", found)
                return
            self.pending, self.pending_manual = found, manual
            log.info("Rasta nauja versija %s (%d pakeitimai), laukiu ramios minutės", found.new[:7], found.commits)
            if manual:
                self.notify("Radau naują versiją. Atsinaujinsiu, kai baigsime kalbėti.")
        if self.pending is not None and self.quiet(QUICK_IDLE_S if self.pending_manual else self.idle_s):
            pending, self.pending = self.pending, None
            self.install(pending)

    def install(self, p: Pending) -> None:
        result = self.updater.apply(p)
        if not result.ok:
            self.notify(result.text)
            return
        if p.self_changed:
            # Prižiūrėtojo kodas pasikeitė: jarvis.bat paleis jį (ir viską kitą) iš naujo
            self.updater.save_state(announce=result.text, pending_files=p.files)
            self.stop_all()
            self.exit_code = RESTART_SELF
            return
        if not self.restart_all() or not self.voice_survives():
            self.updater.rollback(p, "Nauja versija nepasileido.")
            self.restart_all()
            self.notify("Nauja Jarvio versija nepasileido, todėl grąžinau ankstesnę. Pažiūrėkite Jarvio langą.")
            return
        self.notify(result.text)

    def voice_survives(self, wait_s: float = 20) -> bool:
        voice = [c for c in self.children[1:] if not c.given_up]
        if not voice:
            return True
        self.sleep(wait_s)
        return all(c.alive() for c in voice)

    def announce_after_self_restart(self) -> None:
        text = self.updater.state().get("announce")
        if text:
            self.updater.save_state(announce="")
            self.notify(text)

    def rollback_self_update(self) -> bool:
        """Po prižiūrėtojo atsinaujinimo serveris nepasileido: grąžina ankstesnę versiją ir paleidžia iš naujo."""
        state = self.updater.state()
        if not state.get("announce") or not state.get("previous") or not state.get("version"):
            return False
        p = Pending(state["previous"], state["version"], 0, list(state.get("pending_files") or []))
        self.stop_all()
        self.updater.rollback(p, "Nauja versija nepasileido.")
        self.updater.save_state(previous="", announce="Nauja Jarvio versija nepasileido, todėl grąžinau "
                                                      "ankstesnę. Pažiūrėkite Jarvio langą.")
        return True

    def run(self) -> int:
        self.updater.save_state(supervisor_pid=os.getpid())
        (self.data_dir / RESTART_FILE).unlink(missing_ok=True)  # ką tik paleisti jau skaitome naują .env
        self.start_all()
        if self.wait_healthy():
            self_restart = bool(self.updater.state().get("announce"))
            self.announce_after_self_restart()
            if self.open_hud and not self_restart:  # po savaiminio atnaujinimo HUD langas jau atidarytas
                try:
                    self.open_hud()
                except Exception as exc:
                    log.warning("Nepavyko atidaryti HUD: %s", exc)
        elif self.rollback_self_update():
            return RESTART_SELF
        try:
            while self.exit_code is None:
                self.tick()
                self.sleep(TICK_S)
        except KeyboardInterrupt:
            log.info("Baigiu darbą")
            self.exit_code = 0
        finally:
            self.stop_all()
            self.updater.save_state(supervisor_pid=0)
        return self.exit_code


def _edge_path() -> str | None:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            exe = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if exe.exists():
                return str(exe)
    return None


def hud_opener(base_url: str, token: str, popen: Callable = subprocess.Popen,
               edge: Callable[[], str | None] = _edge_path, browser: Callable[[str], object] | None = None):
    """Grąžina funkciją, kuri atidaro HUD atskirame Edge lange (be adreso juostos).

    Slaptažodis perduodamas po # (į serverį nesiunčiamas): HUD jį išsaugo ir iškart pašalina iš adreso.
    """
    from urllib.parse import quote

    url = f"{base_url.rstrip('/')}/hud#token={quote(token, safe='')}"

    def open_hud() -> None:
        exe = edge()
        if exe:
            popen([exe, f"--app={url}"])
        else:
            import webbrowser

            (browser or webbrowser.open)(url)
        log.info("Atidariau HUD ekraną")

    return open_hud


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m jarvis.run", description="Jarvis: serveris, balsas ir atnaujinimai")
    parser.add_argument("--no-voice", action="store_true", help="be balso kliento (tik serveris)")
    parser.add_argument("--no-hud", action="store_true", help="neatidaryti HUD ekrano")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    from .logfile import setup as setup_file_log

    setup_file_log("jarvis-run")  # logs/jarvis-run.log: lieka pėdsakas, net jei konsolė uždaryta

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Nustatymų klaida: {exc}", file=sys.stderr)
        return 2
    voice = not args.no_voice and os.environ.get("JARVIS_RUN_VOICE", "1").strip().lower() not in ("0", "ne", "false")
    data_dir = settings.data_dir or ROOT / "data"
    host = "127.0.0.1" if settings.host in ("0.0.0.0", "::", "") else settings.host
    children = [Child("serveris", "jarvis.server")]
    if voice:
        children.append(Child("balso klientas", "jarvis.voice"))
    updater = Updater(data_dir, branch=os.environ.get("JARVIS_UPDATE_BRANCH", "main").strip() or "main", voice=voice,
                      run_tests=os.environ.get("JARVIS_UPDATE_TESTS", "1").strip() not in ("0", "ne", "false"))
    base_url = f"http://{host}:{settings.port}"
    hud = not args.no_hud and os.environ.get("JARVIS_RUN_HUD", "1").strip().lower() not in ("0", "ne", "false")
    sup = Supervisor(updater, children, base_url, settings.token, data_dir,
                     open_hud=hud_opener(base_url, settings.token) if hud else None,
                     check_min=_env_int("JARVIS_UPDATE_CHECK", 60), idle_s=_env_int("JARVIS_UPDATE_IDLE", 120),
                     ci_poll_s=_env_int("JARVIS_UPDATE_POLL", 20))
    if sup.healthy():
        if sup.open_hud:  # paspaudus nuorodą antrą kartą: Jarvis jau veikia, tad tik parodome HUD
            sup.open_hud()
            print("Jarvis jau veikia: atidariau HUD langą.")
            return 0
        print("Jarvio serveris jau veikia. Uždarykite seną serverio langą ir paleiskite iš naujo.", file=sys.stderr)
        return 1
    mode = (f"iškart po GitHub CI (tikrinu kas {sup.ci_poll_s} s)" if sup.ci_poll_s
            else f"kas {sup.check_s // 60} min." if sup.check_s else "tik paprašius")
    log.info("Jarvis paleistas (%s). Atnaujinimai: %s", updater.version(), mode)
    return sup.run()


if __name__ == "__main__":
    raise SystemExit(main())
