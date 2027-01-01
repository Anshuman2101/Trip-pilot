import json
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx2 as httpx
import pytest
from mcp import Client
from mcp.server import MCPServer
from mcp.types import CallToolResult

from trippilot_agent.booking_api import BookingApi
from trippilot_agent.fare_rules.documents import load_chunks
from trippilot_agent.fare_rules.embeddings import HashingEmbedder, MiniLMEmbedder
from trippilot_agent.fare_rules.search import FareRuleSearch
from trippilot_agent.fare_rules.stores import Base, InMemoryRuleStore, PgVectorRuleStore, RuleStore
from trippilot_agent.sessions import Session, Sessions
from trippilot_agent.tools import SESSION_META, build_tool_servers
from trippilot_common.db import create_engine


@pytest.fixture(params=["memory", pytest.param("pgvector", marks=pytest.mark.integration)])
async def store(request: pytest.FixtureRequest) -> AsyncIterator[RuleStore]:
    """The in-memory store, and PostgreSQL + pgvector when TEST_DATABASE_URL is set (as in CI)."""
    if request.param == "memory":
        yield InMemoryRuleStore()
        return
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("set TEST_DATABASE_URL to run against PostgreSQL with pgvector")
    engine = create_engine(database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
    store = PgVectorRuleStore(engine)
    await store.prepare()
    yield store
    await engine.dispose()


@pytest.fixture
async def fast_search(store: RuleStore) -> FareRuleSearch:
    """Indexed with a model-free embedder: shared words count, meaning doesn't."""
    search = FareRuleSearch(store, HashingEmbedder(), min_similarity=0.1)
    await search.index(load_chunks())
    return search


@pytest.fixture(scope="session")
def minilm() -> MiniLMEmbedder:
    """The real embedding model, downloaded once into models/ (git-ignored, cached in CI)."""
    return MiniLMEmbedder(Path("models"))


class FakeBooking:
    """Just enough of the booking service's HTTP API for the agent's tests. Records every call."""

    DAY = "2027-01-08"

    def __init__(self) -> None:
        self.flights = {
            "TP105-20270108": _flight("TP105", "TripPilot Air", "08:00", "09:10", 4200),
            "MZ231-20270108": _flight("MZ231", "Monsoon Air", "17:30", "18:40", 5650),
        }
        self.taken = {"1A", "1F"}  # sold or held by other travellers, on every flight
        self.holds: dict[str, dict[str, Any]] = {}
        self.bookings: dict[str, dict[str, Any]] = {}
        self.keys: dict[str, str] = {}  # Idempotency-Key -> booking id
        self.calls: list[tuple[str, str]] = []
        self.fail_with: int | None = None  # answer every request with this status, e.g. 503

    def posted(self, path: str) -> int:
        return sum(1 for method, p in self.calls if (method, p) == ("POST", path))

    def handle(self, request: httpx.Request) -> httpx.Response:
        # Routed on the raw path, as sent: an encoded "/" inside an id stays inside that id.
        path = request.url.raw_path.decode().partition("?")[0]
        self.calls.append((request.method, path))
        if self.fail_with is not None:
            return httpx.Response(self.fail_with, text="upstream connect error")
        parts = [unquote(part) for part in path.strip("/").split("/")]
        body = json.loads(request.content) if request.content else {}
        held = {seat for hold in self.holds.values() for seat in hold["seats"]}
        match request.method, parts:
            case "GET", ["flights"]:
                q = request.url.params
                found = [
                    f
                    for f in self.flights.values()
                    if (f["origin"], f["destination"]) == (q["origin"], q["destination"])
                    and f["departs_at"].startswith(q["date"])
                ]
                return httpx.Response(200, json=found)
            case "GET", ["flights", flight_id]:
                return _found(self.flights.get(flight_id), "flight")
            case "GET", ["flights", flight_id, "seats"]:
                seats = [
                    {"seat_no": seat, "type": _seat_type(seat), "status": "free"}
                    for seat in (f"{row}{letter}" for row in range(1, 31) for letter in "ABCDEF")
                ]
                for seat in seats:
                    if seat["seat_no"] in self.taken:
                        seat["status"] = "booked"
                    elif seat["seat_no"] in held:
                        seat["status"] = "held"
                return httpx.Response(200, json={"flight_id": flight_id, "seats": seats})
            case "POST", ["holds"]:
                if taken := sorted(set(body["seats"]) & (self.taken | held)):
                    detail = f"seats not available: {', '.join(taken)}"
                    return httpx.Response(409, json={"detail": detail})
                hold = {
                    "hold_id": uuid.uuid4().hex,
                    "flight_id": body["flight_id"],
                    "seats": sorted(body["seats"]),
                    "expires_at": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
                }
                self.holds[hold["hold_id"]] = hold
                return httpx.Response(201, json=hold)
            case "GET", ["holds", hold_id]:
                return _found(self.holds.get(hold_id), "hold")
            case "DELETE", ["holds", hold_id]:
                if self.holds.pop(hold_id, None) is None:
                    return _found(None, "hold")
                return httpx.Response(204)
            case "POST", ["bookings"]:
                key = request.headers["Idempotency-Key"]
                if key in self.keys:
                    return httpx.Response(201, json=self.bookings[self.keys[key]])
                if (hold := self.holds.pop(body["hold_id"], None)) is None:
                    detail = "hold has expired or been released"
                    return httpx.Response(409, json={"detail": detail})
                booking = {
                    "booking_id": str(uuid.uuid4()),
                    "flight_id": hold["flight_id"],
                    "status": "PENDING",
                    "passenger_name": body["passenger_name"],
                    "seats": hold["seats"],
                    "total_inr": self.flights[hold["flight_id"]]["fare_inr"] * len(hold["seats"]),
                    "ticket_no": None,
                    "cancel_reason": None,
                }
                self.bookings[booking["booking_id"]] = booking
                self.keys[key] = booking["booking_id"]
                return httpx.Response(201, json=booking)
            case "GET", ["bookings", booking_id]:
                return _found(self.bookings.get(booking_id), "booking")
        return _found(None, "route")


def _flight(number: str, airline: str, departs: str, arrives: str, fare: int) -> dict[str, Any]:
    return {
        "flight_id": f"{number}-20270108",
        "flight_no": number,
        "airline": airline,
        "origin": "BLR",
        "destination": "GOI",
        "departs_at": f"{FakeBooking.DAY}T{departs}:00",
        "arrives_at": f"{FakeBooking.DAY}T{arrives}:00",
        "aircraft": "A320",
        "fare_inr": fare,
        "seats_left": 178,
    }


def _seat_type(seat: str) -> str:
    letter = seat[-1]
    return "window" if letter in "AF" else "aisle" if letter in "CD" else "middle"


def _found(value: dict[str, Any] | None, what: str) -> httpx.Response:
    if value is None:
        return httpx.Response(404, json={"detail": f"{what} not found"})
    return httpx.Response(200, json=value)


@dataclass
class ToolKit:
    booking: FakeBooking
    sessions: Sessions
    public: MCPServer
    agent: MCPServer
    api: BookingApi

    async def call(self, tool: str, session: Session | None, **arguments: Any) -> CallToolResult:
        """Calls an agent tool as TripPilot's agent does: in-process, for a chat session.
        ``session`` None is an outside MCP client, which has no chat."""
        meta = {SESSION_META: session.session_id} if session else None
        async with Client(self.agent) as client:
            return await client.call_tool(tool, arguments, meta=meta)


@pytest.fixture
async def kit() -> AsyncIterator[ToolKit]:
    """The MCP tool servers over a fake booking service and a model-free fare-rule search."""
    fake = FakeBooking()
    api = BookingApi(
        httpx.AsyncClient(transport=httpx.MockTransport(fake.handle), base_url="http://booking")
    )
    rules = FareRuleSearch(InMemoryRuleStore(), HashingEmbedder(), min_similarity=0.1)
    await rules.index(load_chunks())
    sessions = Sessions()
    public, agent = build_tool_servers(api, rules, sessions)
    yield ToolKit(fake, sessions, public, agent, api)
    await api.aclose()
