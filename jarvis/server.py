"""FastAPI serveris. Kiekviena užklausa privalo turėti slaptažodį (Authorization: Bearer <JARVIS_TOKEN>)."""

from __future__ import annotations

import secrets

import anthropic
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .action_log import ActionLog
from .brain import Brain
from .brain_pro import ProBrain, ProBrainError
from .config import Settings, load_settings
from .router import CommandRouter
from .tools.launch_app import AppLauncher, load_allowlist


class CommandIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class CommandOut(BaseModel):
    reply: str
    actions: list[dict]


def create_app(
    settings: Settings,
    brain=None,
    log: ActionLog | None = None,
    launcher: AppLauncher | None = None,
) -> FastAPI:
    log = log or ActionLog(settings.log_file)
    launcher = launcher or AppLauncher(load_allowlist(settings.apps_file))
    router = CommandRouter(launcher, log)
    if brain is None:
        if settings.brain == "api":
            brain = Brain(anthropic.Anthropic(), settings.model, launcher, log)
        else:
            brain = ProBrain(launcher, log, settings.model)

    # Jokių /docs ar /openapi.json: serveris neatskleidžia savo struktūros be slaptažodžio
    app = FastAPI(title="Jarvis", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        header = request.headers.get("authorization", "")
        scheme, _, given = header.partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(given.encode(), settings.token.encode()):
            client = request.client.host if request.client else "?"
            log.write("auth_failed", path=request.url.path, client=client)
            return JSONResponse({"detail": "Neteisingas arba trūkstamas slaptažodis"}, status_code=401)
        return await call_next(request)

    def get_brain() -> Brain:
        return brain

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/command", response_model=CommandOut)
    def command(body: CommandIn, b: Brain = Depends(get_brain)) -> CommandOut:
        log.write("command", text=body.text)
        reply = router.handle(body.text)
        if reply is not None:
            log.write("reply", text=body.text, reply=reply.text, via="router")
            return CommandOut(reply=reply.text, actions=reply.actions)
        try:
            reply = b.handle(body.text)
        except ProBrainError as exc:
            log.write("claude_error", text=body.text, error="ProBrainError", message=str(exc))
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Claude (Pro planas) klaida: {exc}") from exc
        except anthropic.APIError as exc:
            message = getattr(exc, "message", str(exc))
            log.write("claude_error", text=body.text, error=type(exc).__name__, message=message)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, _explain(exc, message)) from exc
        log.write("reply", text=body.text, reply=reply.text, via=settings.brain)
        return CommandOut(reply=reply.text, actions=reply.actions)

    @app.get("/log")
    def recent_log(n: int = 50) -> list[dict]:
        return log.tail(min(max(n, 1), 500))

    return app


def _explain(exc: anthropic.APIError, message: str) -> str:
    if "credit balance" in message.lower():
        return "Anthropic paskyroje trūksta kreditų (console.anthropic.com → Billing)"
    if isinstance(exc, anthropic.AuthenticationError):
        return "Neteisingas ANTHROPIC_API_KEY .env faile"
    if isinstance(exc, anthropic.RateLimitError):
        return "Per daug užklausų Claude API, pabandykite po minutės"
    if isinstance(exc, anthropic.APIConnectionError):
        return "Nepavyko prisijungti prie Claude API (interneto ryšys?)"
    return f"Claude API klaida: {message}"


def main() -> None:
    import uvicorn

    settings = load_settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
