from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from trippilot_common.config import AppMode, Settings
from trippilot_common.events import EventBus
from trippilot_monolith.main import create_app

LOCAL = Settings(_env_file=None, app_mode=AppMode.LOCAL)


class FakeModule:
    def __init__(self, name: str) -> None:
        self.name = name
        self.bus: EventBus | None = None

    def register(self, app: FastAPI, bus: EventBus) -> None:
        self.bus = bus

    async def start(self) -> None:
        pass


def test_health_reports_local_mode() -> None:
    with TestClient(create_app(LOCAL, modules=[])) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "mode": "local", "services": []}


def test_booking_service_runs_on_sqlite_and_in_process_redis(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, database_url=f"sqlite+aiosqlite:///{tmp_path}/t.db")

    with TestClient(create_app(settings)) as client:
        services = client.get("/health").json()["services"]
        flights = client.get(
            "/flights", params={"origin": "BLR", "destination": "GOI", "date": date.today()}
        ).json()

    assert services == ["booking"]
    assert len(flights) == 2


def test_all_modules_share_one_event_bus() -> None:
    booking, payment = FakeModule("booking"), FakeModule("payment")

    with TestClient(create_app(LOCAL, modules=[booking, payment])) as client:
        services = client.get("/health").json()["services"]

    assert services == ["booking", "payment"]
    assert booking.bus is not None
    assert booking.bus is payment.bus


def test_refuses_to_start_in_full_mode() -> None:
    with pytest.raises(ValueError, match="only runs in local mode"):
        create_app(Settings(_env_file=None, app_mode=AppMode.FULL))
