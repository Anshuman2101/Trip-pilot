"""Builds the web app that hosts one or more services. Each run mode wraps it in a launcher."""

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI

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
