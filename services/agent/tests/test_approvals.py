"""The traveller's confirmation: the only path from an agent's proposal to a booking."""

from datetime import UTC, datetime, timedelta

import pytest

from trippilot_agent.approvals import ApprovalError, confirm
from trippilot_agent.sessions import Proposal, Session

FLIGHT = "TP105-20270108"  # BLR -> GOI, 4,200 a seat

# `kit` (conftest.py): the tool servers over a fake booking service; kit.call() runs a tool.


async def propose(kit) -> tuple[Session, Proposal]:
    session = kit.sessions.create()
    held = await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["3A"])
    hold_id = held.structured_content["hold_id"]
    await kit.call("propose_booking", session, hold_id=hold_id, passenger_name="Asha Rao")
    [proposal] = session.proposals.values()
    return session, proposal


async def test_confirming_books_the_proposal(kit) -> None:
    session, proposal = await propose(kit)

    booking = await confirm(kit.sessions, kit.api, proposal.proposal_id, "tok_visa")

    assert (booking["seats"], booking["total_inr"], booking["status"]) == (["3A"], 4200, "PENDING")
    assert kit.booking.keys == {f"proposal-{proposal.proposal_id}": booking["booking_id"]}
    assert session.holds == {} and not proposal.open
    mine = await kit.call("list_my_bookings", session)
    assert [b["booking_id"] for b in mine.structured_content["bookings"]] == [booking["booking_id"]]


async def test_confirming_twice_books_once(kit) -> None:
    _, proposal = await propose(kit)

    first = await confirm(kit.sessions, kit.api, proposal.proposal_id, "tok_visa")
    again = await confirm(kit.sessions, kit.api, proposal.proposal_id, "tok_visa")

    assert first["booking_id"] == again["booking_id"]
    assert kit.booking.posted("/bookings") == 1


async def test_a_retry_that_reaches_the_booking_service_still_books_once(kit) -> None:
    _, proposal = await propose(kit)
    first = await confirm(kit.sessions, kit.api, proposal.proposal_id, "tok_visa")
    # As if the answer was lost, or another agent instance without this memory confirmed.
    proposal.booking_id = None

    again = await confirm(kit.sessions, kit.api, proposal.proposal_id, "tok_visa")

    assert again["booking_id"] == first["booking_id"]
    assert (kit.booking.posted("/bookings"), len(kit.booking.bookings)) == (2, 1)


async def test_refuses_an_unknown_proposal(kit) -> None:
    with pytest.raises(ApprovalError) as refused:
        await confirm(kit.sessions, kit.api, "made-up", "tok_visa")

    assert refused.value.status_code == 404


async def test_refuses_an_expired_proposal(kit) -> None:
    _, proposal = await propose(kit)
    proposal.expires_at = datetime.now(UTC) - timedelta(seconds=1)

    with pytest.raises(ApprovalError) as refused:
        await confirm(kit.sessions, kit.api, proposal.proposal_id, "tok_visa")

    assert refused.value.status_code == 409
    assert kit.booking.posted("/bookings") == 0


async def test_refuses_when_the_price_changed(kit) -> None:
    _, proposal = await propose(kit)
    kit.booking.flights[FLIGHT]["fare_inr"] = 4600

    with pytest.raises(ApprovalError, match="price changed") as refused:
        await confirm(kit.sessions, kit.api, proposal.proposal_id, "tok_visa")

    assert refused.value.status_code == 409
    assert kit.booking.posted("/bookings") == 0


async def test_an_outage_is_a_bad_gateway(kit) -> None:
    _, proposal = await propose(kit)
    kit.booking.fail_with = 503

    with pytest.raises(ApprovalError) as refused:
        await confirm(kit.sessions, kit.api, proposal.proposal_id, "tok_visa")

    assert refused.value.status_code == 502
    assert proposal.booking_id is None  # confirming again later is safe
