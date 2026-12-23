"""Nustatymų vedlys (jarvis.setup_wizard) ir perkrovimas su naujais nustatymais (jarvis.run)."""

from __future__ import annotations

import re
import subprocess

import pytest
from dotenv import dotenv_values

from jarvis import setup_wizard as sw
from jarvis.backup import FILE_NAME, collect, decrypt
from jarvis.backup import git as real_git
from jarvis.run import RESTART_FILE
from jarvis.tools.base import ToolError

from .test_update_backup import make_sup, needs_git

REPO = "https://github.com/jonas/jarvis-backup"
APP_PASSWORD = "abcd efgh ijkl mnop"


class FakeGmail:
    def __init__(self, address, password):
        self.password = password

    def unread(self, limit):
        if self.password != "abcdefghijklmnop":
            raise ToolError("Gmail neprisijungė")
        return 3, []


@pytest.fixture
def make(tmp_path):
    """Vedlys su tikru git, kurio „GitHub“ – vietinė saugykla. answers: klausimo dalis -> atsakymai iš eilės."""
    root = tmp_path / "jarvis"
    (root / "data").mkdir(parents=True)
    (root / "data" / "notes.json").write_text('{"a": 1}', encoding="utf-8")
    (root / ".env").write_text("# komentaras ąčę\nJARVIS_TOKEN=x\nJARVIS_CALENDAR_ICS=https://calendar.google.com/"
                               "calendar/ical/jonas%40gmail.com/private-1/basic.ics", encoding="utf-8")
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)

    def build(answers, need_token=False, public=False, running=True):
        said, opened = [], []

        def git(args, cwd, token="", timeout=120):
            if args[:2] == ["remote", "get-url"]:
                return 0, b"https://github.com/jonas/jarvis.git\n"
            if args[0] in ("ls-remote", "fetch", "push") and need_token and token != "raktas":
                return 128, b"Repository not found"
            return real_git([str(remote) if a == REPO else a for a in args], cwd, "", timeout)

        def ask(prompt):
            if "paskutinius 4" in prompt:
                return re.search(r"    (\S+)\n", "\n".join(said))[1][-4:]
            key = next(k for k in answers if k in prompt)
            return answers[key].pop(0)

        w = sw.Wizard(root, ask, said.append, opened.append, git, lambda url: public, FakeGmail, lambda h, p: running)
        w.said, w.opened, w.remote = said, opened, remote
        return w

    return build


@needs_git
def test_wizard_sets_up_everything(make):
    w = make({"saugyklos adresą": [""], "Gmail adresas": [""], "16 raidžių": ["manoslaptas1", "x" * 16, APP_PASSWORD]})
    assert w.run() == 0
    env = dotenv_values(w.env_path, encoding="utf-8")
    assert env["JARVIS_BACKUP_REPO"] == REPO and "JARVIS_BACKUP_TOKEN" not in env
    assert env["JARVIS_GMAIL_ADDRESS"] == "jonas@gmail.com"
    assert env["JARVIS_GMAIL_APP_PASSWORD"] == "abcdefghijklmnop"
    assert env["JARVIS_TOKEN"] == "x" and "komentaras ąčę" in w.env_path.read_text(encoding="utf-8")
    assert w.opened == [sw.NEW_REPO_URL, sw.APP_PASSWORDS_URL]
    # Paskutinėje kopijoje jau yra ir Gmail nustatymai
    blob = subprocess.run(["git", "show", f"main:{FILE_NAME}"], cwd=w.remote, check=True, capture_output=True).stdout
    assert b"notes.json" in decrypt(blob, env["JARVIS_BACKUP_PASSWORD"])
    log = subprocess.run(["git", "log", "--oneline", "main"], cwd=w.remote, capture_output=True, text=True).stdout
    assert len(log.splitlines()) == 2
    assert (w.data_dir / RESTART_FILE).exists()
    assert not any(name.endswith(RESTART_FILE) for name, _ in collect(w.root, w.data_dir))

    (w.data_dir / RESTART_FILE).unlink()
    again = make({})
    assert again.run() == 0 and again.opened == []
    assert not (w.data_dir / RESTART_FILE).exists()


@needs_git
def test_wizard_asks_for_token_only_when_needed(make):
    w = make({"saugyklos adresą": [REPO], "bandyti dar kartą": ["r"], "Įklijuokite raktą": ["raktas"]}, need_token=True)
    assert w.setup_backup()
    assert w.env("JARVIS_BACKUP_TOKEN") == "raktas"
    assert w.opened == [sw.NEW_REPO_URL, sw.NEW_TOKEN_URL]


@needs_git
def test_wizard_refuses_public_repo_and_saves_nothing(make):
    w = make({"saugyklos adresą": [REPO], "bandyti dar kartą": ["p"], "Gmail adresas": [""], "16 raidžių": ["p"]},
             public=True)
    before = w.env_path.read_bytes()
    assert w.run() == 0
    assert "vieša" in "\n".join(w.said)
    assert w.env_path.read_bytes() == before
    assert not subprocess.run(["git", "branch"], cwd=w.remote, capture_output=True).stdout


def test_supervisor_reloads_settings_when_quiet(tmp_path, monkeypatch):
    monkeypatch.setattr("jarvis.run.load_dotenv", lambda *a, **k: None)
    sup, http, _ = make_sup(tmp_path, "naujausia")
    restarts = []
    monkeypatch.setattr(sup, "restart_all", lambda: restarts.append(1) or True)
    flag = tmp_path / RESTART_FILE
    flag.write_text("")
    http.activity = {"busy": True, "idle_s": 0}
    sup.tick()
    assert not restarts and flag.exists()
    http.activity = {"busy": False, "idle_s": 30}
    sup.tick()
    sup.tick()
    assert restarts == [1] and not flag.exists()
