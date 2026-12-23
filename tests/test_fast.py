"""Greitesni atsakymai: rezultatas sakomas iškart po veiksmo, o naujas Claude pokalbis ruošiamas nelaukiant."""

from __future__ import annotations

import asyncio
import time

import pytest

from jarvis import brain_pro
from jarvis.brain_pro import ProBrain
from jarvis.fast import is_simple, spoken_result
from jarvis.quick import QuickCommands
from jarvis.tools.base import Toolbox, ToolError, ToolText, tool

from .test_jarvis import Recorder


@pytest.mark.parametrize("text,simple", [
    ("pagalsim kompiuteriu iki penkiasdešimt", True),
    ("Žalgiris, pritildyk iki 50", True),
    ("kaliais kusirblį.", True),
    ("Paliais Kalidinėls Dainas per Televizorą", True),
    ("Padaryk 26 metų muzyką ir padaryk dar sa 30.", False),
    ("paleisk vėl muziką, paleisk robotas siurglį.", False),
    ("koks bus oros ritoj?", False),
    ("kaip manai vakar pasirodė vakar Žalgiris", False),
    ("Ne tas, naujausias yra prieš dvi dienas, o tu dabar paleidi prie septynes dienas iki altą video.", False),
    ("", False),
])
def test_is_simple(text, simple):
    assert is_simple(text) is simple


def test_spoken_result_only_for_finished_actions():
    assert spoken_result("media_control", {"action": "set_volume"}, "Garsas 60 procentų.") == "Garsas 60 procentų."
    assert spoken_result("lg_tv", {"action": "status"}, "Televizorius įjungtas.") is None  # dar tik žiūri
    assert spoken_result("weather", {}, "Rytoj 3 laipsniai.") is None
    assert spoken_result("media_control", {"action": "play"}, ToolText("Vaizdas", b"x")) is None


def wait_for(check, timeout=3.0):
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end, "nesulaukta"
        time.sleep(0.01)


class Claude:
    """Netikras Claude: pagal scenarijų kviečia įrankius, o galutinį sakinį pasako tik kai leidžiama (`gate`)."""

    made: list["Claude"] = []
    script: dict[str, list[tuple[str, dict]]] = {}
    ready = None  # threading.Event: kol nenustatytas, nauji pokalbiai „kraunasi“
    gate = None

    def __init__(self, options):
        self.options = options
        self.prompts: list[str] = []
        self.closed = False
        Claude.made.append(self)

    async def connect(self):
        while Claude.ready is not None and not Claude.ready.is_set():
            await REAL_SLEEP(0.005)

    async def query(self, prompt):
        self.prompts.append(prompt.rsplit("Vartotojas sako: ", 1)[1])

    async def receive_response(self):
        import claude_agent_sdk as sdk

        said = self.prompts[-1]
        tools = self.options.mcp_servers["jarvis"]
        for name, args in Claude.script.get(said, []):
            await tools[name](args)
        while Claude.gate is not None and not Claude.gate.is_set():
            await REAL_SLEEP(0.005)
        yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                                session_id="s", result=f"Claude: {said}")

    async def disconnect(self):
        self.closed = True


REAL_SLEEP = asyncio.sleep


@pytest.fixture
def claude(apps, log, monkeypatch):
    import threading

    import claude_agent_sdk as sdk

    async def no_wait(_s):
        await REAL_SLEEP(0)

    monkeypatch.setattr(sdk, "ClaudeSDKClient", Claude)
    monkeypatch.setattr(sdk, "create_sdk_mcp_server", lambda name, tools: {t.name: t.handler for t in tools})
    monkeypatch.setattr(brain_pro.asyncio, "sleep", no_wait)
    Claude.made, Claude.script, Claude.ready, Claude.gate = [], {}, None, None

    def media(args):
        if args["action"] == "play":
            raise ToolError("Nėra ką tęsti.")
        return f"Garsas {args['amount']} procentų."

    launcher = Recorder().launcher(apps)
    box = Toolbox(launcher, [
        tool("media_control", "garsas", {"action": {"type": "string"}, "amount": {"type": "integer"}}, media),
        tool("weather", "orai", {}, lambda a: "Rytoj 3 laipsniai."),
    ])
    brain = ProBrain(launcher, log, toolbox=box, persistent=True)
    brain.gate = threading.Event()
    Claude.gate = brain.gate
    yield brain
    brain.gate.set()
    if Claude.ready is not None:
        Claude.ready.set()
    brain.close()


VOLUME = ("media_control", {"action": "set_volume", "amount": 60})


def test_result_is_spoken_before_claude_finishes(claude):
    Claude.script = {"garsą šešiasdešimt": [VOLUME]}
    late = []
    claude.late = late.append
    reply = claude.handle("garsą šešiasdešimt")  # gate uždarytas: Claude dar nebaigė
    assert reply.text == "Garsas 60 procentų."
    assert [a["tool"] for a in reply.actions] == ["media_control"]
    claude.gate.set()
    assert claude.handle("labas").text == "Claude: labas"  # kita komanda palaukia, kol ankstesnis ėjimas baigsis
    assert late == []  # daugiau nieko nedaryta – kartoti nereikia
    assert len(Claude.made) == 1


