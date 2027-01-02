"""Simulated airline ticketing: issues a ticket, or fails at a configurable rate.

Like payment, it saves each outcome before replying, so a repeated command gets the same answer.
"""

import random
from datetime import UTC, datetime
from enum import StrEnum

from fastapi import FastAPI
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from trippilot_common.contracts import (
    TICKETING_COMMANDS,
    IssueTicket,
    Message,
    TicketFailed,
    TicketIssued,
    parse,
    to_event,
)
from trippilot_common.db import UTCDateTime
from trippilot_common.events import Event, EventBus


class TicketStatus(StrEnum):
    ISSUED = "ISSUED"
    FAILED = "FAILED"


class Base(DeclarativeBase):
    pass


class Ticket(Base):
    __tablename__ = "tickets"

    booking_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[TicketStatus] = mapped_column(String(16))
    ticket_no: Mapped[str | None] = mapped_column(String(13))
    failure_reason: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class TicketingModule:
    name = "ticketing"

    def __init__(
        self, engine: AsyncEngine, *, failure_rate: float = 0.0, rng: random.Random | None = None
    ) -> None:
        self._engine = engine
        self._sessions = async_sessionmaker(engine, expire_on_commit=False)
        self._failure_rate = failure_rate
        self._random = rng or random.Random()
        self._bus: EventBus | None = None

    def register(self, app: FastAPI, bus: EventBus) -> None:
        bus.subscribe(TICKETING_COMMANDS, self.name, self.handle)
        self._bus = bus

    async def start(self) -> None:
        async with self._engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def stop(self) -> None:
        pass

    async def handle(self, event: Event) -> None:
        async with self._sessions.begin() as session:
            reply = await self._apply(session, parse(event))
        if reply is not None and self._bus is not None:
            await self._bus.publish(reply.topic, to_event(reply))

    async def _apply(self, session: AsyncSession, message: Message | None) -> Message | None:
        if not isinstance(message, IssueTicket):
            return None
        ticket = await session.get(Ticket, message.booking_id)
        if ticket is None:
            failed = self._random.random() < self._failure_rate
            ticket = Ticket(
                booking_id=message.booking_id,
                status=TicketStatus.FAILED if failed else TicketStatus.ISSUED,
                # 13 digits, like an airline ticket number.
                ticket_no=None if failed else f"{self._random.randrange(10**13):013d}",
                failure_reason="the airline rejected the ticket" if failed else None,
                created_at=datetime.now(UTC),
            )
            session.add(ticket)
        if ticket.status == TicketStatus.FAILED:
            return TicketFailed(booking_id=ticket.booking_id, reason=ticket.failure_reason)
        return TicketIssued(booking_id=ticket.booking_id, ticket_no=ticket.ticket_no)
