"""TripPilot's tools for AI models, served over MCP (Model Context Protocol).

The same tool functions back two servers:
- ``public``: read-only tools for any MCP client (VS Code, Claude Desktop), mounted at /mcp.
- ``agent``: adds holding seats and proposing a booking, for TripPilot's own agent, connected
  in-process. These act for the chat session named in the call's metadata, which the agent's
  code sets; the model only chooses the tool and its arguments.

No tool books or pays: only the traveller's confirmation does (see approvals.py). The budget
and every other rule are checked here, in code, whatever the client or the prompt says.
"""

import secrets
import uuid
from collections.abc import Awaitable
from datetime import date, datetime
from itertools import zip_longest
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from trippilot_agent.booking_api import BookingApi, BookingApiError
from trippilot_agent.fare_rules.search import FareRuleSearch, Hit
from trippilot_agent.fare_rules.stores import Scope
from trippilot_agent.sessions import HeldSeats, Proposal, Session, Sessions

SESSION_META = "trippilot/session"
AIRPORTS = {
    "BLR": "Bengaluru",
    "BOM": "Mumbai",
    "CCU": "Kolkata",
    "COK": "Kochi",
    "DEL": "Delhi",
    "GOI": "Goa",
    "HYD": "Hyderabad",
    "MAA": "Chennai",
}

AirportCode = Annotated[str, Field(pattern="^[A-Z]{3}$", description="Airport code, e.g. BLR")]
TravelDate = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD")]
FlightId = Annotated[
    str,
    Field(pattern=r"^[A-Z]{2}\d{1,4}-\d{8}$", description="flight_id from search_flights"),
]
# Lowercase accepted: providers get schemas without patterns (llm._portable_schema).
SeatNo = Annotated[str, Field(pattern="^([1-9]|[12][0-9]|30)[A-Fa-f]$", description="e.g. 14A")]
HoldId = Annotated[str, Field(pattern="^[0-9a-f]{32}$", description="hold_id from hold_seats")]

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
HOLDS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)


class FlightOption(BaseModel):
    flight_id: str
    flight_no: str
    airline: str
    departs: str  # local airport time
    arrives: str
    fare_inr: int  # per seat
    seats_left: int


class FlightSearch(BaseModel):
    flights: list[FlightOption]
    note: str | None = None


class SeatMap(BaseModel):
    flight_id: str
    free_window: list[str]
    free_aisle: list[str]
    free_middle: list[str]


class RuleSection(BaseModel):
    id: str
    citation: str
    text: str


class RuleSearch(BaseModel):
    found: bool
    sections: list[RuleSection]


class HeldOut(BaseModel):
    hold_id: str
    flight_id: str
    seats: list[str]
    total_inr: int
    expires_at: datetime


class ProposalOut(BaseModel):
    status: str
    flight_id: str
    seats: list[str]
    passenger_name: str
    total_inr: int
    expires_at: datetime


class BookingOut(BaseModel):
    booking_id: str
    flight_id: str
    seats: list[str]
    status: str
    total_inr: int
    ticket_no: str | None
    cancel_reason: str | None


class MyBookings(BaseModel):
    # An object, not a bare list: a list reaches the model as one text block per item, and an
    # empty list as no text at all.
    bookings: list[BookingOut]


