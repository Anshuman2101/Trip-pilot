"""Many simulated passengers at once on the local-mode system: contention, cancellations, and
still no seat held by two live bookings."""

from pathlib import Path

import httpx2 as httpx

from trippilot_common.config import Settings
from trippilot_monolith.main import create_app
from trippilot_simulator.traffic import IN_PROGRESS, TrafficConfig, run_traffic, wait_for_outcomes


async def test_busy_route_with_declined_cards_never_double_books(tmp_path: Path) -> None:
    # Everyone wants the same route and day, so bots fight over the same seats. Declined cards
    # free seats mid-run that are then sold again: where a double-booking bug would show up.
    settings = Settings(_env_file=None, local_data_dir=tmp_path, payment_decline_rate=0.2)
    app = create_app(settings)
    config = TrafficConfig(
        bots=30,
        duration=3,
        routes=[("BLR", "GOI")],
        days=1,
        abandon_rate=0.2,
        think_time=0,
        seed=7,
    )
    transport = httpx.ASGITransport(app=app)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        report = await run_traffic(client, config)
        statuses, double_booked = await wait_for_outcomes(client, report.booking_ids)

    assert report.counts["hold_conflict"] > 0
    assert report.counts["error"] == 0
    assert statuses["CONFIRMED"] > 0
    assert statuses["CANCELLED"] > 0
    assert sum(statuses[status] for status in IN_PROGRESS) == 0
    assert double_booked == []
