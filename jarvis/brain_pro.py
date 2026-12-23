"""Claude per jūsų Claude Pro/Max planą (Claude Agent SDK), be API kreditų.

Agent SDK paleidžia Claude Code laptope ir naudoja jo prisijungimą (`claude` → /login),
todėl sąnaudos skaičiuojamos iš plano limitų.

Saugumas: Claude Code įprasti įrankiai (Bash, failų rašymas ir t. t.) IŠJUNGTI.
Claude mato tik paiešką internete (WebSearch, tik skaito) ir Jarvio įrankius (programos iš leidžiamų sąrašo,
Chrome, garsas, langai, terminalai) su tomis pačiomis schemomis ir saugikliais kaip API režime.
"""

from __future__ import annotations

import asyncio
import atexit
import base64
import logging
import tempfile
import threading
import time
from datetime import datetime
from typing import Any, Callable

from .action_log import ActionLog
from .activity import phrase_for
from .brain import MAX_TOOL_ROUNDS, Reply, WEEKDAYS, run_tool, system_prompt
from .fast import is_simple, spoken_result
from .tools.base import Toolbox
from .tools.launch_app import AppLauncher

MCP_PREFIX = "mcp__jarvis__"
TOOL_NAME = MCP_PREFIX + "launch_app"
CLOSE_TOOL_NAME = MCP_PREFIX + "close_app"
# Iš Claude Code įrankių leidžiama tik paieška internete (orai, naujienos): ji nieko nekeičia kompiuteryje
BUILTIN_TOOLS = ["WebSearch"]
MAX_BUFFER_BYTES = 16 * 1024 * 1024

log = logging.getLogger("jarvis.brain")

# Nuolatinis Claude: paleisti Claude Code užtrunka ~2,6 s, o jau veikiančiam atsakyti – ~0,7 s.
# Todėl laikome vieną paruoštą pokalbį ir naudojame jį komandai po komandos.
SESSION_MAX_TURNS = 12      # po tiek komandų pokalbis pradedamas iš naujo (kad neaugtų istorija)
SESSION_IDLE_S = 20 * 60    # po tiek laiko be komandų – naujas pokalbis (fone, žmogui nelaukiant)
SESSION_MAX_AGE_S = 6 * 3600  # nenaudotas pokalbis irgi kartais atnaujinamas
SESSION_CHECK_S = 30        # kas tiek tikrinama, ar pokalbį laikas pakeisti
SESSION_TIMEOUT_S = 180


