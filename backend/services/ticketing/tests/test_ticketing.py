import asyncio
import os
import random
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from trippilot_common.adapters.memory_bus import InMemoryEventBus
from trippilot_common.contracts import TICKETING_EVENTS, IssueTicket, to_event
from trippilot_common.db import create_engine
from trippilot_common.events import Event
from trippilot_ticketing.module import Base, TicketingModule

COMMAND = IssueTicket(
    booking_id="b-1", flight_id="TP105-20270108", seats=["14A"], passenger_name="Asha Rao"
)


@pytest.fixture(params=["local", pytest.param("real", marks=pytest.mark.integration)])
async def engine(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    if request.param == "local":
        engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'ticketing.db'}")
    else:
        database_url = os.getenv("TEST_DATABASE_URL")
        if not database_url:
            pytest.skip("set TEST_DATABASE_URL to run against real PostgreSQL")
        engine = create_engine(database_url)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
    yield engine
    await engine.dispose()


async def run(engine: AsyncEngine, failure_rate: float, *commands: IssueTicket) -> list[Event]:
    """Start ticketing, send the commands, and return its replies."""
    replies: list[Event] = []

    async def record(event: Event) -> None:
        replies.append(event)

    module = TicketingModule(engine, failure_rate=failure_rate, rng=random.Random(0))
    bus = InMemoryEventBus(retry_delays=(0, 0))
    module.register(FastAPI(), bus)
    bus.subscribe(TICKETING_EVENTS, "test-saga", record)
    await module.start()
    await bus.start()
    try:
        for command in commands:
            await bus.publish(command.topic, to_event(command))
        await asyncio.wait_for(bus.wait_until_idle(), timeout=5)
    finally:
        await module.stop()
        await bus.stop()
    return replies


async def test_issues_a_13_digit_ticket(engine: AsyncEngine) -> None:
    [reply] = await run(engine, 0.0, COMMAND)

    assert reply.type == "TicketIssued"
    assert reply.payload["ticket_no"].isdigit()
    assert len(reply.payload["ticket_no"]) == 13


async def test_fails_when_the_airline_rejects(engine: AsyncEngine) -> None:
    [reply] = await run(engine, 1.0, COMMAND)

    assert reply.type == "TicketFailed"
    assert reply.payload["reason"] == "the airline rejected the ticket"


async def test_a_repeated_command_gets_the_same_ticket(engine: AsyncEngine) -> None:
    replies = await run(engine, 0.0, COMMAND, COMMAND, COMMAND)

    assert len({reply.payload["ticket_no"] for reply in replies}) == 1
