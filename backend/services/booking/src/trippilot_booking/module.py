"""Wires the booking service into an app: routes, saga handlers, outbox relay, tables, seed data."""

import asyncio
import logging
from datetime import date, timedelta

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from trippilot_booking.api import build_router
from trippilot_booking.errors import BookingError
from trippilot_booking.holds import RedisSeatHolds
from trippilot_booking.models import Base
from trippilot_booking.outbox import OutboxRelay
from trippilot_booking.saga import BookingSaga
from trippilot_booking.seed import generate_schedule
from trippilot_booking.service import BookingService
from trippilot_common.contracts import PAYMENT_EVENTS, TICKETING_EVENTS, Contract, to_event
from trippilot_common.db import read_only
from trippilot_common.events import EventBus

logger = logging.getLogger(__name__)


async def _error_response(_: Request, exc: BookingError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


class BookingModule:
    name = "booking"

    def __init__(
        self,
        engine: AsyncEngine,
        redis: Redis,
        *,
        hold_ttl: timedelta = timedelta(minutes=10),
        schedule_start: date | None = None,
        schedule_days: int = 14,
        relay_interval: float = 1.0,
    ) -> None:
        self._engine = engine
        self._schedule_start = schedule_start
        self._schedule_days = schedule_days
        self._bus: EventBus | None = None
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        readers = async_sessionmaker(read_only(engine), expire_on_commit=False)
        self.relay = OutboxRelay(sessions, interval=relay_interval)
        self._announcing: set[asyncio.Task[None]] = set()
        self.service = BookingService(
            sessions,
            readers,
            RedisSeatHolds(redis, hold_ttl),
            on_outbox_write=self.relay.notify,
            announce=self._announce,
        )
        self.saga = BookingSaga(sessions, on_outbox_write=self.relay.notify)

    def register(self, app: FastAPI, bus: EventBus) -> None:
        app.include_router(build_router(self.service))
        app.add_exception_handler(BookingError, _error_response)
        bus.subscribe(PAYMENT_EVENTS, self.name, self.saga.handle)
        bus.subscribe(TICKETING_EVENTS, self.name, self.saga.handle)
        self._bus = bus

    async def start(self) -> None:
        if self._bus is None:
            raise RuntimeError("register() must run before start()")
        # create_all is enough while the schema is young; migrations (Alembic) come later.
        async with self._engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        start = self._schedule_start or date.today()
        await self.service.add_missing_flights(generate_schedule(start, self._schedule_days))
        self.relay.start(self._bus)

    async def stop(self) -> None:
        await self.relay.stop()
        await asyncio.gather(*self._announcing, return_exceptions=True)

    def _announce(self, message: Contract) -> None:
        """Best effort, and never in the way: a hold neither waits for the bus nor fails with it.
        A lost live update is corrected by the hold's expiry time and the next seat-map load."""
        if self._bus is None:
            return
        task = asyncio.create_task(_publish(self._bus, message))
        self._announcing.add(task)
        task.add_done_callback(self._announcing.discard)


async def _publish(bus: EventBus, message: Contract) -> None:
    try:
        await asyncio.wait_for(bus.publish(message.topic, to_event(message)), timeout=5)
    except Exception:
        logger.warning("live update not sent: %s", message, exc_info=True)
