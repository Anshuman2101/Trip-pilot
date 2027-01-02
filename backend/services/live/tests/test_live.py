"""The live-update service on its own: what one browser's stream carries, and when it ends."""

import json
from datetime import UTC, datetime, timedelta

from trippilot_common.contracts import (
    BookingConfirmed,
    PaymentAuthorized,
    SeatsChanged,
    to_event,
)
from trippilot_live.module import LiveModule

FLIGHT = "TP105-20270108"


def seats(status: str, *numbers: str, expires_at: datetime | None = None):
    return to_event(
        SeatsChanged(flight_id=FLIGHT, seats=list(numbers), status=status, expires_at=expires_at)
    )


def parse(chunk: str) -> tuple[str, dict]:
    lines = dict(line.split(": ", 1) for line in chunk.strip().splitlines())
    return lines["event"], json.loads(lines["data"])


async def test_a_browser_gets_seat_changes_on_the_flight_it_watches() -> None:
    live = LiveModule()
    mine, other = live.events(f"flight:{FLIGHT}"), live.events("flight:MZ105-20270108")
    opening = await anext(mine)
    await anext(other)
    ends = datetime(2027, 1, 8, 10, 0, tzinfo=UTC)

    await live.handle(seats("held", "14A", "14B", expires_at=ends))

    assert opening.startswith("retry: 3000\n")  # reconnect after 3 s if the stream drops
    assert parse(await anext(mine)) == (
        "seats",
        {"seats": ["14A", "14B"], "status": "held", "expires_at": "2027-01-08T10:00:00Z"},
    )
    assert live.hub.watchers("flight:MZ105-20270108") == 1  # and its queue stays empty
    await mine.aclose()
    await other.aclose()


async def test_a_browser_gets_its_booking_outcome() -> None:
    live = LiveModule()
    stream = live.events("booking:b-1")
    await anext(stream)

    await live.handle(to_event(PaymentAuthorized(booking_id="b-1")))  # internal: not forwarded
    await live.handle(to_event(BookingConfirmed(booking_id="b-1", ticket_no="1234567890123")))

    assert parse(await anext(stream)) == (
        "booking",
        {"status": "CONFIRMED", "ticket_no": "1234567890123"},
    )
    await stream.aclose()


async def test_a_quiet_stream_sends_keep_alive_comments() -> None:
    live = LiveModule(keep_alive=0.05)
    stream = live.events(f"flight:{FLIGHT}")
    await anext(stream)

    assert await anext(stream) == ": keep-alive\n\n"  # a comment: browsers ignore it
    await stream.aclose()


async def test_a_browser_too_slow_to_keep_up_is_disconnected() -> None:
    live = LiveModule(queue_size=2)
    stream = live.events(f"flight:{FLIGHT}")
    await anext(stream)

    for seat in ("1A", "1B", "1C"):  # one more than its queue holds, while it reads nothing
        await live.handle(seats("booked", seat))

    received = [chunk async for chunk in stream]
    assert [parse(chunk)[1]["seats"] for chunk in received] == [["1B"]]
    assert live.hub.watchers(f"flight:{FLIGHT}") == 0  # it reconnects and reloads the map


async def test_a_closed_stream_stops_watching() -> None:
    live = LiveModule()
    stream = live.events(f"flight:{FLIGHT}")
    await anext(stream)

    await stream.aclose()  # the browser went away

    assert live.hub.watchers(f"flight:{FLIGHT}") == 0


async def test_held_seats_carry_when_their_hold_ends() -> None:
    event = seats("held", "2A", expires_at=datetime.now(UTC) + timedelta(minutes=10))

    assert SeatsChanged.model_validate(event.payload).expires_at is not None
    assert event.key == FLIGHT  # keyed by flight: one flight's changes stay in order
