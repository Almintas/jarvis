"""Claude per jūsų Claude Pro/Max planą (Claude Agent SDK), be API kreditų.

Agent SDK paleidžia Claude Code laptope ir naudoja jo prisijungimą (`claude` → /login),
todėl sąnaudos skaičiuojamos iš plano limitų.

Saugumas: Claude Code įprasti įrankiai (Bash, failų rašymas ir t. t.) IŠJUNGTI.
Claude mato tik paiešką internete (WebSearch, tik skaito), launch_app ir close_app, kurie veikia per tą patį
leidžiamų programų sąrašą.
"""

from __future__ import annotations

import asyncio
import tempfile
from typing import Any

from .action_log import ActionLog
from .brain import MAX_TOOL_ROUNDS, Reply, system_prompt
from .tools.launch_app import AppLauncher, AppNotAllowed, LaunchFailed

TOOL_NAME = "mcp__jarvis__launch_app"
CLOSE_TOOL_NAME = "mcp__jarvis__close_app"
# Iš Claude Code įrankių leidžiama tik paieška internete (orai, naujienos): ji nieko nekeičia kompiuteryje
BUILTIN_TOOLS = ["WebSearch"]
ALLOWED_TOOLS = {TOOL_NAME, CLOSE_TOOL_NAME, *BUILTIN_TOOLS}


class ProBrain:
    def __init__(self, launcher: AppLauncher, log: ActionLog, model: str | None = None):
        self.launcher = launcher
        self.log = log
        self.model = model or None
        # Tuščias darbo aplankas: Claude Code neįkelia jokių projekto failų ar nustatymų
        self._cwd = tempfile.mkdtemp(prefix="jarvis-")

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
            create_sdk_mcp_server,
            query,
            tool,
        )

        actions: list[dict[str, Any]] = []
        def make_tool(definition: dict):
            name = definition["name"]

            @tool(name, definition["description"], definition["input_schema"])
            async def run(args: dict[str, Any]) -> dict[str, Any]:
                app_id = str(args.get("app_id", ""))
                try:
                    result = self.launcher.run(name, app_id)
                except (AppNotAllowed, LaunchFailed) as exc:
                    entry = {"tool": name, "app_id": app_id, "ok": False, "error": str(exc), "via": "pro"}
                    self.log.write("tool_call", request=text, **entry)
                    actions.append(entry)
                    return {"content": [{"type": "text", "text": str(exc)}], "is_error": True}
                entry = {"tool": name, "app_id": app_id, "ok": True, "via": "pro"}
                self.log.write("tool_call", request=text, **entry)
                actions.append(entry)
                return {"content": [{"type": "text", "text": result}]}

            return run

        jarvis_tools = [make_tool(d) for d in self.launcher.tool_definitions()]

        async def only_jarvis_tools(name: str, _input: dict, _ctx: Any):
            # Antras saugiklis: kiekvienas įrankio kvietimas tikrinamas čia (allowed_tools
            # sąmoningai nenaudojamas, kad šis patikrinimas nebūtų praleistas)
            if name in ALLOWED_TOOLS:
                return PermissionResultAllow()
            return PermissionResultDeny(message="Šis įrankis Jarviui neleidžiamas.")

        async def prompt():
            yield {"type": "user", "message": {"role": "user", "content": text}}

        options = self.options = ClaudeAgentOptions(
            system_prompt=system_prompt(),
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
