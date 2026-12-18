"""Savaiminis atnaujinimas (jarvis.updater, jarvis.run) ir atsarginės kopijos (jarvis.backup)."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jarvis import backup as bk
from jarvis.run import RESTART_SELF, Child, Supervisor
from jarvis.server import create_app
from jarvis.updater import REQUEST_FILE, Pending, Result, UpdateCommands, Updater, _title, describe, run_cmd

from .test_jarvis import TOKEN, make_settings

HAS_GIT = shutil.which("git") is not None
needs_git = pytest.mark.skipif(not HAS_GIT, reason="nėra git")


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo: Path, name: str, content: str, msg: str) -> str:
    (repo / name).write_text(content, encoding="utf-8")
    sh(repo, "add", name)
    sh(repo, "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-q", "-m", msg)
    return sh(repo, "rev-parse", "HEAD")


@pytest.fixture
def repos(tmp_path):
    """origin (bare), laptopo kopija ir „kūrėjo“ kopija, iš kurios stumiami nauji pakeitimai."""
    origin = tmp_path / "origin.git"
    sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    dev = tmp_path / "dev"
    sh(tmp_path, "clone", "-q", str(origin), str(dev))
    sh(dev, "checkout", "-q", "-b", "main")
    commit(dev, "app.py", "v1", "pirmas")
    sh(dev, "push", "-q", "origin", "main")
    laptop = tmp_path / "laptop"
    sh(tmp_path, "clone", "-q", str(origin), str(laptop))
    return origin, dev, laptop


def make_updater(laptop: Path, tmp_path: Path, tests=(0, "")) -> Updater:
    u = Updater(tmp_path / "data", root=laptop, runner=lambda cmd, t=300: run_cmd(cmd, t, laptop), clock=lambda: 1000.0)
    u.pip_calls = []

    def pip():
        u.pip_calls.append(1)
        return 0, ""

    u.pip_install = pip
    u.tests = lambda: tests
    return u


# ---------- Updater ----------

@needs_git
def test_no_update_when_current(repos, tmp_path):
    _, _, laptop = repos
    assert make_updater(laptop, tmp_path).update() is None


@needs_git
def test_update_fast_forwards_and_installs_requirements(repos, tmp_path):
    _, dev, laptop = repos
    commit(dev, "app.py", "v2", "antras")
    new = commit(dev, "requirements.txt", "httpx\n", "paketai")
    sh(dev, "push", "-q", "origin", "main")
    u = make_updater(laptop, tmp_path)
    found = u.check()
    assert isinstance(found, Pending) and found.commits == 2 and found.requirements_changed
    result = u.apply(found)
    assert result.ok and "2 nauji pakeitimai" in result.text
    assert u.head() == new and (laptop / "app.py").read_text() == "v2"
    assert u.pip_calls == [1]
    assert u.state()["version"] == new


@needs_git
def test_failed_tests_roll_back_and_skip_that_version(repos, tmp_path):
    _, dev, laptop = repos
    old = sh(laptop, "rev-parse", "HEAD")
    commit(dev, "app.py", "sugedęs", "blogas")
    sh(dev, "push", "-q", "origin", "main")
    u = make_updater(laptop, tmp_path, tests=(1, "FAILED tests/test_x.py"))
    result = u.update()
    assert not result.ok and "Grąžinau ankstesnę versiją" in result.text
    assert u.head() == old and (laptop / "app.py").read_text() == "v1"
    # Ta pati bloga versija nebebandoma
    again = u.check()
    assert isinstance(again, str) and "neveikė" in again


@needs_git
def test_local_changes_block_update(repos, tmp_path):
    _, dev, laptop = repos
    commit(dev, "app.py", "v2", "antras")
    sh(dev, "push", "-q", "origin", "main")
    (laptop / "app.py").write_text("ranka pakeista")
    found = make_updater(laptop, tmp_path).check()
    assert isinstance(found, str) and "pakeisti" in found
    assert (laptop / "app.py").read_text() == "ranka pakeista"


@needs_git
def test_other_branch_is_not_updated(repos, tmp_path):
    _, _, laptop = repos
    sh(laptop, "checkout", "-q", "-b", "bandymas")
    found = make_updater(laptop, tmp_path).check()
    assert isinstance(found, str) and "bandymas" in found


def test_pending_flags():
    p = Pending("a", "b", 1, ["jarvis/run.py", "requirements-voice.txt"])
    assert p.self_changed and p.requirements_changed
    assert not Pending("a", "b", 1, ["jarvis/server.py"]).self_changed


# ---------- Prižiūrėtojas ----------

class FakeProc:
    def __init__(self):
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0

    send_signal = lambda self, sig: self.terminate()  # noqa: E731

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


class FakeHttp:
    def __init__(self):
        self.activity = {"busy": False, "idle_s": 999}
        self.healthy = True
        self.notes: list[str] = []

    def get(self, url, headers=None):
        class R:
            status_code = 200

        r = R()
        if url.endswith("/health"):
            r.json = lambda: {"status": "ok" if self.healthy else "bad"}
        else:
            r.json = lambda: self.activity
        return r

    def post(self, url, headers=None, json=None):
        self.notes.append(json["text"])


class FakeUpdater:
    def __init__(self, found, result_ok=True):
        self.found = found
        self.result_ok = result_ok
        self.applied = []
        self.rolled_back = []
        self._state = {}
        self.remote = "a"
        self.ci = "success"
        self.ci_calls = 0

    def remote_head(self):
        return self.remote

    def head(self):
        return "a"

    def ci_status(self, sha):
        self.ci_calls += 1
        return self.ci

    def check(self):
        return self.found

    def apply(self, p):
        self.applied.append(p)
        return Result(self.result_ok, "Atsinaujinau: 1 naujas pakeitimas." if self.result_ok else "Testai nepraėjo.", p)

    def rollback(self, p, reason):
        self.rolled_back.append(p)
        return Result(False, reason, p)

    def state(self):
        return dict(self._state)

    def save_state(self, **kw):
        self._state.update(kw)
        return self._state


def make_sup(tmp_path, found, result_ok=True, voice=False, ci_poll_s=0):
    children = [Child("serveris", "jarvis.server", popen=lambda *a, **k: FakeProc())]
    if voice:
        children.append(Child("balso klientas", "jarvis.voice", popen=lambda *a, **k: FakeProc()))
    http = FakeHttp()
    now = [0.0]
    sup = Supervisor(FakeUpdater(found, result_ok), children, "http://127.0.0.1:8765", TOKEN, tmp_path,
                     check_min=60, idle_s=120, ci_poll_s=ci_poll_s, http=http, clock=lambda: now[0],
                     sleep=lambda s: None)
    sup.start_all()
    return sup, http, now


def test_supervisor_waits_for_quiet_before_restart(tmp_path):
    p = Pending("a", "b", 1, ["jarvis/server.py"])
    sup, http, now = make_sup(tmp_path, p)
    http.activity = {"busy": True, "idle_s": 0}
    now[0] = 500
    sup.tick()
    assert sup.pending is p and sup.updater.applied == []  # vidury pokalbio – laukiame
    http.activity = {"busy": False, "idle_s": 30}
    sup.tick()
    assert sup.updater.applied == []  # dar per mažai tylos
    http.activity = {"busy": False, "idle_s": 200}
    sup.tick()
    assert sup.updater.applied == [p] and sup.pending is None
    assert http.notes[-1].startswith("Atsinaujinau")
    assert sup.children[0].alive()


def test_supervisor_rolls_back_when_new_server_does_not_start(tmp_path):
    p = Pending("a", "b", 1, ["jarvis/server.py"])
    sup, http, now = make_sup(tmp_path, p)
    now[0] = 500
    http.healthy = False

    def popen(*a, **k):
        proc = FakeProc()
        proc.returncode = 1  # iškart nulūžta
        return proc

    sup.children[0].popen = popen
    sup.tick()
    assert sup.updater.rolled_back == [p]
    assert "grąžinau ankstesnę" in http.notes[-1]


def test_supervisor_exits_to_restart_itself(tmp_path):
    p = Pending("a", "b", 1, ["jarvis/run.py"])
    sup, http, now = make_sup(tmp_path, p)
    now[0] = 500
    sup.tick()
    assert sup.exit_code == RESTART_SELF
    assert sup.updater.state()["announce"].startswith("Atsinaujinau")
    assert not sup.children[0].alive()


def test_updates_right_after_ci_passes(tmp_path):
    p = Pending("a", "b", 1, ["jarvis/server.py"], ["Kompiuteris: naujas video"])
    sup, http, now = make_sup(tmp_path, p, ci_poll_s=60)
    sup.updater.remote, sup.updater.ci = "b", "pending"
    now[0] = 40
    sup.tick()
    assert sup.pending is None and sup.updater.applied == []  # CI dar vyksta
    sup.updater.ci = "success"
    http.activity = {"busy": True, "idle_s": 0}
    now[0] = 100
    sup.tick()
    assert sup.pending is p and sup.updater.applied == []  # Jarvis kalba – nepertraukiame
    http.activity = {"busy": False, "idle_s": 12}  # užtenka trumpos tylos, 2 min. nebelaukiame
    sup.tick()
    assert sup.updater.applied == [p]
    assert http.notes[-1].startswith("Atsinaujinau")


def test_failed_ci_is_not_installed_and_announced_once(tmp_path):
    sup, http, now = make_sup(tmp_path, Pending("a", "b", 1, ["x.py"]), ci_poll_s=60)
    sup.updater.remote, sup.updater.ci = "b", "failure"
    for t in (40, 100, 160):
        now[0] = t
        sup.tick()
    assert sup.updater.applied == [] and sup.pending is None
    assert sup.updater.state()["ci_failed"] == "b"
    assert len(http.notes) == 1 and "nepraėjo GitHub patikrų" in http.notes[0]
    assert sup.updater.ci_calls == 1  # dėl tos pačios versijos GitHub API daugiau neklausiame


def test_commit_without_ci_waits_a_little(tmp_path):
    p = Pending("a", "b", 1, ["README.md"])
    sup, http, now = make_sup(tmp_path, p, ci_poll_s=60)
    sup.updater.remote, sup.updater.ci = "b", "none"
    now[0] = 40
    sup.tick()
    assert sup.pending is None  # gal CI dar neprasidėjo
    now[0] = 200
    sup.tick()
    assert sup.updater.applied == [p]


def test_ci_status_from_github_checks():
    answers = {}
    u = Updater(Path("."), runner=lambda cmd, t=300: (0, "https://github.com/Almintas/jarvis.git"),
                fetch=lambda url: answers["runs" if "check-runs" in url else "status"])
    assert u.github_repo() == "Almintas/jarvis"
    empty = {"statuses": [], "state": "pending"}
    answers.update(runs={"check_runs": []}, status=empty)
    assert u.ci_status("b") == "none"
    answers["runs"] = {"check_runs": [{"status": "in_progress", "conclusion": None}]}
    assert u.ci_status("b") == "pending"
    answers["runs"] = {"check_runs": [{"status": "completed", "conclusion": "success"},
                                      {"status": "completed", "conclusion": "skipped"}]}
    assert u.ci_status("b") == "success"
    answers["runs"] = {"check_runs": [{"status": "completed", "conclusion": "failure"}]}
    assert u.ci_status("b") == "failure"
    answers["runs"] = None
    assert u.ci_status("b") is None


def test_describe_tells_what_is_new():
    assert _title("Merge pull request #75 from Almintas/feature/x\x1fKompiuteris: naujas video\n\nplačiau") == \
        "Kompiuteris: naujas video"
    assert _title("Pataisyta klaida\x1f") == "Pataisyta klaida"
    text = describe(Pending("a", "b", 1, ["android/app/x.kt"], ["Televizorius: komandos"]))
    assert text == ("Atsinaujinau: 1 naujas pakeitimas. Kas naujo: Televizorius: komandos. "
                    "Telefono programėlė irgi atnaujinta.")


@needs_git
def test_remote_head_and_merged_pr_title(repos, tmp_path):
    _, dev, laptop = repos
    sh(dev, "checkout", "-q", "-b", "feature")
    commit(dev, "app.py", "v2", "darbinis commit")
    sh(dev, "checkout", "-q", "main")
    sh(dev, "-c", "user.name=T", "-c", "user.email=t@t", "merge", "-q", "--no-ff", "feature",
       "-m", "Merge pull request #9 from T/feature", "-m", "Naujas HUD")
    sh(dev, "push", "-q", "origin", "main")
    u = make_updater(laptop, tmp_path)
    assert u.remote_head() == sh(dev, "rev-parse", "HEAD")
    found = u.check()
    assert isinstance(found, Pending) and found.commits == 1 and found.subjects == ["Naujas HUD"]


def test_manual_request_checks_now(tmp_path):
    sup, http, now = make_sup(tmp_path, "naujausia")
    (tmp_path / REQUEST_FILE).write_text("1")
    sup.tick()
    assert http.notes == ["Jarvis jau naujausios versijos."]
    assert not (tmp_path / REQUEST_FILE).exists()


def test_crashed_voice_client_is_restarted_then_given_up(tmp_path):
    sup, http, now = make_sup(tmp_path, "naujausia", voice=True)
    voice = sup.children[1]
    for i in range(5):
        voice.proc.returncode = 1
        now[0] += 1
        sup.watch_children()
        if voice.given_up:
            break
        now[0] = voice.next_start
        sup.watch_children()
        assert voice.alive()
    assert voice.given_up and "nuolat lūžta" in http.notes[-1]


# ---------- Balso komandos ----------

def test_update_commands_match():
    u = UpdateCommands(Updater(Path("/nonexistent")), pid_alive=lambda pid: True)
    assert u.match("Jarvis, atsinaujink") == ("jarvis_update", {"action": "update"})
    assert u.match("atnaujink save") == ("jarvis_update", {"action": "update"})
    assert u.match("ar yra Jarvio atnaujinimų") == ("jarvis_update", {"action": "update"})
    assert u.match("kokia tavo versija") == ("jarvis_update", {"action": "status"})
    assert u.match("ar yra atnaujinimų") is None  # Windows atnaujinimai – pc_health
    assert u.match("atnaujink naršyklę") is None


def test_update_request_needs_supervisor(tmp_path):
    up = Updater(tmp_path)
    cmds = UpdateCommands(up, pid_alive=lambda pid: False)
    assert "jarvis.bat" in cmds.request()
    assert not (tmp_path / REQUEST_FILE).exists()
    up.save_state(supervisor_pid=123)
    cmds = UpdateCommands(up, pid_alive=lambda pid: pid == 123)
    assert "Tikrinu" in cmds.request()
    assert (tmp_path / REQUEST_FILE).exists()


def test_backup_match():
    b = bk.Backup(Path("/x"))
    assert b.match("padaryk atsarginę kopiją") == ("backup", {"action": "now"})
    assert b.match("Jarvis, kada buvo atsarginė kopija") == ("backup", {"action": "status"})
    assert b.match("atsarginis planas") is None


# ---------- Serveris ----------

def test_server_activity_and_voice_commands(tmp_path):
    app = create_app(make_settings(tmp_path))
    c = TestClient(app)
    h = {"Authorization": f"Bearer {TOKEN}"}
    assert c.get("/activity").status_code == 401
    a = c.get("/activity", headers=h).json()
    assert a["busy"] is False and a["idle_s"] >= 0
    c.post("/state", headers=h, json={"state": "speaking", "text": "Labas"})
    assert c.get("/activity", headers=h).json()["busy"] is True
    c.post("/state", headers=h, json={"state": "idle"})
    assert c.get("/activity", headers=h).json()["idle_s"] < 5
    r = c.post("/command", headers=h, json={"text": "padaryk atsarginę kopiją"}).json()
    assert "JARVIS_BACKUP" in r["reply"]
    assert "backup" in app.state.toolbox.names and "jarvis_update" in app.state.toolbox.names


# ---------- Atsarginės kopijos ----------

def test_encrypt_roundtrip_and_wrong_password():
    blob = bk.encrypt(b"slapta", "labai-ilgas-slaptazodis")
    assert b"slapta" not in blob
    assert bk.decrypt(blob, "labai-ilgas-slaptazodis") == b"slapta"
    with pytest.raises(bk.BackupError, match="slaptažodis"):
        bk.decrypt(blob, "kitas-ilgas-slaptazodis")


def make_home(tmp_path) -> tuple[Path, Path]:
    root = tmp_path / "jarvis"
    data = root / "data"
    (data / "security").mkdir(parents=True)
    (data / "faces").mkdir()
    (data / "notes.json").write_text('{"notes": ["pienas"]}')
    (data / "memory.json").write_text('{"facts": []}')
    (data / "faces" / "owner.npy").write_bytes(b"\x01\x02")
    (data / "security" / "photo.jpg").write_bytes(b"jpg")
    (data / "backup_state.json").write_text("{}")
    (root / "config").mkdir()
    (root / "config" / "automations.json").write_text("[]")
    (root / ".env").write_text("JARVIS_TOKEN=slaptas\n")
    return root, data


def test_collect_skips_photos_and_state(tmp_path):
    root, data = make_home(tmp_path)
    names = [n for n, _ in bk.collect(root, data)]
    assert names == ["data/faces/owner.npy", "data/memory.json", "data/notes.json", "config/automations.json", ".env"]
    assert bk.archive(bk.collect(root, data)) == bk.archive(bk.collect(root, data))  # pastovu


def test_folder_backup_skips_unchanged_and_restores(tmp_path):
    root, data = make_home(tmp_path)
    folder = tmp_path / "OneDrive" / "Jarvis"
    b = bk.Backup(data, "labai-ilgas-slaptazodis", folder=str(folder), root=root)
    assert "padaryta: 5 failai" in b.run()
    assert "niekas nepasikeitė" in b.run()
    assert len(list(folder.glob("*.jrvb"))) == 1
    assert b"pienas" not in next(folder.glob("*.jrvb")).read_bytes()
    assert "Paskutinė atsarginė kopija" in b.status()

    (data / "notes.json").write_text('{"notes": []}')
    (root / ".env").write_text("JARVIS_TOKEN=naujas\n")
    blob = b.targets[0].load()
    names, saved = bk.restore_zip(bk.decrypt(blob, b.password), root, data, with_env=False)
    assert "pienas" in (data / "notes.json").read_text()
    assert (root / ".env").read_text() == "JARVIS_TOKEN=naujas\n"  # --no-env
    assert ".env" not in names and saved is not None
    assert "data/notes.json" in zipfile.ZipFile(saved).namelist()


def test_restore_rejects_unsafe_paths(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "x")
        zf.writestr("jarvis/server.py", "x")
        zf.writestr("data/ok.json", "{}")
    names, _ = bk.restore_zip(buf.getvalue(), tmp_path / "root", tmp_path / "root" / "data")
    assert names == ["data/ok.json"]
    assert not (tmp_path / "evil.txt").exists()


def test_backup_needs_password(tmp_path):
    b = bk.Backup(tmp_path, "trumpas", folder=str(tmp_path / "f"))
    assert not b.configured
    with pytest.raises(bk.BackupError, match="JARVIS_BACKUP_PASSWORD"):
        b.run()


@needs_git
def test_repo_backup_versions(tmp_path):
    root, data = make_home(tmp_path)
    remote = tmp_path / "backup.git"
    sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    clock = [1_700_000_000.0]
    b = bk.Backup(data, "labai-ilgas-slaptazodis", repo=str(remote), root=root, clock=lambda: clock[0])
    b.run()
    (data / "notes.json").write_text('{"notes": ["duona"]}')
    clock[0] += 3600
    b.run()
    versions = b.targets[0].versions()
    assert len(versions) == 2
    newest = bk.decrypt(b.targets[0].load(), b.password)
    oldest = bk.decrypt(b.targets[0].load(versions[-1][0]), b.password)
    assert b"duona" in zipfile.ZipFile(io.BytesIO(newest)).read("data/notes.json")
    assert b"pienas" in zipfile.ZipFile(io.BytesIO(oldest)).read("data/notes.json")
    state = json.loads((data / "backup_state.json").read_text())
    assert state["files"] == 5 and not state["error"]


def test_git_token_not_in_argv():
    env = bk._git_env("ghp_secret")
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert "ghp_secret" not in env["GIT_CONFIG_VALUE_0"]  # base64
    assert bk._hide("fatal ghp_secret", "ghp_secret") == "fatal ***"


def _run_once(sup):
    sup.sleep = lambda s: (_ for _ in ()).throw(KeyboardInterrupt())  # pirmas tick'as baigia darbą
    return sup.run()


def test_supervisor_opens_hud_once_on_start(tmp_path):
    sup, http, now = make_sup(tmp_path, "naujausia")
    opened = []
    sup.open_hud = lambda: opened.append(1)
    assert _run_once(sup) == 0
    assert opened == [1]


def test_supervisor_does_not_reopen_hud_after_self_update(tmp_path):
    sup, http, now = make_sup(tmp_path, "naujausia")
    sup.updater.save_state(announce="Atsinaujinau.")
    opened = []
    sup.open_hud = lambda: opened.append(1)
    _run_once(sup)
    assert opened == [] and http.notes == ["Atsinaujinau."]


def test_hud_opener_uses_edge_app_window_with_token_in_fragment():
    from jarvis.run import hud_opener

    calls = []
    hud_opener("http://127.0.0.1:8765/", "a&b c", popen=calls.append, edge=lambda: "C:/Edge/msedge.exe")()
    assert calls == [["C:/Edge/msedge.exe", "--app=http://127.0.0.1:8765/hud#token=a%26b%20c"]]
    opened = []
    hud_opener("http://127.0.0.1:8765", "t", popen=calls.append, edge=lambda: None, browser=opened.append)()
    assert opened == ["http://127.0.0.1:8765/hud#token=t"]



def test_second_launch_only_opens_hud_when_jarvis_already_runs(monkeypatch, tmp_path):
    import jarvis.run as run

    opened = []
    monkeypatch.setenv("JARVIS_TOKEN", "x" * 40)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("jarvis.logfile.setup", lambda *_: None)
    monkeypatch.setattr(run, "hud_opener", lambda *a, **k: lambda: opened.append(1))
    monkeypatch.setattr(run.Supervisor, "healthy", lambda self: True)
    monkeypatch.setattr(run.Supervisor, "run", lambda self: pytest.fail("antras Jarvis neturi pasileisti"))
    assert run.main(["--no-voice"]) == 0
    assert opened == [1]
    assert run.main(["--no-voice", "--no-hud"]) == 1  # be HUD: kaip anksčiau, klaida

# ---------- Greitas atnaujinimas: testai fone, kol laukiama CI ----------

class PretestUpdater(FakeUpdater):
    def __init__(self, found, result=(True, "")):
        super().__init__(found)
        self.result = result
        self.pretested: list[str] = []

    def pretest(self, sha):
        self.pretested.append(sha)
        return self.result


def make_pretest_sup(tmp_path, found, result=(True, "")):
    jobs = []
    sup, http, now = make_sup(tmp_path, found, ci_poll_s=20)
    sup.updater = PretestUpdater(found, result)
    sup.spawn = jobs.append  # testai „fone“ – paleidžiame patys, kada norime
    sup.updater.remote, sup.updater.ci = "b", "success"
    return sup, http, now, jobs


def test_tests_run_in_background_while_ci_runs_and_are_not_repeated(tmp_path):
    p = Pending("a", "b", 1, ["jarvis/server.py"])
    sup, http, now, jobs = make_pretest_sup(tmp_path, p)
    now[0] = 40
    sup.tick()
    assert len(jobs) == 1 and sup.pending is None  # CI praėjo, bet testai dar vyksta
    jobs[0]()
    assert sup.updater.pretested == ["b"]
    now[0] = 60
    sup.tick()
    assert sup.updater.applied == [p] and p.pretested  # diegiant testų nebekartojame
    assert http.notes[-1].startswith("Atsinaujinau")


def test_version_failing_background_tests_is_not_installed(tmp_path):
    p = Pending("a", "b", 1, ["jarvis/server.py"])
    sup, http, now, jobs = make_pretest_sup(tmp_path, p, result=(False, "1 failed"))
    now[0] = 40
    sup.tick()
    jobs[0]()
    now[0] = 60
    sup.tick()
    assert sup.updater.applied == [] and sup.updater.state()["bad"] == "b"
    assert "nepraėjo testų" in http.notes[-1]


def test_when_background_tests_cannot_run_they_run_on_install(tmp_path):
    p = Pending("a", "b", 1, ["requirements.txt"])
    sup, http, now, jobs = make_pretest_sup(tmp_path, p, result=(None, "keičiasi paketai"))
    now[0] = 40
    sup.tick()
    jobs[0]()
    now[0] = 60
    sup.tick()
    assert sup.updater.applied == [p] and not p.pretested


@needs_git
def test_pretest_checks_out_new_version_apart_from_running_jarvis(repos, tmp_path):
    _, dev, laptop = repos
    new = commit(dev, "app.py", "v2", "antras")
    sh(dev, "push", "-q", "origin", "main")
    u = make_updater(laptop, tmp_path)
    u.pretest_dir = tmp_path / "pretest"
    seen = []
    u.test_in = lambda path: (seen.append((path / "app.py").read_text(encoding="utf-8")) or (0, ""))
    assert u.pretest(new) == (True, "")
    assert seen == ["v2"] and (laptop / "app.py").read_text(encoding="utf-8") == "v1"
    # antrą kartą tas pats aplankas naudojamas iš naujo
    newer = commit(dev, "app.py", "v3", "trečias")
    sh(dev, "push", "-q", "origin", "main")
    u.test_in = lambda path: (seen.append((path / "app.py").read_text(encoding="utf-8")) or (1, "FAILED x"))
    ok, err = u.pretest(newer)
    assert ok is False and "FAILED" in err and seen[-1] == "v3"


@needs_git
def test_pretest_skipped_when_packages_change(repos, tmp_path):
    _, dev, laptop = repos
    new = commit(dev, "requirements.txt", "httpx\n", "paketai")
    sh(dev, "push", "-q", "origin", "main")
    u = make_updater(laptop, tmp_path)
    u.pretest_dir = tmp_path / "pretest"
    ok, why = u.pretest(new)
    assert ok is None and "paketai" in why


@needs_git
def test_apply_skips_tests_already_passed_in_background(repos, tmp_path):
    _, dev, laptop = repos
    commit(dev, "app.py", "v2", "antras")
    sh(dev, "push", "-q", "origin", "main")
    u = make_updater(laptop, tmp_path, tests=(1, "FAILED"))
    found = u.check()
    found.pretested = True
    assert u.apply(found).ok and (laptop / "app.py").read_text(encoding="utf-8") == "v2"
