"""The traveller's confirmation: the only way a proposal from the agent becomes a booking.

It is called by the traveller's app (the Confirm button), never by the model: no MCP tool
reaches it, and the model never sees the proposal id. The payment token arrives here too, from
the payment provider's card form, so card details never pass through the model.

The proposal id is the booking's Idempotency-Key (Step 1), so a double click, a retry, or two
agent instances confirming at once still make exactly one booking.
"""

from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Any

from trippilot_agent.booking_api import BookingApi, BookingApiError
from trippilot_agent.sessions import Sessions


class ApprovalError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def confirm(
    sessions: Sessions, booking: BookingApi, proposal_id: str, payment_token: str
) -> dict[str, Any]:
    if (found := sessions.proposal(proposal_id)) is None:
        raise ApprovalError(404, "No such proposal: it may have been replaced, or the chat ended.")
    session, proposal = found
    if proposal.booking_id is not None:
        return await _ask(booking.get_booking(proposal.booking_id))
    if datetime.now(UTC) >= proposal.expires_at:
        raise ApprovalError(
            409, "This proposal expired with its seat hold. Ask the assistant to hold seats again."
        )
    flight = await _ask(booking.get_flight(proposal.flight_id))
    if flight["fare_inr"] * len(proposal.seats) != proposal.total_inr:
        raise ApprovalError(409, "The price changed since the proposal. Ask for a new proposal.")
    created = await _ask(
        booking.create_booking(
            proposal.hold_id,
            proposal.passenger_name,
            payment_token,
            idempotency_key=f"proposal-{proposal.proposal_id}",
        )
    )
    proposal.booking_id = created["booking_id"]
    session.holds.pop(proposal.hold_id, None)
    return created


async def _ask(call: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    try:
        return await call
    except BookingApiError as error:
        if error.status_code >= 500:
            raise ApprovalError(502, "The booking service is unavailable; try again.") from error
        raise ApprovalError(error.status_code, error.detail) from error
