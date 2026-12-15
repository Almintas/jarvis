from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from jarvis.action_log import ActionLog
from jarvis.brain import MAX_TOOL_ROUNDS, Brain
from jarvis.config import ConfigError, Settings, load_settings
from jarvis.server import create_app
from jarvis.tools.launch_app import AppLauncher, AppNotAllowed, load_allowlist

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "t" * 32


# ---------- pagalbinės klasės ----------

class Recorder:
    def __init__(self):
        self.spawned: list[list[str]] = []
        self.opened: list[str] = []
        self.closed: list[list[str]] = []
        self.running = True  # ar uždaroma programa „veikia“

    def _close(self, names: list[str], force: bool = False) -> bool:
        self.closed.append(names)
        self.forced = force
        return self.running

    def launcher(self, apps) -> AppLauncher:
        return AppLauncher(apps, spawn=self.spawned.append, open_uri=self.opened.append, close=self._close)


def tool_use(app_id: str, id_: str = "tu_1"):
    return SimpleNamespace(type="tool_use", id=id_, name="launch_app", input={"app_id": app_id})


def text(t: str):
    return SimpleNamespace(type="text", text=t)


class FakeClaude:
    """Imituoja client.beta.messages.create ir grąžina iš anksto nurodytus atsakymus."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def resp(stop_reason, *content):
    return SimpleNamespace(stop_reason=stop_reason, content=list(content))


@pytest.fixture
def apps():
    return load_allowlist(ROOT / "config" / "apps.json")


@pytest.fixture
def log(tmp_path):
    return ActionLog(tmp_path / "actions.jsonl")


def make_settings(tmp_path) -> Settings:
    # humor=0: greitų komandų atsakymai be atsitiktinių juokelių, kad testai būtų pastovūs
    return Settings(TOKEN, "api", "claude-opus-5-5", "127.0.0.1", 8765, ROOT / "config" / "apps.json", tmp_path / "a.jsonl",
                    humor=0)


# ---------- leidžiamų programų sąrašas ----------

def test_allowlist_has_raid(apps):
    assert "raid" in apps
    assert apps["raid"].command or apps["raid"].uri


def test_allowlist_rejects_entry_with_both(tmp_path):
    p = tmp_path / "apps.json"
    p.write_text(json.dumps({"apps": {"x": {"command": ["a.exe"], "uri": "steam://x"}}}))
    with pytest.raises(ValueError):
        load_allowlist(p)


def test_launch_unknown_app_refused(apps):
    rec = Recorder()
    with pytest.raises(AppNotAllowed):
        rec.launcher(apps).launch("C:\\Windows\\System32\\cmd.exe")
    assert rec.spawned == [] and rec.opened == []


def test_launch_raid_expands_env(apps, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", "C:\\Users\\A\\AppData\\Local")
    rec = Recorder()
    rec.launcher(apps).launch("raid")
    assert rec.spawned[0][0] == "C:\\Users\\A\\AppData\\Local\\PlariumPlay\\PlariumPlay.exe"
    assert "-gameid=101" in rec.spawned[0]


def test_launch_steam_uri(tmp_path):
    p = tmp_path / "apps.json"
    p.write_text(json.dumps({"apps": {"raid": {"name": "Raid", "uri": "steam://rungameid/2333480"}}}))
    rec = Recorder()
    rec.launcher(load_allowlist(p)).launch("raid")
    assert rec.opened == ["steam://rungameid/2333480"]


def test_tool_definition_is_strict_enum(apps):
    d = Recorder().launcher(apps).tool_definition()
    assert d["strict"] is True
    assert d["input_schema"]["properties"]["app_id"]["enum"] == ["chrome", "discord", "raid", "spotify"]
    assert d["input_schema"]["additionalProperties"] is False


# ---------- smegenys (Claude tool use) ----------

def test_paleisk_raid_launches_game(apps, log):
    rec = Recorder()
    claude = FakeClaude([
        resp("tool_use", tool_use("raid")),
        resp("end_turn", text("Paleidžiu Raid.")),
    ])
    reply = Brain(claude, "claude-opus-5-5", rec.launcher(apps), log).handle("paleisk Raid")

    assert reply.text == "Paleidžiu Raid."
    assert reply.actions == [{"tool": "launch_app", "app_id": "raid", "ok": True}]
    assert len(rec.spawned) == 1
    # tikras tool use: įrankis perduotas API, rezultatas grąžintas kaip tool_result
    assert claude.calls[0]["tools"][0]["name"] == "launch_app"
    assert claude.calls[0]["model"] == "claude-opus-5-5"
    tool_result = claude.calls[1]["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["is_error"] is False
    # veiksmas užrašytas žurnale
    assert any(e["event"] == "tool_call" and e["ok"] for e in log.tail())


def test_model_cannot_launch_unlisted_app(apps, log):
    rec = Recorder()
    claude = FakeClaude([
        resp("tool_use", tool_use("notepad")),
        resp("end_turn", text("Atsiprašau, pone, to paleisti negaliu.")),
    ])
    reply = Brain(claude, "m", rec.launcher(apps), log).handle("paleisk notepad")
    assert rec.spawned == []
    assert reply.actions[0]["ok"] is False
    assert claude.calls[1]["messages"][-1]["content"][0]["is_error"] is True


def test_plain_answer_without_tools(apps, log):
    rec = Recorder()
    claude = FakeClaude([resp("end_turn", text("Laba diena."))])
    reply = Brain(claude, "m", rec.launcher(apps), log).handle("labas")
    assert reply.text == "Laba diena." and reply.actions == []


def test_tool_loop_is_capped(apps, log):
    rec = Recorder()
    claude = FakeClaude([resp("tool_use", tool_use("raid", f"tu_{i}")) for i in range(MAX_TOOL_ROUNDS + 5)])
    reply = Brain(claude, "m", rec.launcher(apps), log).handle("paleisk Raid daug kartų")
    assert len(claude.calls) == MAX_TOOL_ROUNDS
    assert "nutraukiau" in reply.text


# ---------- serveris ir slaptažodis ----------

@pytest.fixture
def client(tmp_path, apps, log):
    rec = Recorder()
    claude = FakeClaude([resp("tool_use", tool_use("raid")), resp("end_turn", text("Paleista."))])
    launcher = rec.launcher(apps)
    brain = Brain(claude, "m", launcher, log)
    c = TestClient(create_app(make_settings(tmp_path), brain=brain, log=log, launcher=launcher))
    c.rec = rec
    return c


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}])
@pytest.mark.parametrize("method,path", [("post", "/command"), ("get", "/log"), ("get", "/docs")])
def test_every_request_needs_token(client, headers, method, path):
    r = getattr(client, method)(path, headers=headers, **({"json": {"text": "paleisk Raid"}} if method == "post" else {}))
    assert r.status_code == 401
    assert client.rec.spawned == []


def test_command_with_token_goes_to_claude(client, log):
    r = client.post("/command", json={"text": "noriu pažaisti savo žaidimą"}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert r.json()["actions"][0]["app_id"] == "raid"
    assert len(client.rec.spawned) == 1
    events = [e["event"] for e in log.tail()]
    assert events == ["command", "tool_call", "reply"]


def test_failed_auth_is_logged(client, log):
    client.get("/health", headers={"Authorization": "Bearer neteisingas"})
    assert log.tail()[-1]["event"] == "auth_failed"


def test_health_opens_in_browser_but_checks_wrong_token(client):
    assert client.get("/health").json() == {"status": "ok"}  # naršyklė, be slaptažodžio
    assert client.get("/health", headers={"Authorization": "Bearer neteisingas"}).status_code == 401


# ---------- nustatymai ----------

def test_short_token_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_TOKEN", "short")
    with pytest.raises(ConfigError):
        load_settings(tmp_path / "nera.env")


def test_claude_error_is_explained_and_logged(tmp_path, apps, log):
    import anthropic
    import httpx

    class Broken:
        def handle(self, text):
            req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
            raise anthropic.BadRequestError(
                "Your credit balance is too low to access the Anthropic API.",
                response=httpx.Response(400, request=req),
                body=None,
            )

    c = TestClient(create_app(make_settings(tmp_path), brain=Broken(), log=log))
    r = c.post("/command", json={"text": "kaip sekasi?"}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 502
    assert "kreditų" in r.json()["detail"]
    entry = log.tail()[-1]
    assert entry["event"] == "claude_error" and "credit balance" in entry["message"]


def test_favicon_is_public_and_not_logged(client, log):
    r = client.get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert not [e for e in log.tail() if e["event"] == "auth_failed"]


def test_misheard_command_is_learned_after_two_claude_answers(tmp_path, apps, log):
    """„Pagliauas ka Raid“ du kartus Claude suprato kaip launch_app raid – trečią kartą vykdoma be Claude."""
    rec = Recorder()
    claude = FakeClaude([
        resp("tool_use", tool_use("raid", "tu_1")), resp("end_turn", text("Paleidau.")),
        resp("tool_use", tool_use("raid", "tu_2")), resp("end_turn", text("Paleidau.")),
    ])
    launcher = rec.launcher(apps)
    c = TestClient(create_app(make_settings(tmp_path), brain=Brain(claude, "m", launcher, log), log=log,
                              launcher=launcher))
    for _ in range(3):
        assert c.post("/command", json={"text": "Pagliauas ka Raid."},
                      headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200
    assert len(claude.calls) == 4  # trečias kartas – be Claude
    assert len(rec.spawned) + len(rec.opened) == 3
    replies = [e for e in log.tail() if e["event"] == "reply"]
    assert replies[-1]["via"] == "router" and "ms" in replies[-1]
    assert any(e["event"] == "learned" for e in log.tail())
