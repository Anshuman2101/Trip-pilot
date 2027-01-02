from fastapi import FastAPI
from fastapi.testclient import TestClient

from trippilot_common.adapters.memory_bus import InMemoryEventBus
from trippilot_common.app import build_app
from trippilot_common.config import AppMode
from trippilot_common.events import EventBus


class FakeModule:
    def __init__(self, name: str, calls: list[str]) -> None:
        self.name = name
        self.calls = calls
        self.bus: EventBus | None = None

    def register(self, app: FastAPI, bus: EventBus) -> None:
        self.bus = bus

    async def start(self) -> None:
        self.calls.append(f"start {self.name}")

    async def stop(self) -> None:
        self.calls.append(f"stop {self.name}")


def test_modules_share_one_bus_and_are_started_and_stopped() -> None:
    calls: list[str] = []
    booking, payment = FakeModule("booking", calls), FakeModule("payment", calls)

    async def close_database() -> None:
        calls.append("close database")

    app = build_app(
        "test", AppMode.LOCAL, InMemoryEventBus(), [booking, payment], on_shutdown=[close_database]
    )
    with TestClient(app) as client:
        health = client.get("/health").json()

    assert health == {"status": "ok", "mode": "local", "services": ["booking", "payment"]}
    assert booking.bus is not None
    assert booking.bus is payment.bus
    assert calls == [
        "start booking",
        "start payment",
        "stop booking",
        "stop payment",
        "close database",
    ]
