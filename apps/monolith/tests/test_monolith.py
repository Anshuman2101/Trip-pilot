from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from trippilot_common.config import AppMode, Settings
from trippilot_monolith.main import create_app


def test_runs_every_service_with_one_sqlite_file_each(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, local_data_dir=tmp_path)

    with TestClient(create_app(settings)) as client:
        health = client.get("/health").json()

    assert health == {
        "status": "ok",
        "mode": "local",
        "services": ["booking", "payment", "ticketing", "agent"],
    }
    assert sorted(p.name for p in tmp_path.glob("*.db")) == [
        "booking.db",
        "payment.db",
        "ticketing.db",
    ]


def test_refuses_to_start_in_full_mode() -> None:
    with pytest.raises(ValueError, match="only runs in local mode"):
        create_app(Settings(_env_file=None, app_mode=AppMode.FULL))
