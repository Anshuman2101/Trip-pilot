"""The AI agent books a real flight in the monolith, with a scripted model (no key needed):
chat -> search -> seat map -> hold -> proposal -> the traveller confirms -> the booking saga
(payment, ticketing) -> the agent reports the ticket. Real LLMs are examined in Step 3c."""

import time
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from trippilot_agent.llm import ScriptedModel, call, last_tool_result, say
from trippilot_common.config import Settings
from trippilot_monolith.main import create_app

TODAY = date.today().isoformat()
FLIGHT = f"TP105-{date.today():%Y%m%d}"  # BLR -> GOI, seeded at startup


def wait_for_status(app: TestClient, booking_id: str, final: set[str]) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        booking = app.get(f"/bookings/{booking_id}").json()
        if booking["status"] in final:
            return booking
        time.sleep(0.05)
    raise AssertionError(f"booking {booking_id} is still {booking['status']}")


def test_the_agent_proposes_the_traveller_confirms_and_the_saga_tickets(tmp_path: Path) -> None:
    model = ScriptedModel(
        [
            call("search_flights", origin="BLR", destination="GOI", travel_date=TODAY),
            call("get_seat_map", flight_id=FLIGHT),
            lambda m: call(
                "hold_seats", flight_id=FLIGHT, seats=last_tool_result(m)["free_window"][:1]
            ),
            lambda m: call(
                "propose_booking", hold_id=last_tool_result(m)["hold_id"], passenger_name="Asha Rao"
            ),
            say("A window seat on TP105 is held for you. Press Confirm to pay."),
            call("list_my_bookings"),
            lambda m: say(f"Booking status: {last_tool_result(m)['bookings'][0]['status']}."),
        ]
    )
    settings = Settings(_env_file=None, local_data_dir=tmp_path)

    with TestClient(create_app(settings, model=model)) as app:
        chat = app.post(
            "/agent/chat",
            json={"message": "A window seat to Goa today, for Asha Rao.", "budget_inr": 20_000},
        ).json()
        [proposal] = chat["proposals"]
        confirm = f"/agent/proposals/{proposal['proposal_id']}/confirm"
        created = app.post(confirm, json={"payment_token": "tok_visa"})
        again = app.post(confirm, json={"payment_token": "tok_visa"})
        booking = wait_for_status(app, created.json()["booking_id"], {"CONFIRMED", "CANCELLED"})
        status = app.post(
            "/agent/chat",
            json={"message": "Is my booking done?", "session_id": chat["session_id"]},
        ).json()

    assert [step["ok"] for step in chat["steps"]] == [True, True, True, True]
    assert (proposal["flight_id"], proposal["passenger_name"]) == (FLIGHT, "Asha Rao")
    assert (created.status_code, again.json()["booking_id"]) == (201, booking["booking_id"])
    assert booking["status"] == "CONFIRMED" and booking["ticket_no"]
    assert (booking["seats"], booking["total_inr"]) == (proposal["seats"], proposal["total_inr"])
    assert status["reply"] == "Booking status: CONFIRMED."
