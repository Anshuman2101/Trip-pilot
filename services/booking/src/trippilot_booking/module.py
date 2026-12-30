"""Wires the booking service into an app: routes, error responses, tables and seed data."""

from datetime import date, timedelta

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from trippilot_booking.api import build_router
from trippilot_booking.errors import BookingError
from trippilot_booking.holds import RedisSeatHolds
from trippilot_booking.models import Base
from trippilot_booking.seed import generate_schedule
from trippilot_booking.service import BookingService
from trippilot_common.events import EventBus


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
    ) -> None:
        self._engine = engine
        self._schedule_start = schedule_start
        self._schedule_days = schedule_days
        self.service = BookingService(
            async_sessionmaker(engine, expire_on_commit=False), RedisSeatHolds(redis, hold_ttl)
        )

    def register(self, app: FastAPI, bus: EventBus) -> None:
        app.include_router(build_router(self.service))
        app.add_exception_handler(BookingError, _error_response)

    async def start(self) -> None:
        # create_all is enough while the schema is young; migrations (Alembic) come later.
        async with self._engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        start = self._schedule_start or date.today()
        await self.service.add_missing_flights(generate_schedule(start, self._schedule_days))