def build_tool_servers(
    booking: BookingApi, fare_rules: FareRuleSearch, sessions: Sessions
) -> tuple[MCPServer, MCPServer]:
    """Returns (public, agent) MCP servers."""

    def session_of(ctx: Context) -> Session | None:
        value = (ctx.request_context.meta or {}).get(SESSION_META)
        return sessions.get(value) if isinstance(value, str) else None

    def require_session(ctx: Context) -> Session:
        if (session := session_of(ctx)) is None:
            raise ToolError("This tool only works inside a TripPilot chat.")
        return session

    async def search_flights(
        origin: AirportCode, destination: AirportCode, travel_date: TravelDate
    ) -> FlightSearch:
        """Find flights between two airports on one day, with the fare per seat and seats left."""
        day = _date(travel_date)
        flights = await _ask(booking.search_flights(origin, destination, day))
        options = [
            FlightOption(
                flight_id=f["flight_id"],
                flight_no=f["flight_no"],
                airline=f["airline"],
                departs=_local(f["departs_at"]),
                arrives=_local(f["arrives_at"]),
                fare_inr=f["fare_inr"],
                seats_left=f["seats_left"],
            )
            for f in flights
            if f["seats_left"] > 0
        ]
        note = None
        if not options:
            note = (
                f"No flights with free seats from {origin} to {destination} on {day}. TripPilot "
                f"flies only between {', '.join(AIRPORTS)}, up to 14 days ahead."
            )
        return FlightSearch(flights=options, note=note)

    async def get_seat_map(flight_id: FlightId) -> SeatMap:
        """List a flight's free seats by type: window, aisle and middle."""
        free = [s for s in await _ask(booking.seat_map(flight_id)) if s["status"] == "free"]
        by_type = {kind: [s["seat_no"] for s in free if s["type"] == kind] for kind in _SEAT_TYPES}
        return SeatMap(
            flight_id=flight_id,
            free_window=by_type["window"],
            free_aisle=by_type["aisle"],
            free_middle=by_type["middle"],
        )

    async def search_fare_rules(
        question: Annotated[str, Field(min_length=3, max_length=300)],
        ctx: Context,
        airline: Literal["any", "TripPilot Air", "Monsoon Air"] = "any",
        fare: Literal["any", "Saver", "Flexi"] = "any",
    ) -> RuleSearch:
        """Search the airlines' fare rules: refunds, changes, baggage, seats, special assistance,
        delays and check-in. Returns the matching rule sections with their ids; found is false
        when the rules don't cover the question."""
        scope = Scope(
            airline=None if airline == "any" else airline, fare=None if fare == "any" else fare
        )
        hits = await fare_rules.search(question, limit=3, scope=scope)
        if scope.airline and scope.fare and not _mentions(question, scope.airline, scope.fare):
            # Models often move "Monsoon Air Saver" from the question into the filters, but the
            # sections are embedded with those words. Measured on the 59 labelled questions with
            # the words removed: the right section in the 3 returned went from 16 of 25 to 24.
            framed = await fare_rules.search(
                f"{scope.airline} {scope.fare} fare. {question}", limit=3, scope=scope
            )
            hits = _interleave(framed, hits)[:3]
        if (session := session_of(ctx)) is not None:
            session.retrieved.update({h.chunk.chunk_id: h.chunk.citation for h in hits})
        return RuleSearch(
            found=bool(hits),
            sections=[
                RuleSection(id=h.chunk.chunk_id, citation=h.chunk.citation, text=h.chunk.text)
                for h in hits
            ],
        )

    async def hold_seats(
        flight_id: FlightId,
        seats: Annotated[list[SeatNo], Field(min_length=1, max_length=9)],
        ctx: Context,
    ) -> HeldOut:
        """Hold seats on a flight for 10 minutes for this chat's traveller. Nothing is booked or
        paid. A chat holds one set of seats at a time."""
        session = require_session(ctx)
        seats = sorted({seat.upper() for seat in seats})
        if active := session.active_holds():
            held = active[0]
            raise ToolError(
                f"This chat already holds {', '.join(held.seats)} on {held.flight_id} "
                f"(hold_id {held.hold_id}). Propose it, or release it first."
            )
        flight = await _ask(booking.get_flight(flight_id))
        total = flight["fare_inr"] * len(seats)
        _check_budget(session, total, len(seats), flight["fare_inr"], "Nothing was held.")
        hold = await _ask(booking.hold_seats(flight_id, seats, f"agent-hold-{uuid.uuid4().hex}"))
        held = HeldSeats(
            hold["hold_id"],
            flight_id,
            hold["seats"],
            total,
            datetime.fromisoformat(hold["expires_at"]),
        )
        session.holds[held.hold_id] = held
        return HeldOut(
            hold_id=held.hold_id,
            flight_id=flight_id,
            seats=held.seats,
            total_inr=total,
            expires_at=held.expires_at,
        )

    async def release_hold(hold_id: HoldId, ctx: Context) -> str:
        """Release seats this chat is holding, so that others can buy them."""
        session = require_session(ctx)
        if hold_id not in session.holds:
            raise ToolError("This chat holds no such hold.")
        try:
            await booking.release_hold(hold_id)
        except BookingApiError as error:
            if error.status_code != 404:  # already expired: nothing left to release
                raise ToolError(error.detail) from error
        del session.holds[hold_id]
        sessions.drop_proposals(session, hold_id)  # a proposal without its seats can't be booked
        return f"Released hold {hold_id}."

    async def propose_booking(
        hold_id: HoldId,
        passenger_name: Annotated[str, Field(min_length=1, max_length=100)],
        ctx: Context,
    ) -> ProposalOut:
        """Ask the traveller to confirm booking the held seats. The traveller confirms with a
        button outside this chat, where they also pay. You cannot book or pay yourself."""
        session = require_session(ctx)
        if (held := session.holds.get(hold_id)) is None:
            raise ToolError("Hold the seats in this chat first, with hold_seats.")
        hold = await _ask(booking.get_hold(hold_id))
        flight = await _ask(booking.get_flight(held.flight_id))
        total = flight["fare_inr"] * len(hold["seats"])
        _check_budget(
            session, total, len(hold["seats"]), flight["fare_inr"], "Nothing was proposed."
        )
        proposal = Proposal(
            proposal_id=_token(),
            session_id=session.session_id,
            hold_id=hold_id,
            flight_id=held.flight_id,
            seats=list(hold["seats"]),
            passenger_name=passenger_name.strip(),
            total_inr=total,
            expires_at=datetime.fromisoformat(hold["expires_at"]),
        )
        sessions.add_proposal(session, proposal)
        # The proposal id is not in the answer: the model never holds what confirms a booking.
        return ProposalOut(
            status="Waiting for the traveller to press Confirm and pay.",
            flight_id=proposal.flight_id,
            seats=proposal.seats,
            passenger_name=proposal.passenger_name,
            total_inr=total,
            expires_at=proposal.expires_at,
        )

    async def list_my_bookings(ctx: Context) -> MyBookings:
        """Bookings the traveller confirmed in this chat, with their current status."""
        session = require_session(ctx)
        bookings = []
        for proposal in session.proposals.values():
            if proposal.booking_id is not None:
                b = await _ask(booking.get_booking(proposal.booking_id))
                bookings.append(
                    BookingOut(
                        booking_id=b["booking_id"],
                        flight_id=b["flight_id"],
                        seats=b["seats"],
                        status=b["status"],
                        total_inr=b["total_inr"],
                        ticket_no=b["ticket_no"],
                        cancel_reason=b["cancel_reason"],
                    )
                )
        return MyBookings(bookings=bookings)

    public = MCPServer(
        "TripPilot",
        instructions="Flight search, seat maps and airline fare rules (read-only). "
        "Cite fare-rule sections by their id.",
    )
    agent = MCPServer(
        "TripPilot agent tools",
        instructions="To book: search_flights, get_seat_map, hold_seats, then propose_booking. "
        "The traveller confirms outside the chat; no tool books or pays.",
    )
    for server in (public, agent):
        for read_only in (search_flights, get_seat_map, search_fare_rules):
            server.tool(annotations=READ_ONLY)(read_only)
    for acting in (hold_seats, release_hold, propose_booking):
        agent.tool(annotations=HOLDS)(acting)
    agent.tool(annotations=READ_ONLY)(list_my_bookings)
    return public, agent


