"""Payment tests run on SQLite, and again on real PostgreSQL when TEST_DATABASE_URL is set (CI)."""

import os
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from trippilot_common.adapters.delivery import dead_letter_topic
from trippilot_common.adapters.memory_bus import InMemoryEventBus
from trippilot_common.contracts import PAYMENT_COMMANDS, PAYMENT_EVENTS
from trippilot_common.db import create_engine
from trippilot_common.events import Event
from trippilot_payment.module import Base, PaymentModule


@dataclass
class RunningPayment:
    module: PaymentModule
    bus: InMemoryEventBus
    client: httpx.AsyncClient
    replies: list[Event] = field(default_factory=list)
    dead_letters: list[Event] = field(default_factory=list)


StartPayment = Callable[..., Awaitable[RunningPayment]]


@pytest.fixture(params=["local", pytest.param("real", marks=pytest.mark.integration)])
async def engine(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    if request.param == "local":
        engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'payment.db'}")
    else:
        database_url = os.getenv("TEST_DATABASE_URL")
        if not database_url:
            pytest.skip("set TEST_DATABASE_URL to run against real PostgreSQL")
        engine = create_engine(database_url)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def start_payment(engine: AsyncEngine) -> AsyncIterator[StartPayment]:
    running: list[RunningPayment] = []

    async def start(decline_rate: float = 0.0, seed: int = 0) -> RunningPayment:
        module = PaymentModule(engine, decline_rate=decline_rate, rng=random.Random(seed))
        app = FastAPI()
        bus = InMemoryEventBus(retry_delays=(0, 0))
        module.register(app, bus)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        payment = RunningPayment(module, bus, client)

        async def record_reply(event: Event) -> None:
            payment.replies.append(event)

        async def record_dead_letter(event: Event) -> None:
            payment.dead_letters.append(event)

        bus.subscribe(PAYMENT_EVENTS, "test-saga", record_reply)
        bus.subscribe(dead_letter_topic(PAYMENT_COMMANDS), "test-operators", record_dead_letter)
        await module.start()
        await bus.start()
        running.append(payment)
        return payment

    yield start
    for payment in running:
        await payment.client.aclose()
        await payment.module.stop()
        await payment.bus.stop()


@pytest.fixture
async def payment(start_payment: StartPayment) -> RunningPayment:
    return await start_payment()
