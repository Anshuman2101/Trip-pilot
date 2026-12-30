"""Domain errors. Each carries the HTTP status the API returns for it."""

from collections.abc import Iterable


class BookingError(Exception):
    status_code = 400


class NotFound(BookingError):
    status_code = 404


class InvalidSeats(BookingError):
    status_code = 422


class SeatsUnavailable(BookingError):
    status_code = 409

    def __init__(self, seats: Iterable[str]) -> None:
        self.seats = sorted(seats)
        super().__init__(f"seats not available: {', '.join(self.seats)}")


class HoldExpired(BookingError):
    status_code = 409


class IdempotencyKeyReused(BookingError):
    status_code = 422

    def __init__(self) -> None:
        super().__init__("Idempotency-Key was already used with a different request")
