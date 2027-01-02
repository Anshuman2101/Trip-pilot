"""Traffic bots: simulated passengers who search, pick seats, hold and book through the public API.

They make seats disappear while real users browse, and fight over the seats everyone wants.
"""

import asyncio
import logging
import random
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import httpx2 as httpx

logger = logging.getLogger(__name__)

POPULAR_ROUTES: tuple[tuple[str, str], ...] = (
    ("BLR", "GOI"),
    ("BOM", "DEL"),
    ("DEL", "BOM"),
    ("BLR", "DEL"),
    ("MAA", "BLR"),
    ("HYD", "BOM"),
    ("CCU", "DEL"),
    ("COK", "BLR"),
)
IN_PROGRESS = {"PENDING", "PAYMENT_AUTHORIZED", "TICKETED"}


@dataclass(frozen=True)
class TrafficConfig:
    bots: int = 20
    duration: float = 30.0  # seconds
    routes: Sequence[tuple[str, str]] = POPULAR_ROUTES
    days: int = 7  # bots travel between today and this many days ahead
    abandon_rate: float = 0.3  # share of holds that are never booked
    think_time: float = 0.5  # longest pause, in seconds, between a bot's journeys
    seed: int | None = None


@dataclass
class TrafficReport:
    counts: Counter[str] = field(default_factory=Counter)
    booking_ids: list[str] = field(default_factory=list)

    def line(self) -> str:
        names = ["search", "hold", "hold_conflict", "abandoned", "booked", "booking_conflict"]
        return " | ".join(f"{name} {self.counts[name]}" for name in [*names, "sold_out", "error"])


async def run_traffic(
    client: httpx.AsyncClient, config: TrafficConfig, report: TrafficReport | None = None
) -> TrafficReport:
    """Run ``config.bots`` passengers in parallel for ``config.duration`` seconds."""
    report = report if report is not None else TrafficReport()
    seed = config.seed if config.seed is not None else random.randrange(2**32)
    deadline = time.monotonic() + config.duration
    await asyncio.gather(
        *(
            _bot(client, config, report, random.Random(f"{seed}-{n}"), deadline)
            for n in range(config.bots)
        )
    )
    return report


def pick_seats(free: list[dict[str, Any]], party: int, rng: random.Random) -> list[str]:
    """Most passengers want a window seat near the front, so those seats are fought over."""
    ranked = sorted(free, key=lambda seat: (seat["type"] != "window", int(seat["seat_no"][:-1])))
    pool = [seat["seat_no"] for seat in ranked[: party * 4]]
    return rng.sample(pool, party) if len(pool) >= party else []


async def check_bookings(
    client: httpx.AsyncClient, booking_ids: Sequence[str]
) -> tuple[Counter[str], list[str]]:
    """Booking outcomes by status, and any seat held by two live bookings (must be none)."""
    limit = asyncio.Semaphore(20)

    async def fetch(booking_id: str) -> dict[str, Any]:
        async with limit:
            return (await client.get(f"/bookings/{booking_id}")).json()

    bookings = await asyncio.gather(*(fetch(b) for b in booking_ids))
    owners: defaultdict[tuple[str, str], list[str]] = defaultdict(list)
    for booking in bookings:
        if booking["status"] != "CANCELLED":
            for seat in booking["seats"]:
                owners[(booking["flight_id"], seat)].append(booking["booking_id"])
    double_booked = [
        f"{flight} seat {seat}: {', '.join(ids)}"
        for (flight, seat), ids in owners.items()
        if len(ids) > 1
    ]
    return Counter(booking["status"] for booking in bookings), double_booked


async def wait_for_outcomes(
    client: httpx.AsyncClient, booking_ids: Sequence[str], timeout: float = 30
) -> tuple[Counter[str], list[str]]:
    """Like ``check_bookings``, once every saga has finished (sagas lag behind under load)."""
    deadline = time.monotonic() + timeout
    while True:
        statuses, double_booked = await check_bookings(client, booking_ids)
        settled = not any(statuses[status] for status in IN_PROGRESS)
        if settled or time.monotonic() > deadline:
            return statuses, double_booked
        await asyncio.sleep(0.2)


async def _bot(
    client: httpx.AsyncClient,
    config: TrafficConfig,
    report: TrafficReport,
    rng: random.Random,
    deadline: float,
) -> None:
    while time.monotonic() < deadline:
        try:
            await _journey(client, config, report, rng)
        except httpx.HTTPError as exc:
            report.counts["error"] += 1
            logger.warning("bot request failed: %r", exc)
        await asyncio.sleep(rng.uniform(0, config.think_time))


async def _journey(
    client: httpx.AsyncClient, config: TrafficConfig, report: TrafficReport, rng: random.Random
) -> None:
    origin, destination = rng.choice(config.routes)
    day = date.today() + timedelta(days=rng.randrange(config.days))
    report.counts["search"] += 1
    search = {"origin": origin, "destination": destination, "date": day.isoformat()}
    flights = _body(await client.get("/flights", params=search), report)
    flights = [flight for flight in flights or [] if flight["seats_left"] > 0]
    if not flights:
        report.counts["sold_out"] += 1
        return

    flight_id = rng.choice(flights)["flight_id"]
    seat_map = _body(await client.get(f"/flights/{flight_id}/seats"), report)
    free = [seat for seat in (seat_map or {}).get("seats", []) if seat["status"] == "free"]
    seats = pick_seats(free, party=rng.choices((1, 2, 3), weights=(70, 20, 10))[0], rng=rng)
    if not seats:
        report.counts["sold_out"] += 1
        return

    held = await client.post(
        "/holds", json={"flight_id": flight_id, "seats": seats}, headers=_new_key()
    )
    if held.status_code == 409:  # someone was faster
        report.counts["hold_conflict"] += 1
        return
    if (hold := _body(held, report)) is None:
        return
    report.counts["hold"] += 1

    if rng.random() < config.abandon_rate:
        report.counts["abandoned"] += 1
        if rng.random() < 0.5:  # the other half just walk away and let the hold expire
            await client.delete(f"/holds/{hold['hold_id']}")
        return

    booked = await client.post(
        "/bookings",
        json={"hold_id": hold["hold_id"], "passenger_name": f"Passenger {rng.randrange(10**6)}"},
        headers=_new_key(),
    )
    if booked.status_code == 409:
        report.counts["booking_conflict"] += 1
        return
    if (booking := _body(booked, report)) is not None:
        report.counts["booked"] += 1
        report.booking_ids.append(booking["booking_id"])


def _body(response: httpx.Response, report: TrafficReport) -> Any:
    if response.is_success:
        return response.json()
    report.counts["error"] += 1
    logger.warning("%s %s -> %s", response.request.method, response.url, response.status_code)
    return None


def _new_key() -> dict[str, str]:
    return {"Idempotency-Key": uuid4().hex}
