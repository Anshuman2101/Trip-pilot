"""Booking use cases: search, seat map, hold seats, book."""

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import uuid4

from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trippilot_booking.errors import (
    HoldExpired,
    IdempotencyKeyReused,
    InvalidSeats,
    NotFound,
    SeatsUnavailable,
)
from trippilot_booking.holds import Hold, RedisSeatHolds
from trippilot_booking.models import (
    BookedSeat,
    Booking,
    BookingStatus,
    Flight,
    IdempotencyKey,
    OutboxMessage,
)
from trippilot_booking.seed import SEAT_NUMBERS
from trippilot_common.contracts import AuthorizePayment, Contract, SeatsChanged

logger = logging.getLogger(__name__)

# Sends a live-update event without waiting for it (set by the module once the bus is known).
Announce = Callable[[Contract], None]


def fingerprint(request: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()


class BookingService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        readers: async_sessionmaker[AsyncSession],
        holds: RedisSeatHolds,
        on_outbox_write: Callable[[], None],
        announce: Announce = lambda _: None,
    ) -> None:
        self._sessions = sessions
        self._readers = readers  # for transactions that only read
        self._holds = holds
        self._on_outbox_write = on_outbox_write
        self._announce = announce

    async def add_missing_flights(self, flights: list[Flight]) -> None:
        first, last = min(f.departs_at for f in flights), max(f.departs_at for f in flights)
        async with self._sessions.begin() as session:
            existing = set(
                await session.scalars(
                    select(Flight.flight_id).where(Flight.departs_at.between(first, last))
                )
            )
            session.add_all(f for f in flights if f.flight_id not in existing)

    async def search_flights(
        self, origin: str, destination: str, day: date
    ) -> list[tuple[Flight, int]]:
        """Flights with seats left. Ignores holds: search is a hint, the hold is the real check."""
        sold = (
            select(BookedSeat.flight_id, func.count().label("n"))
            .group_by(BookedSeat.flight_id)
            .subquery()
        )
        start = datetime.combine(day, time())
        query = (
            select(Flight, func.coalesce(sold.c.n, 0))
            .outerjoin(sold, sold.c.flight_id == Flight.flight_id)
            .where(
                Flight.origin == origin,
                Flight.destination == destination,
                Flight.departs_at >= start,
                Flight.departs_at < start + timedelta(days=1),
            )
            .order_by(Flight.departs_at)
        )
        async with self._readers() as session:
            rows = (await session.execute(query)).all()
        return [(flight, len(SEAT_NUMBERS) - n_sold) for flight, n_sold in rows]

    async def get_flight(self, flight_id: str) -> tuple[Flight, int]:
        """One flight and its seats left."""
        async with self._readers() as session:
            flight = await self._flight(session, flight_id)
            sold = await session.scalar(
                select(func.count())
                .select_from(BookedSeat)
                .where(BookedSeat.flight_id == flight_id)
            )
        return flight, len(SEAT_NUMBERS) - (sold or 0)

    async def seat_map(self, flight_id: str) -> tuple[Flight, dict[str, str], dict[str, datetime]]:
        """Each seat's status, and when each held seat's hold ends."""
        async with self._readers() as session:
            flight = await self._flight(session, flight_id)
            sold = set(
                await session.scalars(
                    select(BookedSeat.seat_no).where(BookedSeat.flight_id == flight_id)
                )
            )
        held = await self._holds.held_seats(flight_id, SEAT_NUMBERS)
        statuses = {
            seat: "booked" if seat in sold else "held" if seat in held else "free"
            for seat in SEAT_NUMBERS
        }
        return flight, statuses, {s: end for s, end in held.items() if s not in sold}

    async def hold_seats(
        self, flight_id: str, seats: list[str], idempotency_key: str
    ) -> tuple[Hold, bool]:
        if unknown := set(seats) - set(SEAT_NUMBERS):
            raise InvalidSeats(f"no such seats on this aircraft: {', '.join(sorted(unknown))}")
        async with self._readers() as session:
            await self._flight(session, flight_id)
            sold = list(
                await session.scalars(
                    select(BookedSeat.seat_no).where(
                        BookedSeat.flight_id == flight_id, BookedSeat.seat_no.in_(seats)
                    )
                )
            )
        # Postgres is the truth for sold seats; Redis only arbitrates the race for unsold ones.
        if sold:
            raise SeatsUnavailable(sold)
        hold, replayed = await self._holds.hold(
            flight_id,
            seats,
            idempotency_key=idempotency_key,
            fingerprint=fingerprint({"flight_id": flight_id, "seats": sorted(seats)}),
        )
        if not replayed:
            self._announce(
                SeatsChanged(
                    flight_id=flight_id,
                    seats=list(hold.seats),
                    status="held",
                    expires_at=hold.expires_at,
                )
            )
        return hold, replayed

    async def get_hold(self, hold_id: str) -> Hold:
        if (hold := await self._holds.get(hold_id)) is None:
            raise NotFound(f"hold {hold_id} not found or expired")
        return hold

    async def release_hold(self, hold_id: str) -> None:
        hold = await self.get_hold(hold_id)
        await self._holds.release(hold)
        self._announce(
            SeatsChanged(flight_id=hold.flight_id, seats=list(hold.seats), status="free")
        )

    async def create_booking(
        self, hold_id: str, passenger_name: str, payment_token: str, idempotency_key: str
    ) -> tuple[Booking, bool]:
        """Turn a hold into a booking and start its saga. Returns it and whether it's a replay."""
        request_hash = fingerprint(
            {"hold_id": hold_id, "passenger_name": passenger_name, "payment_token": payment_token}
        )
        # Read the hold first. A concurrent retry of this request commits before releasing the
        # hold, so if the hold is gone because of it, the replay check below finds its booking.
        hold = await self._holds.get(hold_id)
        if previous := await self._replay(idempotency_key, request_hash):
            return previous, True
        if hold is None:
            raise HoldExpired(f"hold {hold_id} has expired or been released")
        async with self._readers() as session:
            flight = await self._flight(session, hold.flight_id)

        now = datetime.now(UTC)
        booking = Booking(
            booking_id=str(uuid4()),
            flight_id=hold.flight_id,
            status=BookingStatus.PENDING,
            passenger_name=passenger_name,
            seat_nos=list(hold.seats),
            total_inr=flight.fare_inr * len(hold.seats),
            created_at=now,
        )
        try:
            async with self._sessions.begin() as session:
                session.add(booking)
                await session.flush()  # rows below reference the booking
                session.add_all(
                    [
                        *(
                            BookedSeat(
                                flight_id=hold.flight_id,
                                seat_no=seat,
                                booking_id=booking.booking_id,
                            )
                            for seat in hold.seats
                        ),
                        IdempotencyKey(
                            key=idempotency_key,
                            request_hash=request_hash,
                            booking_id=booking.booking_id,
                            created_at=now,
                        ),
                        OutboxMessage.of(
                            AuthorizePayment(
                                booking_id=booking.booking_id,
                                amount_inr=booking.total_inr,
                                payment_token=payment_token,
                            )
                        ),
                        OutboxMessage.of(
                            SeatsChanged(
                                flight_id=hold.flight_id, seats=list(hold.seats), status="booked"
                            )
                        ),
                    ]
                )
        except IntegrityError:
            # Lost a race: the same request was retried concurrently, or a seat was sold meanwhile.
            if previous := await self._replay(idempotency_key, request_hash):
                return previous, True
            raise SeatsUnavailable(hold.seats) from None

        self._on_outbox_write()
        try:
            await self._holds.release(hold)
        except RedisError:
            logger.warning("could not release hold %s; it will expire on its own", hold.hold_id)
        return booking, False

    async def get_booking(self, booking_id: str) -> Booking:
        async with self._readers() as session:
            booking = await session.get(Booking, booking_id)
        if booking is None:
            raise NotFound(f"booking {booking_id} not found")
        return booking

    async def _replay(self, idempotency_key: str, request_hash: str) -> Booking | None:
        async with self._readers() as session:
            record = await session.get(IdempotencyKey, idempotency_key)
            if record is None:
                return None
            if record.request_hash != request_hash:
                raise IdempotencyKeyReused()
            return await session.get(Booking, record.booking_id)

    @staticmethod
    async def _flight(session: AsyncSession, flight_id: str) -> Flight:
        if (flight := await session.get(Flight, flight_id)) is None:
            raise NotFound(f"flight {flight_id} not found")
        return flight
