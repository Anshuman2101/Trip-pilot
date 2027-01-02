"""Live updates over real HTTP: the monolith runs in uvicorn on a free port, because an
in-process client waits for the whole response and a server-sent-event stream never ends."""

import asyncio
import json
import socket
import threading
import time
from collections.abc import AsyncIterator, Iterator
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

import httpx2 as httpx
import pytest
import uvicorn

from trippilot_common.config import Settings
from trippilot_monolith.main import create_app

FLIGHT = f"TP105-{date.today() + timedelta(days=1):%Y%m%d}"  # BLR -> GOI tomorrow


@pytest.fixture
def base_url(tmp_path: Path) -> Iterator[str]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    settings = Settings(_env_file=None, local_data_dir=tmp_path)
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 60
    while not server.started:
        assert time.monotonic() < deadline, "the server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=30)


async def events(stream: httpx.Response) -> AsyncIterator[tuple[str, dict]]:
    """Parses server-sent events as they arrive, skipping comments and the retry line."""
    name = None
    async for line in stream.aiter_lines():
        if line.startswith("event: "):
            name = line.removeprefix("event: ")
        elif line.startswith("data: ") and name:
            yield name, json.loads(line.removeprefix("data: "))
            name = None


async def test_a_seat_map_and_a_booking_update_live(base_url: str) -> None:
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as client:
        async with client.stream("GET", f"/live/flights/{FLIGHT}") as seat_stream:
            seats = events(seat_stream)
            await asyncio.sleep(0.2)  # let the server register the watcher
            held = await client.post(
                "/holds",
                json={"flight_id": FLIGHT, "seats": ["7A", "7B"]},
                headers={"Idempotency-Key": uuid4().hex},
            )
            async with asyncio.timeout(10):
                name, change = await anext(seats)
            assert held.status_code == 201
            assert (name, change["seats"], change["status"]) == ("seats", ["7A", "7B"], "held")
            assert change["expires_at"]

            booked = (
                await client.post(
                    "/bookings",
                    json={"hold_id": held.json()["hold_id"], "passenger_name": "Asha Rao"},
                    headers={"Idempotency-Key": uuid4().hex},
                )
            ).json()
            async with asyncio.timeout(10):
                assert (await anext(seats))[1]["status"] == "booked"

        # A browser opens the booking's stream, then loads the booking, and trusts whichever
        # shows the outcome first: the saga may finish before the stream opens.
        async with client.stream("GET", f"/live/bookings/{booked['booking_id']}") as stream:
            snapshot = (await client.get(f"/bookings/{booked['booking_id']}")).json()
            if snapshot["status"] == "CONFIRMED":
                outcome = snapshot
            else:
                async with asyncio.timeout(15):
                    _, outcome = await anext(events(stream))

    assert outcome["status"] == "CONFIRMED" and outcome["ticket_no"]
