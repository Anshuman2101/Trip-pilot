"""Messages the services exchange, and the topics they travel on.

Saga messages are keyed by booking_id, so all messages of one booking stay in order. Seat
changes are keyed by flight_id, so all changes of one flight's seat map stay in order.
"""

from datetime import datetime
from typing import ClassVar, Literal

from pydantic import BaseModel

from trippilot_common.events import Event

PAYMENT_COMMANDS = "payment.commands"
PAYMENT_EVENTS = "payment.events"
TICKETING_COMMANDS = "ticketing.commands"
TICKETING_EVENTS = "ticketing.events"
BOOKING_EVENTS = "booking.events"
INVENTORY_EVENTS = "inventory.events"


class Contract(BaseModel):
    topic: ClassVar[str]

    @property
    def key(self) -> str:
        raise NotImplementedError


class Message(Contract):
    booking_id: str

    @property
    def key(self) -> str:
        return self.booking_id


# Commands from the booking saga to payment.
class AuthorizePayment(Message):
    topic = PAYMENT_COMMANDS
    amount_inr: int
    # A reference from the payment provider: card numbers never reach TripPilot.
    payment_token: str


class CapturePayment(Message):
    topic = PAYMENT_COMMANDS


class VoidPayment(Message):
    topic = PAYMENT_COMMANDS


# Replies from payment.
class PaymentAuthorized(Message):
    topic = PAYMENT_EVENTS


class PaymentDeclined(Message):
    topic = PAYMENT_EVENTS
    reason: str


class PaymentCaptured(Message):
    topic = PAYMENT_EVENTS


class PaymentVoided(Message):
    topic = PAYMENT_EVENTS


# Command from the booking saga to ticketing, and its replies.
class IssueTicket(Message):
    topic = TICKETING_COMMANDS
    flight_id: str
    seats: list[str]
    passenger_name: str


class TicketIssued(Message):
    topic = TICKETING_EVENTS
    ticket_no: str


class TicketFailed(Message):
    topic = TICKETING_EVENTS
    reason: str


# Outcome of a booking, for anyone interested (notifications, live updates).
class BookingConfirmed(Message):
    topic = BOOKING_EVENTS
    ticket_no: str


class BookingCancelled(Message):
    topic = BOOKING_EVENTS
    reason: str


# For live seat maps: the new status of some seats. Applying these in order gives the current map.
class SeatsChanged(Contract):
    topic = INVENTORY_EVENTS
    flight_id: str
    seats: list[str]
    status: Literal["held", "booked", "free"]
    # Holds end silently in Redis: a held seat is free again at this time unless told otherwise.
    expires_at: datetime | None = None

    @property
    def key(self) -> str:
        return self.flight_id


_TYPES = {cls.__name__: cls for cls in [*Message.__subclasses__(), SeatsChanged]}


def to_event(message: Contract) -> Event:
    return Event(
        type=type(message).__name__,
        key=message.key,
        payload=message.model_dump(mode="json"),
    )


def parse(event: Event) -> Contract | None:
    """The message inside ``event``, or None for a type this version doesn't know."""
    message_type = _TYPES.get(event.type)
    return message_type.model_validate(event.payload) if message_type else None
