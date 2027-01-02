"""TripPilot's MCP tools, called as an MCP client calls them, against a fake booking service.

The rules live in the tools, in code: whatever a model or an outside MCP client asks for, it
gets only what these allow.
"""

import json
from typing import Any

import pytest
from mcp import Client
from mcp.types import CallToolResult

from trippilot_agent.booking_api import BookingApiError
from trippilot_agent.fare_rules.documents import load_chunks
from trippilot_agent.fare_rules.search import FareRuleSearch
from trippilot_agent.fare_rules.stores import InMemoryRuleStore
from trippilot_agent.tools import build_tool_servers

DAY = "2027-01-08"
FLIGHT = "TP105-20270108"  # BLR -> GOI, 4,200 a seat; 1A and 1F are taken
READ_ONLY = {"search_flights", "get_seat_map", "search_fare_rules"}

# `kit` (conftest.py): the tool servers over a fake booking service; kit.call() runs a tool.


def data(result: CallToolResult) -> Any:
    assert not result.is_error, result.content
    return result.structured_content


def refusal(result: CallToolResult) -> str:
    assert result.is_error
    return "\n".join(part.text for part in result.content)


async def test_the_public_server_only_reads(kit) -> None:
    async with Client(kit.public) as client:
        tools = (await client.list_tools()).tools

    assert {tool.name for tool in tools} == READ_ONLY
    assert all(tool.annotations.read_only_hint for tool in tools)


async def test_the_agent_can_hold_and_propose_but_nothing_can_book_or_pay(kit) -> None:
    async with Client(kit.agent) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}

    assert names == READ_ONLY | {
        "hold_seats",
        "release_hold",
        "propose_booking",
        "list_my_bookings",
    }


async def test_finds_flights_and_explains_an_empty_search(kit) -> None:
    found = data(
        await kit.call("search_flights", None, origin="BLR", destination="GOI", travel_date=DAY)
    )
    none = data(
        await kit.call("search_flights", None, origin="BLR", destination="LHR", travel_date=DAY)
    )

    assert [(f["flight_id"], f["departs"], f["fare_inr"]) for f in found["flights"]] == [
        (FLIGHT, "2027-01-08 08:00", 4200),
        ("MZ231-20270108", "2027-01-08 17:30", 5650),
    ]
    assert none["flights"] == []
    assert "BLR, BOM, CCU, COK, DEL, GOI, HYD, MAA" in none["note"]


async def test_the_seat_map_lists_only_free_seats(kit) -> None:
    session = kit.sessions.create()
    data(await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["2A"]))

    seats = data(await kit.call("get_seat_map", None, flight_id=FLIGHT))

    assert seats["free_window"][:3] == ["2F", "3A", "3F"]  # 1A, 1F sold; 2A held
    assert len(seats["free_window"] + seats["free_aisle"] + seats["free_middle"]) == 177


async def test_an_outside_mcp_client_cannot_hold_seats(kit) -> None:
    message = refusal(await kit.call("hold_seats", None, flight_id=FLIGHT, seats=["3A"]))

    assert "only works inside a TripPilot chat" in message
    assert kit.booking.posted("/holds") == 0


async def test_holds_within_the_budget_only(kit) -> None:
    session = kit.sessions.create()
    session.budget_inr = 8000

    message = refusal(await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["3A", "3B"]))
    held = data(await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["3a"]))

    assert message.endswith(
        "Over the traveller's budget: 2 seat(s) x \u20b94,200 = \u20b98,400, budget \u20b98,000. "
        "Nothing was held."
    )
    assert (held["seats"], held["total_inr"]) == (["3A"], 4200)
    assert kit.booking.posted("/holds") == 1


async def test_a_chat_holds_one_set_of_seats_at_a_time(kit) -> None:
    session = kit.sessions.create()
    first = data(await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["3A"]))

    message = refusal(await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["4A"]))

    assert f"already holds 3A on {FLIGHT} (hold_id {first['hold_id']})" in message
    assert kit.booking.posted("/holds") == 1


@pytest.mark.parametrize(
    "arguments",
    [
        {"flight_id": FLIGHT, "seats": ["31A"]},  # no row 31
        {"flight_id": FLIGHT, "seats": []},
        {"flight_id": "../bookings/x", "seats": ["3A"]},
        {"flight_id": FLIGHT},
    ],
)
async def test_rejects_malformed_arguments_before_any_request(
    kit, arguments: dict[str, Any]
) -> None:
    session = kit.sessions.create()

    refusal(await kit.call("hold_seats", session, **arguments))

    assert kit.booking.calls == []


async def test_a_seat_taken_meanwhile_is_reported(kit) -> None:
    session = kit.sessions.create()

    message = refusal(await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["1A", "3A"]))

    assert message.endswith("seats not available: 1A")
    assert session.holds == {}


