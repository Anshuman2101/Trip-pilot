import random

from trippilot_simulator.traffic import pick_seats


def seat(seat_no: str) -> dict[str, str]:
    letter = seat_no[-1]
    kind = "window" if letter in "AF" else "aisle" if letter in "CD" else "middle"
    return {"seat_no": seat_no, "type": kind, "status": "free"}


def test_bots_go_for_window_seats_near_the_front() -> None:
    free = [seat(s) for s in ["30A", "2C", "1A", "12F", "3B", "2F", "1B"]]

    picked = pick_seats(free, party=1, rng=random.Random(0))

    assert picked[0] in {"1A", "2F", "12F", "30A"}


def test_a_party_gets_distinct_seats_or_none() -> None:
    free = [seat(s) for s in ["1A", "1B", "1C"]]

    assert len(set(pick_seats(free, party=3, rng=random.Random(0)))) == 3
    assert pick_seats(free[:2], party=3, rng=random.Random(0)) == []
