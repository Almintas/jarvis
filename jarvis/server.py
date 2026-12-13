"""FastAPI serveris. Kiekviena užklausa privalo turėti slaptažodį (Authorization: Bearer <JARVIS_TOKEN>)."""

from __future__ import annotations

import secrets

import anthropic
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .action_log import ActionLog
from .brain import Brain
from .brain_pro import ProBrain, ProBrainError
from .config import Settings, load_settings
from .hud import HUD_FILE, STATES, StateHub
from .router import CommandRouter
from .tools.launch_app import AppLauncher, load_allowlist
from .voice.assistant import NOT_HEARD
from .voice.service import MAX_WAV_BYTES, BadAudio, VoiceService, read_wav


class CommandIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class CommandOut(BaseModel):
    reply: str
    actions: list[dict]


class VoiceOut(CommandOut):
    text: str


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class StateIn(BaseModel):
    state: str = Field(pattern="^(" + "|".join(STATES) + ")$")
    text: str = Field(default="", max_length=2000)
    duration_ms: int | None = Field(default=None, ge=0, le=600_000)


# Puslapis be slaptažodžio: jame nėra jokių duomenų, o slaptažodį jis klausia pats
# ir siunčia jį su kiekviena /events ir /command užklausa.
PUBLIC_PATHS = {"/hud"}


def create_app(
    settings: Settings,
    brain=None,
    log: ActionLog | None = None,
    launcher: AppLauncher | None = None,
    hub: StateHub | None = None,
    voice: VoiceService | None = None,
) -> FastAPI:
    hub = hub or StateHub()
    voice = voice or VoiceService()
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
        if request.method == "GET" and request.url.path in PUBLIC_PATHS:
            return await call_next(request)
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

    def run_command(text: str, b) -> CommandOut:
        log.write("command", text=text)
        reply = router.handle(text)
        if reply is not None:
            log.write("reply", text=text, reply=reply.text, via="router")
            hub.publish("speaking", reply.text)
            return CommandOut(reply=reply.text, actions=reply.actions)
        hub.publish("thinking")
        try:
            reply = b.handle(text)
        except ProBrainError as exc:
            log.write("claude_error", text=text, error="ProBrainError", message=str(exc))
            hub.publish("error", "Claude klaida")
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Claude (Pro planas) klaida: {exc}") from exc
        except anthropic.APIError as exc:
            message = getattr(exc, "message", str(exc))
            log.write("claude_error", text=text, error=type(exc).__name__, message=message)
            hub.publish("error", _explain(exc, message))
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, _explain(exc, message)) from exc
        log.write("reply", text=text, reply=reply.text, via=settings.brain)
        hub.publish("speaking", reply.text)
        return CommandOut(reply=reply.text, actions=reply.actions)

    @app.post("/command", response_model=CommandOut)
    def command(body: CommandIn, b: Brain = Depends(get_brain)) -> CommandOut:
        return run_command(body.text, b)

    @app.post("/voice", response_model=VoiceOut)
    async def voice_command(request: Request, b: Brain = Depends(get_brain)) -> VoiceOut:
        """Įrašas (WAV 16 kHz mono 16-bit, Content-Type: audio/wav) -> atpažintas tekstas ir atsakymas."""
        data = await request.body()
        if len(data) > MAX_WAV_BYTES:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Įrašas per ilgas")
        try:
            audio = read_wav(data)
        except BadAudio as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        hub.publish("thinking")
        try:
            text = await run_in_threadpool(voice.transcribe, audio)
        except ImportError as exc:
            hub.publish("idle")
            raise HTTPException(
                status.HTTP_501_NOT_IMPLEMENTED, "Balso paketai neįdiegti: pip install -r requirements-voice.txt"
            ) from exc
        log.write("voice", text=text, seconds=round(audio.size / 16000, 1))
        if not text:
            hub.publish("speaking", NOT_HEARD)
            return VoiceOut(text="", reply=NOT_HEARD, actions=[])
        out = await run_in_threadpool(run_command, text, b)
        return VoiceOut(text=text, **out.model_dump())

    @app.post("/speak")
    async def speak(body: SpeakIn) -> Response:
        """Tekstas -> MP3 su Jarvis balsu (audio/mpeg)."""
        try:
            mp3 = await run_in_threadpool(voice.synthesize, body.text)
        except ImportError as exc:
            raise HTTPException(
                status.HTTP_501_NOT_IMPLEMENTED, "Balso paketai neįdiegti: pip install -r requirements-voice.txt"
            ) from exc
        except Exception as exc:  # Edge balsui reikia interneto
            log.write("tts_error", error=type(exc).__name__, message=str(exc))
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Nepavyko įgarsinti (ar yra internetas?)") from exc
        return Response(mp3, media_type="audio/mpeg")

    @app.get("/hud")
    def hud_page() -> FileResponse:
        return FileResponse(HUD_FILE, media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/events")
    async def events() -> StreamingResponse:
        queue = hub.subscribe()
        return StreamingResponse(
            hub.stream(queue),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/state")
    def get_state() -> dict:
        return hub.current

    @app.post("/state")
    def set_state(body: StateIn) -> dict:
        hub.publish(body.state, body.text, body.duration_ms)
        return hub.current

    @app.get("/log")
    def recent_log(n: int = 50) -> list[dict]:
        return log.tail(min(max(n, 1), 500))

    app.state.hub = hub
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
