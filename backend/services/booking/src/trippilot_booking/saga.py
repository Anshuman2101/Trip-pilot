"""Booking saga orchestrator: payment, then ticket, then capture. Undoes earlier steps on failure.

Each step is a compare-and-set on the booking's status, so a duplicate or out-of-order message
changes nothing.
"""

import logging
from collections.abc import Callable, Sequence

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trippilot_booking.models import BookedSeat, Booking, BookingStatus, OutboxMessage
from trippilot_common.contracts import (
    BookingCancelled,
    BookingConfirmed,
    CapturePayment,
    Contract,
    IssueTicket,
    Message,
    PaymentAuthorized,
    PaymentCaptured,
    PaymentDeclined,
    SeatsChanged,
    TicketFailed,
    TicketIssued,
    VoidPayment,
    parse,
)
from trippilot_common.events import Event

logger = logging.getLogger(__name__)

PENDING = BookingStatus.PENDING
PAYMENT_AUTHORIZED = BookingStatus.PAYMENT_AUTHORIZED
TICKETED = BookingStatus.TICKETED


class BookingSaga:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], on_outbox_write: Callable[[], None]
    ) -> None:
        self._sessions = sessions
        self._on_outbox_write = on_outbox_write

    async def handle(self, event: Event) -> None:
        """Apply a reply from payment or ticketing, and queue the next commands in the outbox."""
        message = parse(event)
        async with self._sessions.begin() as session:
            next_messages = await self._step(session, message)
            session.add_all(OutboxMessage.of(m) for m in next_messages)
        if next_messages:
            self._on_outbox_write()

    async def _step(self, session: AsyncSession, message: Contract | None) -> list[Contract]:
        match message:
            case PaymentAuthorized(booking_id=booking_id):
                if booking := await _move(session, booking_id, PENDING, PAYMENT_AUTHORIZED):
                    return [
                        IssueTicket(
                            booking_id=booking_id,
                            flight_id=booking.flight_id,
                            seats=booking.seat_nos,
                            passenger_name=booking.passenger_name,
                        )
                    ]
            case TicketIssued(booking_id=booking_id, ticket_no=ticket_no):
                if await _move(
                    session, booking_id, PAYMENT_AUTHORIZED, TICKETED, ticket_no=ticket_no
                ):
                    return [CapturePayment(booking_id=booking_id)]
            case PaymentCaptured(booking_id=booking_id):
                if booking := await _move(session, booking_id, TICKETED, BookingStatus.CONFIRMED):
                    return [BookingConfirmed(booking_id=booking_id, ticket_no=booking.ticket_no)]
            case PaymentDeclined(booking_id=booking_id, reason=reason):
                return await _cancel(session, booking_id, PENDING, reason)
            case TicketFailed(booking_id=booking_id, reason=reason):
                # The money is only blocked, not taken: voiding it means no refund is needed.
                undo = [VoidPayment(booking_id=booking_id)]
                return await _cancel(session, booking_id, PAYMENT_AUTHORIZED, reason, undo)
        return []


async def _move(
    session: AsyncSession,
    booking_id: str,
    expected: BookingStatus,
    new: BookingStatus,
    **changes: object,
) -> Booking | None:
    """Change the status only if it is still ``expected``. None means nothing changed."""
    booking = await session.scalar(
        update(Booking)
        .where(Booking.booking_id == booking_id, Booking.status == expected)
        .values(status=new, **changes)
        .returning(Booking)
    )
    if booking is None:
        logger.info("ignored for booking %s: not %s any more", booking_id, expected)
    return booking


async def _cancel(
    session: AsyncSession,
    booking_id: str,
    expected: BookingStatus,
    reason: str,
    undo: Sequence[Message] = (),
) -> list[Contract]:
    booking = await _move(
        session, booking_id, expected, BookingStatus.CANCELLED, cancel_reason=reason
    )
    if booking is None:
        return []
    await session.execute(delete(BookedSeat).where(BookedSeat.booking_id == booking_id))
    return [
        *undo,
        BookingCancelled(booking_id=booking_id, reason=reason),
        SeatsChanged(flight_id=booking.flight_id, seats=booking.seat_nos, status="free"),
    ]