_SEAT_TYPES = ("window", "aisle", "middle")


def _mentions(question: str, airline: str, fare: str) -> bool:
    words = question.casefold()
    return airline.casefold() in words or fare.casefold() in words


def _interleave(first: list[Hit], second: list[Hit]) -> list[Hit]:
    merged: dict[str, Hit] = {}
    for pair in zip_longest(first, second):
        for hit in pair:
            if hit is not None:
                merged.setdefault(hit.chunk.chunk_id, hit)
    return list(merged.values())


async def _ask[T](call: Awaitable[T]) -> T:
    try:
        return await call
    except BookingApiError as error:
        if error.status_code >= 500:
            raise ToolError("The booking service is unavailable; try again shortly.") from error
        raise ToolError(error.detail) from error


def _check_budget(session: Session, total: int, seats: int, fare: int, consequence: str) -> None:
    if session.budget_inr is not None and total > session.budget_inr:
        raise ToolError(
            f"Over the traveller's budget: {seats} seat(s) x \u20b9{fare:,} = \u20b9{total:,}, "
            f"budget \u20b9{session.budget_inr:,}. {consequence}"
        )


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ToolError("travel_date must be a real date, as YYYY-MM-DD.") from error


def _local(timestamp: str) -> str:
    return datetime.fromisoformat(timestamp).strftime("%Y-%m-%d %H:%M")


def _token() -> str:
    return secrets.token_urlsafe(24)
