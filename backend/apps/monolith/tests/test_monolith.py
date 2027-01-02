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
        "services": ["booking", "payment", "ticketing", "agent", "live"],
    }
    assert sorted(p.name for p in tmp_path.glob("*.db")) == [
        "booking.db",
        "payment.db",
        "ticketing.db",
    ]


def test_serves_the_built_web_app_behind_the_api(tmp_path: Path) -> None:
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<title>TripPilot</title>", encoding="utf-8")
    settings = Settings(_env_file=None, local_data_dir=tmp_path / "data", frontend_dist=web)

    with TestClient(create_app(settings)) as client:
        page = client.get("/")
        health = client.get("/health")

    assert "<title>TripPilot</title>" in page.text
    assert health.json()["status"] == "ok"  # an API route, not a file of the web app


def test_refuses_to_start_in_full_mode() -> None:
    with pytest.raises(ValueError, match="only runs in local mode"):
        create_app(Settings(_env_file=None, app_mode=AppMode.FULL))
