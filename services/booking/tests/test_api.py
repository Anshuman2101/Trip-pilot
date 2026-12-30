from uuid import uuid4

import httpx2 as httpx

FLIGHT = "TP105-20270108"  # BLR -> GOI on the schedule day
SEARCH = {"origin": "BLR", "destination": "GOI", "date": "2027-01-08"}


async def hold(
    client: httpx.AsyncClient, seats: list[str], key: str | None = None, flight: str = FLIGHT
) -> httpx.Response:
    return await client.post(
        "/holds",
        json={"flight_id": flight, "seats": seats},
        headers={"Idempotency-Key": key or uuid4().hex},
    )


async def book(
    client: httpx.AsyncClient, hold_id: str, key: str | None = None, name: str = "Asha Rao"
) -> httpx.Response:
    return await client.post(
        "/bookings",
        json={"hold_id": hold_id, "passenger_name": name},
        headers={"Idempotency-Key": key or uuid4().hex},
    )


async def seat_status(client: httpx.AsyncClient, *seats: str) -> list[str]:
    statuses = {
        s["seat_no"]: s["status"]
        for s in (await client.get(f"/flights/{FLIGHT}/seats")).json()["seats"]
    }
    return [statuses[seat] for seat in seats]


async def test_search_lists_both_airlines_with_every_seat_free(client: httpx.AsyncClient) -> None:
    response = await client.get("/flights", params=SEARCH)

    assert response.status_code == 200
    flights = response.json()
    assert {f["flight_no"] for f in flights} == {"TP105", "MZ105"}
    assert {f["seats_left"] for f in flights} == {180}


async def test_hold_then_book_sells_the_seats(client: httpx.AsyncClient) -> None:
    held = await hold(client, ["14A", "14B"])
    assert held.status_code == 201
    hold_id = held.json()["hold_id"]

    booked = await book(client, hold_id)

    assert booked.status_code == 201
    booking = booked.json()
    fare = next(
        f["fare_inr"]
        for f in (await client.get("/flights", params=SEARCH)).json()
        if f["flight_id"] == FLIGHT
    )
    assert booking["status"] == "PENDING"
    assert booking["seats"] == ["14A", "14B"]
    assert booking["total_inr"] == 2 * fare
    assert await seat_status(client, "14A", "14B", "14C") == ["booked", "booked", "free"]
    assert (await client.get(f"/holds/{hold_id}")).status_code == 404
    assert (await client.get(f"/bookings/{booking['booking_id']}")).json() == booking
    seats_left = {
        f["flight_id"]: f["seats_left"]
        for f in (await client.get("/flights", params=SEARCH)).json()
    }
    assert seats_left[FLIGHT] == 178


async def test_held_seat_cannot_be_held_again(client: httpx.AsyncClient) -> None:
    await hold(client, ["14A"])

    second = await hold(client, ["14A", "14B"])

    assert second.status_code == 409
    assert second.json()["detail"] == "seats not available: 14A"
    assert await seat_status(client, "14A", "14B") == ["held", "free"]


async def test_released_hold_frees_the_seat(client: httpx.AsyncClient) -> None:
    hold_id = (await hold(client, ["14A"])).json()["hold_id"]

    assert (await client.delete(f"/holds/{hold_id}")).status_code == 204
    assert (await hold(client, ["14A"])).status_code == 201


async def test_sold_seat_cannot_be_held(client: httpx.AsyncClient) -> None:
    await book(client, (await hold(client, ["14A"])).json()["hold_id"])

    response = await hold(client, ["14A"])

    assert response.status_code == 409


async def test_retried_hold_returns_the_same_hold(client: httpx.AsyncClient) -> None:
    first = await hold(client, ["14A"], key="hold-key-1")
    again = await hold(client, ["14A"], key="hold-key-1")

    assert again.status_code == 201
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json() == first.json()


async def test_retried_booking_returns_the_same_booking(client: httpx.AsyncClient) -> None:
    hold_id = (await hold(client, ["14A"])).json()["hold_id"]

    first = await book(client, hold_id, key="booking-key-1")
    again = await book(client, hold_id, key="booking-key-1")

    assert again.status_code == 201
    assert again.headers["Idempotent-Replayed"] == "true"
    assert "Idempotent-Replayed" not in first.headers
    assert again.json() == first.json()


async def test_key_reused_for_a_different_booking_is_rejected(client: httpx.AsyncClient) -> None:
    first_hold = (await hold(client, ["14A"])).json()["hold_id"]
    second_hold = (await hold(client, ["15A"])).json()["hold_id"]
    await book(client, first_hold, key="booking-key-1")

    response = await book(client, second_hold, key="booking-key-1")

    assert response.status_code == 422
    assert await seat_status(client, "15A") == ["held"]


async def test_booking_needs_a_live_hold(client: httpx.AsyncClient) -> None:
    response = await book(client, "no-such-hold")

    assert response.status_code == 409


async def test_invalid_requests_are_rejected(client: httpx.AsyncClient) -> None:
    assert (await hold(client, ["14A"], flight="XX999-20270108")).status_code == 404
    assert (await hold(client, ["31A"])).status_code == 422
    assert (await hold(client, ["14A", "14a"])).status_code == 422
    assert (await hold(client, [])).status_code == 422
    no_key = await client.post("/holds", json={"flight_id": FLIGHT, "seats": ["14A"]})
    assert no_key.status_code == 422
    assert (await client.get("/flights", params={**SEARCH, "origin": "blr"})).status_code == 422
