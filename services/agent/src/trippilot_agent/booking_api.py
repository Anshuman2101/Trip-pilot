"""The booking service's public HTTP API, as the agent's tools and approvals use it."""

from datetime import date
from typing import Any
from urllib.parse import quote

import httpx2 as httpx


class BookingApiError(Exception):
    """The booking service refused a request; ``detail`` is its own explanation."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class BookingApi:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._http = client

    async def search_flights(
        self, origin: str, destination: str, day: date
    ) -> list[dict[str, Any]]:
        params = {"origin": origin, "destination": destination, "date": day.isoformat()}
        return await self._call("GET", "/flights", params=params)

    async def get_flight(self, flight_id: str) -> dict[str, Any]:
        return await self._call("GET", f"/flights/{_segment(flight_id)}")

    async def seat_map(self, flight_id: str) -> list[dict[str, Any]]:
        return (await self._call("GET", f"/flights/{_segment(flight_id)}/seats"))["seats"]

    async def hold_seats(
        self, flight_id: str, seats: list[str], idempotency_key: str
    ) -> dict[str, Any]:
        return await self._call(
            "POST",
            "/holds",
            json={"flight_id": flight_id, "seats": seats},
            headers={"Idempotency-Key": idempotency_key},
        )

    async def get_hold(self, hold_id: str) -> dict[str, Any]:
        return await self._call("GET", f"/holds/{_segment(hold_id)}")

    async def release_hold(self, hold_id: str) -> None:
        await self._call("DELETE", f"/holds/{_segment(hold_id)}")

    async def create_booking(
        self, hold_id: str, passenger_name: str, payment_token: str, idempotency_key: str
    ) -> dict[str, Any]:
        body = {
            "hold_id": hold_id,
            "passenger_name": passenger_name,
            "payment_token": payment_token,
        }
        return await self._call(
            "POST", "/bookings", json=body, headers={"Idempotency-Key": idempotency_key}
        )

    async def get_booking(self, booking_id: str) -> dict[str, Any]:
        return await self._call("GET", f"/bookings/{_segment(booking_id)}")

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self._http.request(method, path, **kwargs)
        if response.is_error:
            raise BookingApiError(response.status_code, _detail(response))
        return response.json() if response.content else None


def _segment(value: str) -> str:
    # Ids can come from the model: encoded, "../bookings/x" can't reach another endpoint.
    return quote(value, safe="")


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail", response.text)
    except (ValueError, AttributeError):
        detail = response.text
    return detail if isinstance(detail, str) else str(detail)