class ProBrain:
    def __init__(
        self, launcher: AppLauncher, log: ActionLog, model: str | None = None, toolbox: Toolbox | None = None,
        persistent: bool = False,
    ):
        self.launcher = launcher
        self.log = log
        self.model = model or None
        self.toolbox = toolbox or Toolbox(launcher)
        # Tuščias darbo aplankas: Claude Code neįkelia jokių projekto failų ar nustatymų
        self._cwd = tempfile.mkdtemp(prefix="jarvis-")
        # Papildomas kontekstas sistemos nurodymams (atmintis, paskutinis pokalbis); nustato serveris
        self.context: Callable[[], str] | None = None
        # Ką Jarvis daro dabar („Ieškau internete…“) – serveris rodo HUD ekrane
        self.status: Callable[[str], None] | None = None
        # Ką Jarvis daro dabar (balso klientas tai pasako, kol laukia atsakymo); nustato serveris
        self.activity: Callable[[str], None] | None = None
        self.answered_by = ""  # kuris modelis iš tikrųjų atsakė (žurnalui)
        self.persistent = persistent
        # Vėliau paaiškėjęs atsakymas (po iškart pasakyto rezultato Claude atliko dar ką nors); nustato serveris
        self.late: Callable[[str], None] | None = None
        self._session: _Session | None = None
        self._spare: _Session | None = None  # naujas pokalbis, kuris ruošiasi pakeisti dabartinį
        self._session_lock = threading.Lock()
        self._closed = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        if persistent:
            self._start_loop()
            self._session = self._new_session()
            threading.Thread(target=self._keep_fresh, name="jarvis-claude-fresh", daemon=True).start()

    def handle(self, text: str) -> Reply:
        if self.persistent and self._session_lock.acquire(blocking=False):
            try:
                return self._handle_in_session(text)
            except ProBrainError:
                raise
            except _NotReady:
                pass  # paruoštas Claude dar kraunasi – šįkart atskiras paleidimas
            except Exception as exc:  # paruoštas Claude sutriko – šįkart paleidžiame atskirą, kaip anksčiau
                log.warning("Nuolatinis Claude sutriko (%s) – naudoju atskirą paleidimą", exc)
                self._replace_session()
            finally:
                self._session_lock.release()
        return asyncio.run(self._handle(text))

    # ---- nuolatinis Claude ----
    def _start_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, name="jarvis-claude", daemon=True).start()
        atexit.register(self.close)

    def _run(self, coro, timeout: float | None = None):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def _new_session(self) -> _Session:
        """Paleidžia naują pokalbį fone."""
        session = _Session(self)
        asyncio.run_coroutine_threadsafe(session.start(), self._loop)
        return session

    def _replace_session(self) -> None:
        """Sutrikęs pokalbis pakeičiamas iškart: paruoštu atsarginiu arba dar tik besiruošiančiu."""
        old, self._session = self._session, self._spare or self._new_session()
        self._spare = None
        if old is not None:
            asyncio.run_coroutine_threadsafe(old.close(), self._loop)

    def _refresh_session(self) -> None:
        """Susidėvėjęs pokalbis (ilgas ar senas) keičiamas tik tada, kai naujas jau visai paruoštas. Anksčiau
        pirma komanda po pertraukos laukdavo, kol Claude pasileis iš naujo (~8 s vietoj ~4 s)."""
        spare = self._spare
        if spare is not None and spare.failed:
            self._spare = None  # nepavyko – kitą kartą bandysime vėl, o dabartinis dar veikia
            return
        if self._session is None or not self._session.worn():
            return
        if spare is None:
            self._spare = self._new_session()
        elif spare.ready.is_set():
            self._replace_session()

    def _keep_fresh(self) -> None:
        while not self._closed.wait(SESSION_CHECK_S):
            if self._session_lock.acquire(blocking=False):
                try:
                    self._refresh_session()
                except Exception as exc:  # priežiūra neturi sustoti dėl vienos klaidos
                    log.warning("Nepavyko atnaujinti Claude pokalbio: %s", exc)
                finally:
                    self._session_lock.release()

    def _handle_in_session(self, text: str) -> Reply:
        self._refresh_session()
        session = self._session
        if session is None or session.failed:
            self._replace_session()
            raise _NotReady()
        if not session.ready.wait(timeout=8) or session.failed:  # dar kraunasi (pvz. ką tik paleistas Jarvis)
            raise _NotReady()
        reply = self._run(session.ask(text), timeout=SESSION_TIMEOUT_S * 2 + 5)
        self._refresh_session()  # jei pokalbis ilgas – naujas ruošiasi fone, kol žmogus klausosi atsakymo
        return reply

    def close(self) -> None:
        self._closed.set()
        sessions, self._session, self._spare = (self._session, self._spare), None, None
        for session in sessions:
            if session is not None and self._loop is not None and self._loop.is_running():
                try:
                    self._run(session.close(patience=0.5), timeout=3)
                except Exception:
                    pass

    def _turn_prompt(self, text: str) -> str:
        """Kintantis kontekstas (laikas, atmintis) siunčiamas su kiekviena komanda, nes nuolatinio
        pokalbio sistemos nurodymai nustatomi tik vieną kartą."""
        now = datetime.now().astimezone()
        ctx = self.context() if self.context else ""
        head = f"[Dabar: {now:%Y-%m-%d}, {WEEKDAYS[now.weekday()]}, {now:%H:%M} (vietos laikas).]"
        if ctx:
            head += f"\n[Kontekstas – ne vartotojo žodžiai:\n{ctx}]"
        return f"{head}\n\nVartotojas sako: {text}"

    def _tools_and_guard(self, turn: dict):
        """Jarvio įrankiai Claude'ui ir leidimų patikra. `turn` – dabartinės komandos būsena."""
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny, create_sdk_mcp_server, tool

        def make_tool(definition: dict):
            name = definition["name"]

            @tool(name, definition["description"], definition["input_schema"])
            async def run(args: dict[str, Any]) -> dict[str, Any]:
                if self.activity:
                    self.activity(phrase_for(name))  # balsu: „Žiūriu į ekraną.“ ir pan.
                result, is_error, entry = await asyncio.to_thread(run_tool, self.toolbox, name, dict(args))
                entry["via"] = "pro"
                self.log.write("tool_call", request=turn.get("text", ""), **entry)
                turn.setdefault("actions", []).append(entry)
                if "done" in turn:
                    turn["done"](name, args, result, is_error)
                out: dict[str, Any] = {"content": [{"type": "text", "text": str(result)}]}
                image = getattr(result, "image", None)
                if image:
                    out["content"].append({"type": "image", "data": base64.b64encode(image).decode("ascii"),
                                           "mimeType": result.media_type})
                if is_error:
                    out["is_error"] = True
                return out

            return run

        definitions = self.toolbox.definitions()
        allowed = {MCP_PREFIX + d["name"] for d in definitions} | set(BUILTIN_TOOLS)

        async def only_jarvis_tools(name: str, _input: dict, _ctx: Any):
            if name in allowed:
                return PermissionResultAllow()
            return PermissionResultDeny(message="Šis įrankis Jarviui neleidžiamas.")

        server = create_sdk_mcp_server("jarvis", tools=[make_tool(d) for d in definitions])
        return server, only_jarvis_tools

    def _options(self, system: str, server, guard):
        from claude_agent_sdk import ClaudeAgentOptions

        return ClaudeAgentOptions(
            system_prompt=system,
            model=self.model,
            tools=BUILTIN_TOOLS,
            mcp_servers={"jarvis": server},
            strict_mcp_config=True,
            can_use_tool=guard,
            setting_sources=[],
            max_turns=MAX_TOOL_ROUNDS,
            effort="low",
            cwd=self._cwd,
            env={"ANTHROPIC_API_KEY": ""},
            # Ekrano nuotrauka (look_at_screen) grįžta kaip vienas JSON pranešimas; numatytas 1 MB riba
            # per maža (žemėlapis per tris ekranus) – tada Claude sutrikdavo su „Failed to decode JSON“.
            max_buffer_size=MAX_BUFFER_BYTES,
        )

    async def _handle(self, text: str) -> Reply:
        from claude_agent_sdk import (
            AssistantMessage,
            ClaudeAgentOptions,
            ClaudeSDKError,
            PermissionResultAllow,
            PermissionResultDeny,
            ResultMessage,
            TextBlock,
            ToolUseBlock,
            create_sdk_mcp_server,
            query,
            tool,
        )

        actions: list[dict[str, Any]] = []
        def make_tool(definition: dict):
            name = definition["name"]

            @tool(name, definition["description"], definition["input_schema"])
            async def run(args: dict[str, Any]) -> dict[str, Any]:
                # Įrankiai spaudžia klavišus ir laukia: vykdome atskiroje gijoje, kad neužstrigtų SDK ryšys
                result, is_error, entry = await asyncio.to_thread(run_tool, self.toolbox, name, dict(args))
                entry["via"] = "pro"
                self.log.write("tool_call", request=text, **entry)
                actions.append(entry)
                out: dict[str, Any] = {"content": [{"type": "text", "text": str(result)}]}
                image = getattr(result, "image", None)
                if image:  # ekrano vaizdas: Claude jį pamato kaip paveikslėlį
                    out["content"].append({"type": "image", "data": base64.b64encode(image).decode("ascii"),
                                           "mimeType": result.media_type})
                if is_error:
                    out["is_error"] = True
                return out

            return run

        definitions = self.toolbox.definitions()
        jarvis_tools = [make_tool(d) for d in definitions]
        allowed = {MCP_PREFIX + d["name"] for d in definitions} | set(BUILTIN_TOOLS)

        async def only_jarvis_tools(name: str, _input: dict, _ctx: Any):
            # Antras saugiklis: kiekvienas įrankio kvietimas tikrinamas čia (allowed_tools
            # sąmoningai nenaudojamas, kad šis patikrinimas nebūtų praleistas)
            if name in allowed:
                return PermissionResultAllow()
            return PermissionResultDeny(message="Šis įrankis Jarviui neleidžiamas.")

        async def prompt():
            yield {"type": "user", "message": {"role": "user", "content": text}}

        options = self.options = ClaudeAgentOptions(
            system_prompt=system_prompt(context=self.context() if self.context else ""),
            model=self.model,
            tools=BUILTIN_TOOLS,  # tik WebSearch; jokių Bash, Read, Write, WebFetch ...
            mcp_servers={"jarvis": create_sdk_mcp_server("jarvis", tools=jarvis_tools)},
            strict_mcp_config=True,
            can_use_tool=only_jarvis_tools,
            setting_sources=[],  # neįkeliami vartotojo/projekto nustatymai ar CLAUDE.md
            max_turns=MAX_TOOL_ROUNDS,
            effort="low",  # balsu reikia greito atsakymo, ne ilgo mąstymo
            cwd=self._cwd,
            # Tuščias API raktas: priverčia naudoti plano prisijungimą, o ne API kreditus
            env={"ANTHROPIC_API_KEY": ""},
            # Ekrano nuotrauka (look_at_screen) grįžta kaip vienas JSON pranešimas; numatytas 1 MB riba
            # per maža (žemėlapis per tris ekranus) – tada Claude sutrikdavo su „Failed to decode JSON“.
            max_buffer_size=MAX_BUFFER_BYTES,
        )

        texts: list[str] = []
        final: str | None = None
        try:
            async for message in query(prompt=prompt(), options=options):
                if isinstance(message, AssistantMessage):
                    texts.extend(b.text for b in message.content if isinstance(b, TextBlock))
                    if any(isinstance(b, ToolUseBlock) and b.name == "WebSearch" for b in message.content):
                        if self.status:
                            self.status("Ieškau internete…")
                        if self.activity:
                            self.activity(phrase_for("WebSearch"))
                elif isinstance(message, ResultMessage):
                    if message.is_error:
                        raise ProBrainError(message.result or message.subtype)
                    final = message.result
        except ClaudeSDKError as exc:
            raise ProBrainError(
                f"{exc}. Ar įdiegtas Claude Code ir ar prisijungta (komanda `claude`, tada /login)?"
            ) from exc

        reply = (final or " ".join(texts)).strip()
        return Reply(reply or "Gerai.", actions)