async def test_proposes_without_revealing_the_proposal_id(kit) -> None:
    session = kit.sessions.create()
    held = data(await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["3A"]))

    result = await kit.call(
        "propose_booking", session, hold_id=held["hold_id"], passenger_name=" Asha Rao "
    )

    [proposal] = session.proposals.values()
    assert data(result)["status"] == "Waiting for the traveller to press Confirm and pay."
    assert (proposal.seats, proposal.passenger_name, proposal.total_inr) == (
        ["3A"],
        "Asha Rao",
        4200,
    )
    assert proposal.proposal_id not in json.dumps(result.model_dump(mode="json"))
    assert kit.booking.posted("/bookings") == 0


async def test_proposes_only_this_chats_holds(kit) -> None:
    mine, theirs = kit.sessions.create(), kit.sessions.create()
    held = data(await kit.call("hold_seats", theirs, flight_id=FLIGHT, seats=["3A"]))

    proposing = await kit.call(
        "propose_booking", mine, hold_id=held["hold_id"], passenger_name="Eve"
    )
    releasing = await kit.call("release_hold", mine, hold_id=held["hold_id"])

    assert "Hold the seats in this chat first" in refusal(proposing)
    assert "This chat holds no such hold" in refusal(releasing)
    assert mine.proposals == {} and held["hold_id"] in kit.booking.holds


async def test_checks_the_budget_again_when_proposing(kit) -> None:
    session = kit.sessions.create()
    held = data(await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["3A"]))
    session.budget_inr = 4000  # the traveller lowered it after the hold

    result = await kit.call(
        "propose_booking", session, hold_id=held["hold_id"], passenger_name="Asha"
    )

    assert refusal(result).endswith("Nothing was proposed.")
    assert session.proposals == {}


async def test_releases_a_hold(kit) -> None:
    session = kit.sessions.create()
    held = data(await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["3A"]))

    data(await kit.call("release_hold", session, hold_id=held["hold_id"]))

    assert session.holds == {} and kit.booking.holds == {}


async def test_releasing_a_hold_withdraws_its_proposal(kit) -> None:
    session = kit.sessions.create()
    held = data(await kit.call("hold_seats", session, flight_id=FLIGHT, seats=["3A"]))
    await kit.call("propose_booking", session, hold_id=held["hold_id"], passenger_name="Asha")
    [proposal_id] = session.proposals

    data(await kit.call("release_hold", session, hold_id=held["hold_id"]))

    assert session.proposals == {}
    assert kit.sessions.proposal(proposal_id) is None  # Confirm now answers 404, not a failure


async def test_remembers_which_rule_sections_a_chat_retrieved(kit) -> None:
    session = kit.sessions.create()

    rules = data(
        await kit.call(
            "search_fare_rules",
            session,
            question="Monsoon Air Saver checked baggage allowance",
            airline="Monsoon Air",
            fare="Saver",
        )
    )

    ids = [section["id"] for section in rules["sections"]]
    assert ids[0] == "monsoon-air-saver#baggage-allowance"
    assert list(session.retrieved) == ids  # what the citation check accepts in this chat


async def test_finds_the_fares_rule_when_the_model_moves_the_fare_into_filters(kit, minilm) -> None:
    # Gemini 3.5 Flash-Lite's real call in the exam: airline and fare only as filters. With the
    # question alone, the right section wasn't among the 3 returned.
    rules = FareRuleSearch(InMemoryRuleStore(), minilm)
    await rules.index(load_chunks())
    _, agent = build_tool_servers(kit.api, rules, kit.sessions)
    arguments = {"question": "Can I get my money back if I cancel?"}

    async with Client(agent) as client:
        filtered = await client.call_tool(
            "search_fare_rules", {**arguments, "airline": "Monsoon Air", "fare": "Saver"}
        )
        general = await client.call_tool(
            "search_fare_rules",
            {"question": "How big can my cabin bag be?", "airline": "Monsoon Air", "fare": "Saver"},
        )

    assert "monsoon-air-saver#cancellation-and-refunds" in [
        s["id"] for s in data(filtered)["sections"]
    ]
    assert "baggage#cabin-bags" in [s["id"] for s in data(general)["sections"]]


async def test_an_outage_is_reported_without_internals(kit) -> None:
    kit.booking.fail_with = 503

    message = refusal(
        await kit.call("search_flights", None, origin="BLR", destination="GOI", travel_date=DAY)
    )

    assert message.endswith("The booking service is unavailable; try again shortly.")
    assert "upstream" not in message


async def test_ids_cannot_escape_their_url_segment(kit) -> None:
    with pytest.raises(BookingApiError) as refused:
        await kit.api.get_flight("../bookings/x")

    assert refused.value.status_code == 404
    assert kit.booking.calls == [("GET", "/flights/..%2Fbookings%2Fx")]
