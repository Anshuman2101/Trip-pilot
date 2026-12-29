"""Local mode: every service runs in this one process, wired to an in-memory event bus.

Run with: uvicorn trippilot_monolith.main:create_app --factory --reload
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI

from trippilot_common.adapters.memory_bus import InMemoryEventBus
from trippilot_common.config import AppMode, Settings
from trippilot_common.service import ServiceModule

MODULES: list[ServiceModule] = []


def create_app(
    settings: Settings | None = None, modules: Sequence[ServiceModule] = MODULES
) -> FastAPI:
    settings = settings or Settings()
    if settings.app_mode is not AppMode.LOCAL:
        raise ValueError(
            "The monolith only runs in local mode; in full mode each service runs on its own."
        )

    bus = InMemoryEventBus()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await bus.start()
        yield
        await bus.stop()

    app = FastAPI(title="TripPilot (local mode)", lifespan=lifespan)
    app.state.bus = bus
    for module in modules:
        module.register(app, bus)

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {"status": "ok", "mode": settings.app_mode, "services": [m.name for m in modules]}

    return app
