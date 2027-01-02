"""Checks a running full-mode stack through its one public address, like a browser would.

Run with: python tests/stack/smoke.py [http://127.0.0.1:8000]. Standard library only.
"""

import json
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from uuid import uuid4

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
STREAMS = 4  # nginx spreads them over the copies of live, so every copy is checked


def call(method: str, path: str, body: dict | None = None) -> tuple[int, str]:
    request = urllib.request.Request(
        BASE + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Idempotency-Key": uuid4().hex},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def get(path: str) -> dict | list:
    status, body = call("GET", path)
    assert status == 200, f"GET {path}: {status} {body[:300]}"
    return json.loads(body)


def post(path: str, body: dict) -> dict:
    status, text = call("POST", path, body)
    assert status == 201, f"POST {path}: {status} {text[:300]}"
    return json.loads(text)


def next_seat_change(stream) -> dict:
    for line in stream:
        if line.startswith(b"data: "):
            return json.loads(line.removeprefix(b"data: "))
    raise AssertionError("the live stream ended without an event")


def book(flight_id: str, seat: str, token: str) -> dict:
    hold = post("/holds", {"flight_id": flight_id, "seats": [seat]})
    booking = post(
        "/bookings",
        {"hold_id": hold["hold_id"], "passenger_name": "Asha Rao", "payment_token": token},
    )
    deadline = time.monotonic() + 60
    while booking["status"] not in ("CONFIRMED", "CANCELLED"):
        assert time.monotonic() < deadline, f"the saga did not finish: {booking}"
        time.sleep(0.5)
        booking = get(f"/bookings/{booking['booking_id']}")
    return booking


def main() -> None:
    status, page = call("GET", "/")
    assert status == 200 and '<div id="root">' in page, f"web app: {status} {page[:200]}"
    print("ok: the web app is served at /")

    tomorrow = date.today() + timedelta(days=1)
    flights = get(f"/flights?origin=BLR&destination=GOI&date={tomorrow}")
    flight_id = flights[0]["flight_id"]
    seats = get(f"/flights/{flight_id}/seats")["seats"]
    watched, confirmed, declined = [s["seat_no"] for s in seats if s["status"] == "free"][:3]
    print(f"ok: {len(flights)} flights, seat map of {flight_id}")

    url = f"{BASE}/live/flights/{flight_id}"
    streams = [urllib.request.urlopen(url, timeout=30) for _ in range(STREAMS)]
    hold = post("/holds", {"flight_id": flight_id, "seats": [watched]})
    with ThreadPoolExecutor(STREAMS) as pool:
        changes = list(pool.map(next_seat_change, streams))
    for stream in streams:
        stream.close()
    assert all(c["seats"] == [watched] and c["status"] == "held" for c in changes), changes
    assert call("DELETE", f"/holds/{hold['hold_id']}")[0] == 204
    print(f"ok: {STREAMS} live streams all saw seat {watched} held")

    booking = book(flight_id, confirmed, "tok_visa")
    assert booking["status"] == "CONFIRMED" and booking["ticket_no"], booking
    assert get(f"/payments/{booking['booking_id']}")["status"] == "CAPTURED"
    print(f"ok: booked {confirmed}, ticket {booking['ticket_no']}, payment captured")

    booking = book(flight_id, declined, "tok_chargeDeclined")
    assert booking["status"] == "CANCELLED", booking
    print(f"ok: declined card cancelled the booking ({booking['cancel_reason']})")

    rules = get("/fare-rules/search?q=Can+I+get+a+refund+on+a+Monsoon+Air+Saver+ticket")
    assert rules["found"], rules
    print(f"ok: fare rules from pgvector: {rules['results'][0]['citation']}")


if __name__ == "__main__":
    main()
