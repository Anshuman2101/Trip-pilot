from datetime import date, timedelta

from trippilot_booking.seed import AIRLINES, AIRPORTS, SEAT_NUMBERS, generate_schedule, seat_type

DAY = date(2027, 1, 8)


def test_schedule_is_deterministic() -> None:
    def snapshot() -> list[tuple]:
        return [(f.flight_id, f.departs_at, f.fare_inr) for f in generate_schedule(DAY, 2)]

    assert snapshot() == snapshot()


def test_every_route_has_one_flight_per_airline_per_day() -> None:
    flights = generate_schedule(DAY, 3)
    routes = len(AIRPORTS) * (len(AIRPORTS) - 1)

    assert len(flights) == routes * len(AIRLINES) * 3
    assert len({f.flight_id for f in flights}) == len(flights)


def test_a_flight_number_departs_at_the_same_time_every_day() -> None:
    tp105 = [f for f in generate_schedule(DAY, 3) if f.flight_no == "TP105"]

    assert [f.flight_id for f in tp105] == ["TP105-20270108", "TP105-20270109", "TP105-20270110"]
    assert {(f.origin, f.destination) for f in tp105} == {("BLR", "GOI")}
    assert len({f.departs_at.time() for f in tp105}) == 1


def test_flight_times_and_fares_are_plausible() -> None:
    for flight in generate_schedule(DAY, 1):
        assert timedelta(minutes=45) <= flight.arrives_at - flight.departs_at <= timedelta(hours=4)
        assert 1500 <= flight.fare_inr <= 20000
        assert flight.fare_inr % 50 == 0


def test_a320_has_180_seats_with_window_middle_and_aisle() -> None:
    assert len(SEAT_NUMBERS) == 180
    assert (SEAT_NUMBERS[0], SEAT_NUMBERS[-1]) == ("1A", "30F")
    assert [seat_type(s) for s in ["14A", "14B", "14C", "14D", "14E", "14F"]] == [
        "window",
        "middle",
        "aisle",
        "aisle",
        "middle",
        "window",
    ]
