"""The whole booking saga, through the public HTTP APIs, in both run modes.

- local: one process (the monolith) with the in-memory bus, SQLite and fakeredis.
- full: booking, payment and ticketing as three separate apps, each with its own Kafka
  connection, on real PostgreSQL and Redis. Needs the TEST_* variables, as in CI.
"""

import asyncio
import os
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis

from trippilot_booking.main import create_app as booking_app
from trippilot_booking.models import Base as BookingTables
from trippilot_common.config import AppMode, Settings
from trippilot_common.db import create_engine
from trippilot_monolith.main import create_app as local_app
from trippilot_payment.main import create_app as payment_app
from trippilot_payment.module import DECLINED_TOKEN
from trippilot_payment.module import Base as PaymentTables
from trippilot_ticketing.main import create_app as ticketing_app
from trippilot_ticketing.module import Base as TicketingTables

FLIGHT = f"TP105-{date.today():%Y%m%d}"  # BLR -> GOI, seeded at startup


@dataclass
class System:
    booking: TestClient
    payment: TestClient


StartSystem = Callable[..., System]


@pytest.fixture(params=["local", pytest.param("full", marks=pytest.mark.integration)])
def start_system(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[StartSystem]:
    with ExitStack() as running:

        def start(**failure_rates: float) -> System:
            if request.param == "local":
                settings = Settings(_env_file=None, local_data_dir=tmp_path, **failure_rates)
                app = running.enter_context(TestClient(local_app(settings)))
                return System(booking=app, payment=app)
            settings = full_mode_settings(**failure_rates)
            reset(settings)
            booking, payment, _ = (
                running.enter_context(TestClient(create_app(settings)))
                for create_app in (booking_app, payment_app, ticketing_app)
            )
            return System(booking=booking, payment=payment)

        yield start


def full_mode_settings(**failure_rates: float) -> Settings:
    database_url = os.getenv("TEST_DATABASE_URL")
    redis_url = os.getenv("TEST_REDIS_URL")
    kafka = os.getenv("TEST_KAFKA_BOOTSTRAP_SERVERS")
    if not (database_url and redis_url and kafka):
        pytest.skip("set TEST_DATABASE_URL, TEST_REDIS_URL and TEST_KAFKA_BOOTSTRAP_SERVERS")
    return Settings(
        _env_file=None,
        app_mode=AppMode.FULL,
        # One database for all three here; their tables don't overlap. Deployed, each has its own.
        database_url=database_url,
        redis_url=redis_url,
        kafka_bootstrap_servers=kafka,
        kafka_topic_prefix=f"test-{uuid4().hex[:8]}.",
        **failure_rates,
    )


def reset(settings: Settings) -> None:
    async def wipe() -> None:
        engine = create_engine(settings.require_database_url())
        async with engine.begin() as connection:
            for tables in (BookingTables, PaymentTables, TicketingTables):
                await connection.run_sync(tables.metadata.drop_all)
        await engine.dispose()
        redis = Redis.from_url(settings.redis_url)
        await redis.flushdb()
        await redis.aclose()

    asyncio.run(wipe())


def book(client: TestClient, seat: str = "14A", payment_token: str = "tok_visa") -> str:
    held = client.post(
        "/holds",
        json={"flight_id": FLIGHT, "seats": [seat]},
        headers={"Idempotency-Key": uuid4().hex},
    )
    assert held.status_code == 201, held.text
    booked = client.post(
        "/bookings",
        json={
            "hold_id": held.json()["hold_id"],
            "passenger_name": "Asha Rao",
            "payment_token": payment_token,
        },
        headers={"Idempotency-Key": uuid4().hex},
    )
    assert booked.status_code == 201, booked.text
    return booked.json()["booking_id"]


def eventually(read: Callable[[], object], expected: object, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while (value := read()) != expected:
        if time.monotonic() > deadline:
            raise AssertionError(f"still {value!r} after {timeout} s, expected {expected!r}")
        time.sleep(0.1)


def outcome(system: System, booking_id: str) -> dict:
    """Wait until the saga has finished, then return the booking."""

    def finished() -> bool:
        status = system.booking.get(f"/bookings/{booking_id}").json()["status"]
        return status in ("CONFIRMED", "CANCELLED")

    eventually(finished, True)
    return system.booking.get(f"/bookings/{booking_id}").json()


def payment_status(system: System, booking_id: str) -> str:
    return system.payment.get(f"/payments/{booking_id}").json()["status"]


def seat_status(system: System, seat: str) -> str:
    seats = system.booking.get(f"/flights/{FLIGHT}/seats").json()["seats"]
    return next(s["status"] for s in seats if s["seat_no"] == seat)


def test_a_booking_is_confirmed_once_paid_and_ticketed(start_system: StartSystem) -> None:
    system = start_system()

    booking_id = book(system.booking)

    booking = outcome(system, booking_id)
    assert booking["status"] == "CONFIRMED"
    assert len(booking["ticket_no"]) == 13
    assert payment_status(system, booking_id) == "CAPTURED"
    assert seat_status(system, "14A") == "booked"


def test_a_declined_card_cancels_the_booking_and_frees_the_seat(
    start_system: StartSystem,
) -> None:
    system = start_system()

    booking_id = book(system.booking, payment_token=DECLINED_TOKEN)

    booking = outcome(system, booking_id)
    assert (booking["status"], booking["cancel_reason"]) == ("CANCELLED", "card declined")
    assert payment_status(system, booking_id) == "DECLINED"
    assert seat_status(system, "14A") == "free"


def test_a_ticketing_failure_releases_the_blocked_money_and_the_seat(
    start_system: StartSystem,
) -> None:
    system = start_system(ticketing_failure_rate=1.0)

    booking_id = book(system.booking)

    booking = outcome(system, booking_id)
    assert booking["status"] == "CANCELLED"
    assert booking["cancel_reason"] == "the airline rejected the ticket"
    eventually(lambda: payment_status(system, booking_id), "VOIDED")  # never captured
    assert seat_status(system, "14A") == "free"
