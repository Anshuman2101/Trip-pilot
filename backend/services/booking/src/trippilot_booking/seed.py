"""Simulated airline world: airports, a daily schedule and the A320 seat layout.

The schedule is deterministic: the same dates always produce the same flights, times and fares.
"""

import math
import random
from datetime import date, datetime, time, timedelta
from itertools import permutations

from trippilot_booking.models import Flight

# IATA code: (latitude, longitude), from public airport data.
AIRPORTS: dict[str, tuple[float, float]] = {
    "BLR": (13.1986, 77.7066),
    "BOM": (19.0887, 72.8679),
    "CCU": (22.6547, 88.4467),
    "COK": (10.1520, 76.4019),
    "DEL": (28.5665, 77.1031),
    "GOI": (15.3808, 73.8314),
    "HYD": (17.2313, 78.4298),
    "MAA": (12.9900, 80.1693),
}
# Fictional airlines.
AIRLINES = {"TP": "TripPilot Air", "MZ": "Monsoon Air"}

AIRCRAFT = "A320"
SEAT_NUMBERS: tuple[str, ...] = tuple(
    f"{row}{letter}" for row in range(1, 31) for letter in "ABCDEF"
)

_CRUISE_KMH = 750
_TAXI_MINUTES = 30


def seat_type(seat_no: str) -> str:
    letter = seat_no[-1]
    if letter in "AF":
        return "window"
    return "aisle" if letter in "CD" else "middle"


def distance_km(origin: str, destination: str) -> float:
    lat1, lon1 = map(math.radians, AIRPORTS[origin])
    lat2, lon2 = map(math.radians, AIRPORTS[destination])
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371 * math.asin(math.sqrt(a))


def generate_schedule(start: date, days: int) -> list[Flight]:
    """One daily flight per airline on every route between the airports."""
    flights = []
    routes = list(permutations(sorted(AIRPORTS), 2))
    for code, airline in AIRLINES.items():
        for n, (origin, destination) in enumerate(routes):
            flight_no = f"{code}{101 + n}"
            # Seeded by flight number, so a flight departs at the same time every day.
            departure_minute = random.Random(flight_no).randrange(6 * 60, 22 * 60, 5)
            km = distance_km(origin, destination)
            duration = timedelta(minutes=round((km / _CRUISE_KMH * 60 + _TAXI_MINUTES) / 5) * 5)
            base_fare = 1500 + 4 * km
            for offset in range(days):
                day = start + timedelta(days=offset)
                departs_at = datetime.combine(day, time()) + timedelta(minutes=departure_minute)
                demand = random.Random(f"{flight_no}-{day}").uniform(0.85, 1.3)
                flights.append(
                    Flight(
                        flight_id=f"{flight_no}-{day:%Y%m%d}",
                        flight_no=flight_no,
                        airline=airline,
                        origin=origin,
                        destination=destination,
                        departs_at=departs_at,
                        arrives_at=departs_at + duration,
                        aircraft=AIRCRAFT,
                        fare_inr=round(base_fare * demand / 50) * 50,
                    )
                )
    return flights
