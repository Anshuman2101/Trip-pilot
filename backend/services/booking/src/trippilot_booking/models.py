"""Tables owned by the booking service."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, ForeignKey, Index, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from trippilot_common.contracts import Contract, to_event
from trippilot_common.db import UTCDateTime
from trippilot_common.events import Event


class Base(DeclarativeBase):
    pass


class Flight(Base):
    __tablename__ = "flights"
    __table_args__ = (Index("ix_flights_route_departure", "origin", "destination", "departs_at"),)

    flight_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    flight_no: Mapped[str] = mapped_column(String(8))
    airline: Mapped[str] = mapped_column(String(40))
    origin: Mapped[str] = mapped_column(String(3))
    destination: Mapped[str] = mapped_column(String(3))
    # Local airport time, as in airline schedules.
    departs_at: Mapped[datetime]
    arrives_at: Mapped[datetime]
    aircraft: Mapped[str] = mapped_column(String(8))
    fare_inr: Mapped[int]


class BookingStatus(StrEnum):
    PENDING = "PENDING"  # waiting for the payment to be authorized
    PAYMENT_AUTHORIZED = "PAYMENT_AUTHORIZED"  # money blocked, waiting for the ticket
    TICKETED = "TICKETED"  # ticket issued, waiting for the money to be captured
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"


class Booking(Base):
    __tablename__ = "bookings"

    booking_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    flight_id: Mapped[str] = mapped_column(ForeignKey("flights.flight_id"))
    status: Mapped[BookingStatus] = mapped_column(String(20))
    passenger_name: Mapped[str] = mapped_column(String(100))
    # Kept after cancellation, when the seats' rows in booked_seats are deleted.
    seat_nos: Mapped[list[str]] = mapped_column(JSON)
    total_inr: Mapped[int]
    ticket_no: Mapped[str | None] = mapped_column(String(20))
    cancel_reason: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class BookedSeat(Base):
    """One row per sold seat. The primary key is the final guard against double-booking."""

    __tablename__ = "booked_seats"

    flight_id: Mapped[str] = mapped_column(ForeignKey("flights.flight_id"), primary_key=True)
    seat_no: Mapped[str] = mapped_column(String(4), primary_key=True)
    booking_id: Mapped[str] = mapped_column(ForeignKey("bookings.booking_id"), index=True)


class IdempotencyKey(Base):
    """Saved in the same transaction as the booking, so a retry finds either both or neither."""

    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    booking_id: Mapped[str] = mapped_column(ForeignKey("bookings.booking_id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class OutboxMessage(Base):
    """A message to publish, saved in the same transaction as the change that caused it."""

    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(36), unique=True)
    topic: Mapped[str] = mapped_column(String(100))
    key: Mapped[str] = mapped_column(String(100))
    type: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)

    @classmethod
    def of(cls, message: Contract) -> "OutboxMessage":
        event = to_event(message)
        return cls(
            event_id=event.event_id,
            topic=message.topic,
            key=event.key,
            type=event.type,
            payload=event.payload,
            created_at=event.occurred_at,
        )

    def to_event(self) -> Event:
        return Event(
            type=self.type,
            key=self.key,
            payload=self.payload,
            event_id=self.event_id,
            occurred_at=self.created_at,
        )
