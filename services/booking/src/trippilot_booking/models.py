"""Tables owned by the booking service."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from trippilot_common.db import UTCDateTime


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
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"


class Booking(Base):
    __tablename__ = "bookings"

    booking_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    flight_id: Mapped[str] = mapped_column(ForeignKey("flights.flight_id"))
    status: Mapped[BookingStatus] = mapped_column(String(16))
    passenger_name: Mapped[str] = mapped_column(String(100))
    total_inr: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    seats: Mapped[list["BookedSeat"]] = relationship(lazy="selectin", cascade="all, delete-orphan")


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
