"""Failure drills: concurrent users, retries and a Redis that forgets its holds."""

import asyncio
from collections import Counter
from uuid import uuid4

import httpx2 as httpx
from fakeredis import FakeAsyncRedis, FakeServer

FLIGHT = "TP105-20270108"


async def hold(client: httpx.AsyncClient, seats: list[str]) -> httpx.Response:
    return await client.post(
        "/holds",
        json={"flight_id": FLIGHT, "seats": seats},
        headers={"Idempotency-Key": uuid4().hex},
    )


async def book(client: httpx.AsyncClient, hold_id: str, key: str | None = None) -> httpx.Response:
    return await client.post(
        "/bookings",
        json={"hold_id": hold_id, "passenger_name": "Asha Rao"},
        headers={"Idempotency-Key": key or uuid4().hex},
    )


async def test_fifty_users_race_for_one_seat_and_exactly_one_wins(
    client: httpx.AsyncClient,
) -> None:
    responses = await asyncio.gather(*(hold(client, ["14A"]) for _ in range(50)))

    assert Counter(r.status_code for r in responses) == {201: 1, 409: 49}


async def test_overlapping_family_holds_never_share_a_seat(client: httpx.AsyncClient) -> None:
    rows = [[f"{row}{seat}" for seat in "ABC"] for row in range(10, 14)]
    overlapping = [rows[i] + rows[i + 1] for i in range(len(rows) - 1)] * 5

    responses = await asyncio.gather(*(hold(client, seats) for seats in overlapping))

    won = [r.json()["seats"] for r in responses if r.status_code == 201]
    seats_won = [seat for seats in won for seat in seats]
    assert won
    assert len(seats_won) == len(set(seats_won))


async def test_concurrent_retries_of_one_booking_create_one_booking(
    client: httpx.AsyncClient,
) -> None:
    hold_id = (await hold(client, ["14A"])).json()["hold_id"]

    responses = await asyncio.gather(*(book(client, hold_id, key="retry-key") for _ in range(10)))

    assert {r.status_code for r in responses} == {201}
    assert len({r.json()["booking_id"] for r in responses}) == 1


async def test_double_clicked_booking_with_new_keys_books_once(client: httpx.AsyncClient) -> None:
    hold_id = (await hold(client, ["14A"])).json()["hold_id"]

    responses = await asyncio.gather(*(book(client, hold_id) for _ in range(10)))

    assert Counter(r.status_code for r in responses) == {201: 1, 409: 9}


async def test_database_blocks_double_booking_when_redis_forgets_a_hold(
    make_module, make_client
) -> None:
    # Two Redis instances that don't share data: like a restart or failover that lost writes.
    # Both users get a hold on 14A; the database's primary key on (flight, seat) picks one.
    def empty_redis() -> FakeAsyncRedis:
        return FakeAsyncRedis(server=FakeServer(), decode_responses=True)

    before = make_client(await make_module(redis=empty_redis()))
    after = make_client(await make_module(redis=empty_redis()))
    first = await hold(before, ["14A"])
    second = await hold(after, ["14A"])
    assert (first.status_code, second.status_code) == (201, 201)

    results = await asyncio.gather(
        book(before, first.json()["hold_id"]), book(after, second.json()["hold_id"])
    )

    assert sorted(r.status_code for r in results) == [201, 409]
