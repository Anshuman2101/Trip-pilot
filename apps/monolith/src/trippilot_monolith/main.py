"""Local mode: every service runs in this one process, wired to an in-memory event bus.

Run with: uvicorn trippilot_monolith.main:create_app --factory --reload
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fakeredis import FakeAsyncRedis, FakeServer
from fastapi import FastAPI

from trippilot_booking.module import BookingModule
from trippilot_common.adapters.memory_bus import InMemoryEventBus
from trippilot_common.config import AppMode, Settings
from trippilot_common.db import create_engine
from trippilot_common.service import ServiceModule


def create_app(
    settings: Settings | None = None, modules: Sequence[ServiceModule] | None = None
) -> FastAPI:
    settings = settings or Settings()
    if settings.app_mode is not AppMode.LOCAL:
        raise ValueError(
            "The monolith only runs in local mode; in full mode each service runs on its own."
        )

    bus = InMemoryEventBus()
    engine = create_engine(settings.database_url)
    # In-process Redis: runs the same Lua scripts as real Redis. Holds vanish on restart.
    redis = FakeAsyncRedis(server=FakeServer(), decode_responses=True)
    if modules is None:
        modules = [BookingModule(engine, redis)]

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        for module in modules:
            await module.start()
        await bus.start()
        yield
        await bus.stop()
        await redis.aclose()
        await engine.dispose()

    app = FastAPI(title="TripPilot (local mode)", lifespan=lifespan)
    app.state.bus = bus
    for module in modules:
        module.register(app, bus)

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {"status": "ok", "mode": settings.app_mode, "services": [m.name for m in modules]}

    return app
