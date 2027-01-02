"""Builds the web app that hosts one or more services. Each run mode wraps it in a launcher."""

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from trippilot_common.config import AppMode
from trippilot_common.events import EventBus
from trippilot_common.service import ServiceModule


def build_app(
    title: str,
    mode: AppMode,
    bus: EventBus,
    modules: Sequence[ServiceModule],
    *,
    on_shutdown: Sequence[Callable[[], Awaitable[object]]] = (),
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        for module in modules:
            await module.start()
        await bus.start()
        yield
        for module in modules:
            await module.stop()
        await bus.stop()
        for close in on_shutdown:
            await close()

    app = FastAPI(title=title, lifespan=lifespan)
    app.state.bus = bus
    for module in modules:
        module.register(app, bus)

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {"status": "ok", "mode": mode, "services": [m.name for m in modules]}

    return app


def serve_web_app(app: FastAPI, directory: Path) -> None:
    """Serves the built web app (npm run build) at /, if it is there. Call it last: routes added
    before it take precedence, so an API path never returns a file."""
    if (directory / "index.html").is_file():
        app.mount("/", StaticFiles(directory=directory, html=True), name="web")
