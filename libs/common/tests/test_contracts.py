from trippilot_common.contracts import (
    PAYMENT_COMMANDS,
    TICKETING_EVENTS,
    AuthorizePayment,
    TicketIssued,
    parse,
    to_event,
)
from trippilot_common.events import Event


def test_a_message_travels_as_an_event_keyed_by_booking() -> None:
    message = AuthorizePayment(booking_id="b-1", amount_inr=4400, payment_token="tok_visa")

    event = to_event(message)

    assert (event.type, event.key) == ("AuthorizePayment", "b-1")
    assert parse(event) == message


def test_each_message_knows_its_topic() -> None:
    assert AuthorizePayment.topic == PAYMENT_COMMANDS
    assert TicketIssued.topic == TICKETING_EVENTS


def test_unknown_message_types_are_ignored_not_fatal() -> None:
    assert parse(Event(type="SomethingNewer", key="b-1")) is None
