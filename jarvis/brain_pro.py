"""Claude per jūsų Claude Pro/Max planą (Claude Agent SDK), be API kreditų.

Agent SDK paleidžia Claude Code laptope ir naudoja jo prisijungimą (`claude` → /login),
todėl sąnaudos skaičiuojamos iš plano limitų.

Saugumas: Claude Code įprasti įrankiai (Bash, failų rašymas ir t. t.) IŠJUNGTI.
Claude mato tik paiešką internete (WebSearch, tik skaito) ir Jarvio įrankius (programos iš leidžiamų sąrašo,
Chrome, garsas, langai, terminalai) su tomis pačiomis schemomis ir saugikliais kaip API režime.
"""

from __future__ import annotations

import asyncio
import base64
import tempfile
from typing import Any, Callable

from .action_log import ActionLog
from .brain import MAX_TOOL_ROUNDS, Reply, run_tool, system_prompt
from .tools.base import Toolbox
from .tools.launch_app import AppLauncher

MCP_PREFIX = "mcp__jarvis__"
TOOL_NAME = MCP_PREFIX + "launch_app"
CLOSE_TOOL_NAME = MCP_PREFIX + "close_app"
# Iš Claude Code įrankių leidžiama tik paieška internete (orai, naujienos): ji nieko nekeičia kompiuteryje
BUILTIN_TOOLS = ["WebSearch"]


class ProBrain:
    def __init__(
        self, launcher: AppLauncher, log: ActionLog, model: str | None = None, toolbox: Toolbox | None = None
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

    def handle(self, text: str) -> Reply:
        return asyncio.run(self._handle(text))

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
        )

        texts: list[str] = []
        final: str | None = None
        try:
            async for message in query(prompt=prompt(), options=options):
                if isinstance(message, AssistantMessage):
                    texts.extend(b.text for b in message.content if isinstance(b, TextBlock))
                    if self.status and any(isinstance(b, ToolUseBlock) and b.name == "WebSearch"
                                           for b in message.content):
                        self.status("Ieškau internete…")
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
