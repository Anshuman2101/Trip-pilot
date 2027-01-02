"""Every test that uses ``infra`` runs on local-mode infrastructure (SQLite + fakeredis), and
again on real PostgreSQL + Redis when TEST_DATABASE_URL and TEST_REDIS_URL are set (as in CI)."""

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx2 as httpx
import pytest
from fakeredis import FakeAsyncRedis, FakeServer
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from trippilot_booking.models import Base
from trippilot_booking.module import BookingModule
from trippilot_common.adapters.memory_bus import InMemoryEventBus
from trippilot_common.db import create_engine

# Tests use the flights departing on this day; see FLIGHT in the test modules.
SCHEDULE_DAY = date(2027, 1, 8)


@dataclass
class RunningBooking:
    """A started booking service on its own in-memory bus. Nothing answers its commands."""

    module: BookingModule
    bus: InMemoryEventBus
    client: httpx.AsyncClient


StartBooking = Callable[..., Awaitable[RunningBooking]]


@pytest.fixture(params=["local", pytest.param("real", marks=pytest.mark.integration)])
async def infra(
    request: pytest.FixtureRequest, tmp_path: Path
) -> AsyncIterator[tuple[AsyncEngine, Redis]]:
    if request.param == "local":
        engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'booking.db'}")
        redis: Redis = FakeAsyncRedis(server=FakeServer(), decode_responses=True)
    else:
        database_url, redis_url = os.getenv("TEST_DATABASE_URL"), os.getenv("TEST_REDIS_URL")
        if not (database_url and redis_url):
            pytest.skip("set TEST_DATABASE_URL and TEST_REDIS_URL to run against real infra")
        engine = create_engine(database_url)
        redis = Redis.from_url(redis_url, decode_responses=True)
        await redis.flushdb()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
    yield engine, redis
    await redis.aclose()
    await engine.dispose()


@pytest.fixture
async def start_booking(infra: tuple[AsyncEngine, Redis]) -> AsyncIterator[StartBooking]:
    """Starts a booking service the way an app does; pass ``redis=`` to give it another Redis."""
    engine, default_redis = infra
    running: list[RunningBooking] = []

    async def start(redis: Redis | None = None, **options: object) -> RunningBooking:
        module = BookingModule(
            engine,
            redis or default_redis,
            schedule_start=SCHEDULE_DAY,
            schedule_days=1,
            relay_interval=0.05,
            **options,
        )
        app = FastAPI()
        bus = InMemoryEventBus(retry_delays=(0, 0))
        module.register(app, bus)
        await module.start()
        await bus.start()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        running.append(RunningBooking(module, bus, client))
        return running[-1]

    yield start
    for booking in running:
        await booking.client.aclose()
        await booking.module.stop()
        await booking.bus.stop()


@pytest.fixture
async def booking(start_booking: StartBooking) -> RunningBooking:
    return await start_booking()


@pytest.fixture
def client(booking: RunningBooking) -> httpx.AsyncClient:
    return booking.client
