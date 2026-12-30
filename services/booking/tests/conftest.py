"""Every test that uses ``infra`` runs on local-mode infrastructure (SQLite + fakeredis), and
again on real PostgreSQL + Redis when TEST_DATABASE_URL and TEST_REDIS_URL are set (as in CI)."""

import os
from collections.abc import AsyncIterator, Awaitable, Callable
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

MakeModule = Callable[..., Awaitable[BookingModule]]
MakeClient = Callable[[BookingModule], httpx.AsyncClient]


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
def make_module(infra: tuple[AsyncEngine, Redis]) -> MakeModule:
    """Builds and starts a booking module; pass ``redis=`` to give it a different Redis."""
    engine, default_redis = infra

    async def make(redis: Redis | None = None, **options: object) -> BookingModule:
        module = BookingModule(
            engine, redis or default_redis, schedule_start=SCHEDULE_DAY, schedule_days=1, **options
        )
        await module.start()
        return module

    return make


@pytest.fixture
async def make_client() -> AsyncIterator[MakeClient]:
    clients: list[httpx.AsyncClient] = []

    def make(module: BookingModule) -> httpx.AsyncClient:
        app = FastAPI()
        module.register(app, InMemoryEventBus())
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()


@pytest.fixture
async def client(make_module: MakeModule, make_client: MakeClient) -> httpx.AsyncClient:
    return make_client(await make_module())
