"""Messages the services exchange, and the topics they travel on.

Every message is keyed by booking_id, so all messages of one booking stay in order.
"""

from typing import ClassVar

from pydantic import BaseModel

from trippilot_common.events import Event

PAYMENT_COMMANDS = "payment.commands"
PAYMENT_EVENTS = "payment.events"
TICKETING_COMMANDS = "ticketing.commands"
TICKETING_EVENTS = "ticketing.events"
BOOKING_EVENTS = "booking.events"


class Message(BaseModel):
    topic: ClassVar[str]
    booking_id: str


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


_TYPES = {cls.__name__: cls for cls in Message.__subclasses__()}


def to_event(message: Message) -> Event:
    return Event(
        type=type(message).__name__,
        key=message.booking_id,
        payload=message.model_dump(mode="json"),
    )


def parse(event: Event) -> Message | None:
    """The message inside ``event``, or None for a type this version doesn't know."""
    message_type = _TYPES.get(event.type)
    return message_type.model_validate(event.payload) if message_type else None
