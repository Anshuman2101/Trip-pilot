"""Breaks a running stack on purpose and checks that it recovers. Needs docker compose.

Run from the repository root, with the stack up and two copies of live:
    python backend/tests/stack/drills.py
"""

import subprocess
import time
import urllib.error

from smoke import (
    STREAMS,
    call,
    free_seats,
    get,
    open_stream,
    post,
    tomorrows_flight,
    wait_for_held,
)


def compose(*arguments: str) -> str:
    command = ["docker", "compose", *arguments]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def report(drill: str, result: str) -> None:
    print(f"::notice title=Drill: {drill}::{result}", flush=True)  # shown on the CI run page


def start_booking(flight_id: str) -> str:
    hold = post("/holds", {"flight_id": flight_id, "seats": [free_seats(flight_id)[0]]})
    booking = post("/bookings", {"hold_id": hold["hold_id"], "passenger_name": "Asha Rao"})
    return booking["booking_id"]


def assert_stays_pending(booking_id: str, seconds: float = 5) -> None:
    time.sleep(seconds)
    status = get(f"/bookings/{booking_id}")["status"]
    assert status == "PENDING", f"expected PENDING during the outage, got {status}"


def seconds_until_confirmed(booking_id: str, timeout: float = 120) -> float:
    started = time.monotonic()
    while (status := get(f"/bookings/{booking_id}")["status"]) != "CONFIRMED":
        waited = time.monotonic() - started
        assert waited < timeout, f"still {status} after {waited:.0f} s"
        time.sleep(0.2)
    return time.monotonic() - started


def payment_down(flight_id: str) -> None:
    compose("stop", "payment")
    booking_id = start_booking(flight_id)
    assert_stays_pending(booking_id)
    compose("up", "--detach", "--wait", "payment")
    waited = seconds_until_confirmed(booking_id)
    report("payment down", f"booking accepted, PENDING; CONFIRMED {waited:.1f} s after healthy")


def kafka_down(flight_id: str) -> None:
    compose("stop", "kafka")
    started = time.monotonic()
    booking_id = start_booking(flight_id)
    accepted = time.monotonic() - started
    assert_stays_pending(booking_id)
    compose("up", "--detach", "--wait", "kafka")
    waited = seconds_until_confirmed(booking_id)
    report(
        "Kafka down",
        f"hold + booking accepted in {accepted:.2f} s; CONFIRMED {waited:.1f} s after healthy",
    )


def reopen_like_the_page(flight_id: str, timeout: float = 30) -> tuple[object, int]:
    """A new stream, trying again every 3 s after a 502 or 504. Returns it and the refusals.

    nginx can answer 504 although another copy is healthy: when Docker's DNS drops the dead copy
    while nginx still waits for it, nginx has one copy left in its list and tries no other.
    """
    deadline = time.monotonic() + timeout
    refusals = 0
    while True:
        try:
            return open_stream(flight_id), refusals
        except urllib.error.HTTPError as error:
            if error.code not in (502, 504) or time.monotonic() > deadline:
                raise
            refusals += 1
            time.sleep(3)


def live_copy_killed(flight_id: str) -> None:
    streams = [open_stream(flight_id) for _ in range(STREAMS)]
    victim = compose("ps", "--quiet", "live").split()[0]
    subprocess.run(["docker", "kill", victim], check=True, capture_output=True)
    for stream in streams:
        stream.close()
    started = time.monotonic()
    reopened = [reopen_like_the_page(flight_id) for _ in range(STREAMS)]
    seconds = time.monotonic() - started
    streams = [stream for stream, _ in reopened]
    refusals = sum(count for _, count in reopened)
    seat = free_seats(flight_id)[0]
    hold = post("/holds", {"flight_id": flight_id, "seats": [seat]})
    earlier = [len(wait_for_held(stream, seat)) for stream in streams]
    for stream in streams:
        stream.close()
    assert call("DELETE", f"/holds/{hold['hold_id']}")[0] == 204
    report(
        "one live copy killed",
        f"{STREAMS} streams reopened in {seconds:.1f} s ({refusals} refused first), all live; "
        f"delayed changes each saw first: {earlier}",
    )


def whole_stack_restarted(flight_id: str) -> None:
    compose("stop", "payment")
    booking_id = start_booking(flight_id)
    assert_stays_pending(booking_id)  # its command now waits in Kafka
    compose("down")
    compose("up", "--detach", "--wait", "--wait-timeout", "300", "--scale", "live=2")
    waited = seconds_until_confirmed(booking_id)
    report("full restart", f"the half-done booking was CONFIRMED {waited:.1f} s after healthy")


if __name__ == "__main__":
    flight = tomorrows_flight()
    for drill in (payment_down, kafka_down, live_copy_killed, whole_stack_restarted):
        try:
            drill(flight)
        except Exception as error:
            reason = f"{type(error).__name__}: {error}".replace("\n", " ")
            print(f"::error title=Drill failed: {drill.__name__}::{reason}", flush=True)
            raise
