from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from jarvis.brain_pro import ProBrain, ProBrainError
from jarvis.router import CommandRouter, normalize
from jarvis.server import create_app

from .test_jarvis import TOKEN, FakeClaude, Recorder, client, make_settings  # noqa: F401


# ---------- žinomos komandos be AI ----------

@pytest.mark.parametrize("text", [
    "paleisk Raid", "Paleisk Raidą", "Jarvis, paleisk raid!", "atidaryk Raid", "įjunk raidą, pone",
    "paleisk raid shadow legends", "Jarvis prašau paleisk Raid",
])
def test_router_matches_raid(apps, log, text):
    assert CommandRouter(Recorder().launcher(apps), log).match(text) == "raid"


@pytest.mark.parametrize("text", [
    "paleisk notepad", "paleisk Raid ir parašyk draugui", "kas yra Raid?", "raid", "paleisk", "",
])
def test_router_leaves_rest_to_claude(apps, log, text):
    assert CommandRouter(Recorder().launcher(apps), log).match(text) is None


def test_normalize_strips_lithuanian_letters():
    assert normalize("Įjunk RAIDĄ!") == "ijunk raida"


def test_server_runs_known_command_without_claude(tmp_path, apps, log):
    rec = Recorder()
    launcher = rec.launcher(apps)
    claude = FakeClaude([])  # bet koks kvietimas į Claude sukeltų klaidą
    from jarvis.brain import Brain

    c = TestClient(create_app(make_settings(tmp_path), brain=Brain(claude, "m", launcher, log), log=log, launcher=launcher))
    r = c.post("/command", json={"text": "Jarvis, paleisk Raid"}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert r.json() == {
        "reply": "Paleidžiu Raid: Shadow Legends.",
        "actions": [{"tool": "launch_app", "app_id": "raid", "ok": True, "via": "router"}],
        "duplicate": False,
    }
    assert len(rec.spawned) == 1 and claude.calls == []


# ---------- Claude per Pro planą (Agent SDK) ----------

@pytest.fixture
def fake_sdk(monkeypatch):
    """Pakeičia claude_agent_sdk.query: iškviečia launch_app įrankį ir grąžina rezultatą."""
    import claude_agent_sdk as sdk

    captured = {}
    real_server = sdk.create_sdk_mcp_server

    def capture_server(name, version="1.0.0", tools=None):
        captured["tools"] = {t.name: t for t in tools}
        return real_server(name, version, tools)

    def make_query(app_id, result="Paleidžiu Raid.", is_error=False):
        async def fake_query(prompt, options):
            captured["options"] = options
            async for _ in prompt:
                pass
            if app_id:
                captured["tool_result"] = await captured["tools"]["launch_app"].handler({"app_id": app_id})
            yield sdk.ResultMessage(
                subtype="success", duration_ms=1, duration_api_ms=1, is_error=is_error,
                num_turns=1, session_id="s", result=result,
            )
        monkeypatch.setattr(sdk, "query", fake_query)

    monkeypatch.setattr(sdk, "create_sdk_mcp_server", capture_server)
    captured["make_query"] = make_query
    return captured


def test_pro_brain_launches_via_tool(apps, log, fake_sdk):
    fake_sdk["make_query"]("raid")
    rec = Recorder()
    reply = ProBrain(rec.launcher(apps), log).handle("noriu pažaisti Raid")
    assert reply.text == "Paleidžiu Raid."
    assert reply.actions == [{"tool": "launch_app", "app_id": "raid", "ok": True, "via": "pro"}]
    assert len(rec.spawned) == 1


def test_pro_brain_refuses_unlisted_app(apps, log, fake_sdk):
    fake_sdk["make_query"]("cmd")
    rec = Recorder()
    reply = ProBrain(rec.launcher(apps), log).handle("paleisk cmd")
    assert rec.spawned == []
    assert fake_sdk["tool_result"]["is_error"] is True
    assert reply.actions[0]["ok"] is False


def test_pro_brain_is_locked_down(apps, log, fake_sdk):
    fake_sdk["make_query"](None, result="Laba diena.")
    ProBrain(Recorder().launcher(apps), log).handle("labas")
    o = fake_sdk["options"]
    assert o.tools == ["WebSearch"]  # tik paieška; jokių Bash/Read/Write
    assert o.allowed_tools == []  # kad kiekvienas kvietimas eitų per can_use_tool
    assert o.setting_sources == []
    assert o.strict_mcp_config is True
    assert o.env["ANTHROPIC_API_KEY"] == ""  # naudojamas planas, ne API kreditai
    for name in ("Bash", "Write", "WebFetch", "Read"):
        assert asyncio.run(o.can_use_tool(name, {}, None)).behavior == "deny"
    assert set(fake_sdk["tools"]) == {"launch_app", "close_app"}
    for name in ("mcp__jarvis__launch_app", "mcp__jarvis__close_app", "WebSearch"):
        assert asyncio.run(o.can_use_tool(name, {}, None)).behavior == "allow"
    assert "bet kokius klausimus" in o.system_prompt and "Dabar: " in o.system_prompt


def test_pro_brain_error_becomes_502(tmp_path, apps, log, fake_sdk):
    fake_sdk["make_query"](None, result="Not logged in · Please run /login", is_error=True)
    rec = Recorder()
    launcher = rec.launcher(apps)
    with pytest.raises(ProBrainError):
        ProBrain(launcher, log).handle("labas")
    c = TestClient(create_app(make_settings(tmp_path), brain=ProBrain(launcher, log), log=log, launcher=launcher))
    r = c.post("/command", json={"text": "labas"}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 502 and "/login" in r.json()["detail"]


def test_system_prompt_has_local_date_and_time():
    from datetime import datetime

    from jarvis.brain import system_prompt

    text = system_prompt(datetime(2026, 12, 13, 20, 30))
    assert "Dabar: 2026-12-13, sekmadienis, 20:30" in text
    assert "jokio Markdown" in text


def test_pro_brain_closes_via_tool(apps, log, fake_sdk):
    fake_sdk["make_query"](None, result="Uždariau.")
    rec = Recorder()
    ProBrain(rec.launcher(apps), log).handle("baik žaidimą")
    import asyncio as aio

    out = aio.run(fake_sdk["tools"]["close_app"].handler({"app_id": "raid"}))
    assert out["content"][0]["text"] == "Raid: Shadow Legends uždarytas."
    assert rec.closed == [["Raid.exe"]]


def test_no_pone_in_spoken_phrases():
    from pathlib import Path

    from jarvis.brain import SYSTEM_PROMPT
    from jarvis.voice.assistant import NOT_HEARD, STT_FAILED

    assert "pone" not in NOT_HEARD + STT_FAILED
    assert "Nesikreipk į vartotoją „pone“" in SYSTEM_PROMPT
    for f in ("router.py", "brain.py", "brain_pro.py"):
        code = (Path(__file__).resolve().parent.parent / "jarvis" / f).read_text(encoding="utf-8")
        assert ", pone" not in code


def test_hud_hides_reply_text_by_default(client):
    html = client.get("/hud").text
    assert "const SHOW_TEXT = /text/.test(location.hash);" in html
    assert "if (text && SHOW_TEXT)" in html


@pytest.mark.parametrize("text,expected", [
    ("Iščiung kreid.", ("close_app", "raid")),
    ("uždarik raidą", ("close_app", "raid")),
    ("paleis Raid", ("launch_app", "raid")),
    ("atidarik reidą", ("launch_app", "raid")),
])
def test_router_understands_slightly_misheard_commands(apps, log, text, expected):
    assert CommandRouter(Recorder().launcher(apps), log).match_action(text) == expected


@pytest.mark.parametrize("text", ["koks rytoj oras", "kas yra raid", "paleisk muziką", "labas raid"])
def test_router_fuzzy_does_not_overreach(apps, log, text):
    assert CommandRouter(Recorder().launcher(apps), log).match_action(text) is None


def test_pro_brain_uses_low_effort(apps, log, fake_sdk):
    fake_sdk["make_query"](None, result="Gerai.")
    ProBrain(Recorder().launcher(apps), log).handle("labas")
    assert fake_sdk["options"].effort == "low"


def test_pro_brain_reports_web_search_to_hud(apps, log, monkeypatch):
    import claude_agent_sdk as sdk

    async def fake_query(prompt, options):
        async for _ in prompt:
            pass
        yield sdk.AssistantMessage(content=[sdk.ToolUseBlock(id="t1", name="WebSearch", input={"query": "orai"})],
                                   model="m")
        yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                num_turns=1, session_id="s", result="Rytoj snigs.")

    monkeypatch.setattr(sdk, "query", fake_query)
    brain = ProBrain(Recorder().launcher(apps), log)
    seen = []
    brain.status = seen.append
    assert brain.handle("koks rytoj oras").text == "Rytoj snigs."
    assert seen == ["Ieškau internete…"]


def test_persistent_session_reuses_one_claude(apps, log, monkeypatch):
    """Claude Code paleidžiamas vieną kartą ir atsako komandą po komandos (be ~2,6 s paleidimo kaskart)."""
    import claude_agent_sdk as sdk

    from jarvis import brain_pro

    monkeypatch.setattr(brain_pro, "SESSION_MAX_TURNS", 2)
    made = []

    class FakeClient:
        def __init__(self, options):
            self.options = options
            self.prompts = []
            made.append(self)

        async def connect(self):
            pass

        async def query(self, prompt):
            self.prompts.append(prompt)

        async def receive_response(self):
            if "Raid" in self.prompts[-1]:
                server = self.options.mcp_servers["jarvis"]
                assert server["type"] == "sdk"
            yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                    num_turns=1, session_id="s", result=f"Atsakymas {len(self.prompts)}")

        async def disconnect(self):
            self.closed = True

    async def no_wait(_s):
        pass

    monkeypatch.setattr(sdk, "ClaudeSDKClient", FakeClient)
    monkeypatch.setattr(brain_pro.asyncio, "sleep", no_wait)
    brain = ProBrain(Recorder().launcher(apps), log, persistent=True)
    brain.context = lambda: "Atmintis: mėgsta Raid."
    try:
        assert brain.handle("labas").text == "Atsakymas 1"
        assert brain.handle("kaip sekasi").text == "Atsakymas 2"
        import time as _t
        for _ in range(100):
            if len(made) == 2:
                break
            _t.sleep(0.01)
        assert len(made) == 2  # po 2 komandų – naujas pokalbis fone
        first = made[0].prompts
        assert first[0].endswith("Vartotojas sako: labas") and "Atmintis: mėgsta Raid." in first[0]
        assert "[Dabar: " in first[1]
    finally:
        brain.close()


def test_persistent_session_failure_falls_back_to_one_shot(apps, log, fake_sdk, monkeypatch):
    import claude_agent_sdk as sdk

    from jarvis import brain_pro

    class BrokenClient:
        def __init__(self, options):
            pass

        async def connect(self):
            raise sdk.CLIConnectionError("nepasileido")

        async def disconnect(self):
            pass

    monkeypatch.setattr(sdk, "ClaudeSDKClient", BrokenClient)
    fake_sdk["make_query"]("raid")
    brain = ProBrain(Recorder().launcher(apps), log, persistent=True)
    try:
        assert brain.handle("noriu pažaisti Raid").text == "Paleidžiu Raid."  # atskiru paleidimu, kaip anksčiau
    finally:
        brain.close()