def test_later_actions_are_reported(claude):
    Claude.script = {"garsą šešiasdešimt": [VOLUME, ("media_control", {"action": "play", "amount": 0})]}
    late = []
    claude.late = late.append
    assert claude.handle("garsą šešiasdešimt").text == "Garsas 60 procentų."
    claude.gate.set()
    wait_for(lambda: late)
    assert late == ["Claude: garsą šešiasdešimt"]


@pytest.mark.parametrize("text,calls", [
    ("padaryk garsą ir paleisk", [VOLUME]),  # kelios dalys
    ("paleisk toliau", [("media_control", {"action": "play", "amount": 0})]),  # įrankio klaida: paaiškina Claude
    ("rytojaus orai", [("weather", {})]),  # rezultatas dar ne atsakymas
])
def test_claude_answers_itself_when_needed(claude, text, calls):
    Claude.script = {text: calls}
    claude.gate.set()
    assert claude.handle(text).text == f"Claude: {text}"


def test_worn_session_keeps_answering_until_new_one_is_ready(claude, monkeypatch):
    """Po ilgos pertraukos komanda nelaukia, kol Claude pasileis iš naujo."""
    import threading

    claude.gate.set()
    assert claude.handle("labas").text == "Claude: labas"
    Claude.ready = threading.Event()  # nauji pokalbiai nuo šiol kraunasi
    claude._session.last_used -= brain_pro.SESSION_IDLE_S + 1
    assert claude.handle("kaip sekasi").text == "Claude: kaip sekasi"
    wait_for(lambda: len(Claude.made) == 2)
    assert Claude.made[0].prompts == ["labas", "kaip sekasi"] and not Claude.made[0].closed

    claude._session.turns = brain_pro.SESSION_MAX_TURNS
    Claude.ready.set()
    wait_for(lambda: claude._spare is not None and claude._spare.ready.is_set())
    assert claude.handle("ačiū").text == "Claude: ačiū"
    assert Claude.made[1].prompts == ["ačiū"]
    wait_for(lambda: Claude.made[0].closed)


def test_idle_session_is_replaced_without_a_command(apps, log, claude, monkeypatch):
    claude.gate.set()
    claude.handle("labas")
    claude._session.last_used -= brain_pro.SESSION_IDLE_S + 1
    claude._refresh_session()  # taip daro prižiūrėtojas kas SESSION_CHECK_S
    wait_for(lambda: claude._spare.ready.is_set())
    claude._refresh_session()
    assert claude._spare is None and claude._session.turns == 0
    claude._refresh_session()
    assert len(Claude.made) == 2  # nenaudotas pokalbis nekeičiamas kas kartą


@pytest.mark.parametrize("text,level", [
    ("pritildyk iki 50", 50),
    ("pagarsink kompiuterį iki penkiasdešimt", 50),
    ("padaryk garsą dvidešimt penkis procentus", 25),
    ("Garsas trisdešimt.", 30),
    ("pritildyk penkiais", None),  # kiek sumažinti, o ne iki kiek
    ("padaryk garsą šešis dešimt", None),
    ("pritildyk iki 50 ir paleisk muziką", None),
    ("priminti iki 50", None),
    ("garsas 160", None),
])
def test_volume_level_without_claude(text, level):
    found = QuickCommands().match(text)
    wanted = ("media_control", {"action": "set_volume", "amount": level})
    assert (found == wanted) if level is not None else (found is None or found[1].get("action") != "set_volume")


def test_volume_without_place_goes_to_claude_while_tv_is_used(apps, log):
    from jarvis.clarify import Clarifier
    from jarvis.router import CommandRouter

    launcher = Recorder().launcher(apps)
    done = []
    box = Toolbox(launcher, [tool("media_control", "garsas", {}, lambda a: done.append(a) or "Garsas nustatytas.")])
    router = CommandRouter(launcher, log, box, QuickCommands())
    router.clarifier = Clarifier(is_on=lambda: True)
    assert router.handle("garsas 30").text == "Garsas nustatytas."
    router.clarifier.used("tv")
    assert router.handle("garsas 30") is None
    assert router.handle("pritildyk kompiuterį iki 30").text == "Garsas nustatytas."
    assert [a["amount"] for a in done] == [30, 30]


def test_default_model_depends_on_mode(monkeypatch, tmp_path):
    from jarvis.config import load_settings

    monkeypatch.setenv("JARVIS_TOKEN", "x" * 32)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("JARVIS_MODEL", "")
    for brain, model in (("pro", "claude-opus-5-6"), ("api", "claude-opus-5-5")):
        monkeypatch.setenv("JARVIS_BRAIN", brain)
        assert load_settings(tmp_path / "nera.env").model == model
