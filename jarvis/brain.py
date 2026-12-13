"""Jarvio „smegenys“: Claude API su tikru tool use (ne tekstinėmis žymėmis)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import anthropic

from .action_log import ActionLog
from .tools.launch_app import AppLauncher, AppNotAllowed, LaunchFailed

SYSTEM_PROMPT = """Tu esi Jarvis – asmeninis vartotojo asistentas, ramus ir mandagus britų liokajus.
Visada atsakyk taisyklinga lietuvių kalba, trumpai (vienu ar dviem sakiniais), nes atsakymai bus įgarsinami.
Vartotoją vadink „pone“.
Veiksmus kompiuteryje atlik tik per tau suteiktus įrankius. Jei prašymui įvykdyti tinkamo įrankio nėra,
mandagiai pasakyk, kad to padaryti dar negali. Niekada neapsimesk, kad veiksmą atlikai, jei įrankis grąžino klaidą."""

MAX_TOOL_ROUNDS = 5
FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class Reply:
    text: str
    actions: list[dict[str, Any]] = field(default_factory=list)


class Brain:
    def __init__(self, client: anthropic.Anthropic, model: str, launcher: AppLauncher, log: ActionLog):
        self.client = client
        self.model = model
        self.launcher = launcher
        self.log = log

    def _tools(self) -> list[dict]:
        return [self.launcher.tool_definition()]

    def _run_tool(self, name: str, tool_input: dict[str, Any]) -> tuple[str, bool, dict[str, Any]]:
        """Grąžina (rezultato tekstas, ar klaida, žurnalo įrašas)."""
        if name != "launch_app":
            return f"Nežinomas įrankis: {name}", True, {"tool": name, "ok": False, "error": "unknown_tool"}
        app_id = str(tool_input.get("app_id", ""))
        try:
            app = self.launcher.launch(app_id)
        except (AppNotAllowed, LaunchFailed) as exc:
            return str(exc), True, {"tool": name, "app_id": app_id, "ok": False, "error": str(exc)}
        return f"{app.name} paleistas.", False, {"tool": name, "app_id": app_id, "ok": True}

    def handle(self, text: str) -> Reply:
        messages: list[dict[str, Any]] = [{"role": "user", "content": text}]
        actions: list[dict[str, Any]] = []

        for _ in range(MAX_TOOL_ROUNDS):
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=4096,
                system=SYSTEM_PROMPT,
                tools=self._tools(),
                messages=messages,
                output_config={"effort": "low"},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )

            if response.stop_reason == "refusal":
                return Reply("Atsiprašau, pone, šio prašymo įvykdyti negaliu.", actions)

            if response.stop_reason != "tool_use":
                return Reply(_text_of(response) or "Gerai, pone.", actions)

            messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                content, is_error, entry = self._run_tool(block.name, dict(block.input))
                self.log.write("tool_call", request=text, **entry)
                actions.append(entry)
                results.append(
                    {"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": is_error}
                )
            messages.append({"role": "user", "content": results})

        return Reply("Atsiprašau, pone, užduotis užtruko per ilgai ir ją nutraukiau.", actions)


def _text_of(response: Any) -> str:
    return "".join(b.text for b in response.content if getattr(b, "type", None) == "text").strip()