class ProBrainError(RuntimeError):
    pass


class _NotReady(RuntimeError):
    """Nuolatinis Claude dar neparuoštas – komanda vykdoma atskiru paleidimu."""


class _Session:
    """Vienas veikiantis Claude Code pokalbis (ClaudeSDKClient), naudojamas komandai po komandos."""

    def __init__(self, brain: ProBrain):
        self.brain = brain
        self.turn: dict[str, Any] = {}
        self.turns = 0
        self.ready = threading.Event()
        self.failed = False
        self.client = None
        self.tail: asyncio.Task | None = None  # ankstesnis ėjimas, kurį Claude dar baigia fone
        self.started = time.monotonic()
        self.last_used = self.started

    def worn(self) -> bool:
        """Ar laikas naujam pokalbiui: daug komandų, ilga pertrauka arba labai senas."""
        now = time.monotonic()
        return (self.turns >= SESSION_MAX_TURNS or (self.turns > 0 and now - self.last_used > SESSION_IDLE_S)
                or now - self.started > SESSION_MAX_AGE_S)

    async def start(self) -> None:
        from claude_agent_sdk import ClaudeSDKClient

        try:
            server, guard = self.brain._tools_and_guard(self.turn)
            system = system_prompt(context="Tikslus laikas ir kontekstas pateikiami kiekvienos komandos pradžioje – "
                                           "jie naujesni už čia nurodytą laiką.")
            self.client = ClaudeSDKClient(self.brain._options(system, server, guard))
            await self.client.connect()
            await asyncio.sleep(3)  # leidžiame Claude Code baigti krautis, kad pirma komanda būtų greita
            self.ready.set()
        except Exception as exc:
            log.warning("Nepavyko paruošti Claude: %s", exc)
            self.failed = True
            self.ready.set()

    async def ask(self, text: str) -> Reply:
        if self.failed or self.client is None:
            raise RuntimeError("Claude neparuoštas")
        if self.tail is not None:  # vienas pokalbis – vienas ėjimas vienu metu
            await asyncio.wait({self.tail})
            if self.failed:
                raise RuntimeError("Ankstesnis Claude ėjimas nepavyko")
        self.turns += 1
        self.last_used = time.monotonic()
        early: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self.turn.clear()
        self.turn.update(text=text, actions=[])
        if is_simple(text):
            self.turn["done"] = self._speak_early(early)
        talk = asyncio.create_task(self._talk(text))
        await asyncio.wait({talk, early}, return_when=asyncio.FIRST_COMPLETED)
        if talk.done():
            return Reply(talk.result() or "Gerai.", list(self.turn["actions"]))
        actions = list(self.turn["actions"])
        self.tail = asyncio.create_task(self._finish(talk, len(actions)))
        return Reply(early.result(), actions)

    @staticmethod
    def _speak_early(early: asyncio.Future) -> Callable[[str, dict, str, bool], None]:
        """Po pirmo įrankio: jei jis pavyko ir jo rezultatas tinka pasakyti, žmogus atsakymą gauna iškart."""
        first = True

        def done(name: str, args: dict, result: str, is_error: bool) -> None:
            nonlocal first
            text = spoken_result(name, args, result) if first and not is_error else None
            first = False
            if text and not early.done():
                early.set_result(text)

        return done

    async def _finish(self, talk: asyncio.Task, said: int) -> None:
        """Claude baigia ėjimą fone. Jei jis po pasakyto rezultato dar ką nors darė, galutinis atsakymas
        pranešamas, kad žmogus sužinotų ir apie tuos veiksmus."""
        try:
            text = await talk
        except Exception as exc:  # self.failed jau nustatytas: kita komanda gaus naują pokalbį
            log.warning("Claude nebaigė ėjimo po įvykdyto veiksmo: %s", exc)
            return
        if text and len(self.turn["actions"]) > said and self.brain.late:
            await asyncio.to_thread(self.brain.late, text)

    async def _talk(self, text: str) -> str:
        """Vienas pilnas Claude ėjimas; grąžina galutinį atsakymą."""
        from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, ToolUseBlock

        texts: list[str] = []
        final: str | None = None

        async def talk() -> None:
            nonlocal final
            await self.client.query(self.brain._turn_prompt(text))
            async for message in self.client.receive_response():
                if isinstance(message, AssistantMessage):
                    self.brain.answered_by = message.model
                    texts.extend(b.text for b in message.content if isinstance(b, TextBlock))
                    if any(isinstance(b, ToolUseBlock) and b.name == "WebSearch" for b in message.content):
                        if self.brain.status:
                            self.brain.status("Ieškau internete…")
                        if self.brain.activity:
                            self.brain.activity(phrase_for("WebSearch"))
                elif isinstance(message, ResultMessage):
                    if message.is_error:
                        raise ProBrainError(message.result or message.subtype)
                    final = message.result

        try:
            await asyncio.wait_for(talk(), SESSION_TIMEOUT_S)
        except BaseException:
            self.failed = True  # pvz. išnaudotas limitas – kitam kartui naujas pokalbis
            raise
        self.last_used = time.monotonic()
        return (final or " ".join(texts)).strip()

    async def close(self, patience: float = SESSION_TIMEOUT_S) -> None:
        if self.tail is not None and not self.failed:
            await asyncio.wait({self.tail}, timeout=patience)  # nenutraukti dar vykdomo veiksmo
        if self.client is not None:
            try:
                await asyncio.wait_for(self.client.disconnect(), 5)
            except BaseException:
                pass
            self.client = None
