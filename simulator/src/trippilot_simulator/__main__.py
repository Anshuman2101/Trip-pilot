"""Run simulated passengers against a running TripPilot.

Usage: python -m trippilot_simulator --bots 20 --duration 60
       python -m trippilot_simulator --route BLR-GOI --days 1   # everyone on one route: contention
"""

import argparse
import asyncio
import contextlib

import httpx2 as httpx

from trippilot_simulator.traffic import (
    IN_PROGRESS,
    POPULAR_ROUTES,
    TrafficConfig,
    TrafficReport,
    run_traffic,
    wait_for_outcomes,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--bots", type=int, default=20)
    parser.add_argument("--duration", type=float, default=30, help="seconds")
    parser.add_argument("--route", help="send every bot to one route, e.g. BLR-GOI")
    parser.add_argument("--days", type=int, default=7, help="travel dates from today on")
    parser.add_argument("--abandon-rate", type=float, default=0.3)
    parser.add_argument("--seed", type=int, help="repeat a run's choices")
    args = parser.parse_args()

    routes = [tuple(args.route.upper().split("-"))] if args.route else POPULAR_ROUTES
    config = TrafficConfig(
        bots=args.bots,
        duration=args.duration,
        routes=routes,
        days=args.days,
        abandon_rate=args.abandon_rate,
        seed=args.seed,
    )
    asyncio.run(_run(args.base_url, config))


async def _run(base_url: str, config: TrafficConfig) -> None:
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as client:
        print(f"{config.bots} bots for {config.duration:.0f} s against {base_url}")
        report = TrafficReport()
        progress = asyncio.create_task(_print_progress(report))
        try:
            await run_traffic(client, config, report)
        finally:
            progress.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await progress
        print(f"done: {report.line()}")
        statuses, double_booked = await wait_for_outcomes(client, report.booking_ids)
        in_progress = sum(statuses[status] for status in IN_PROGRESS)
        print(
            f"bookings: CONFIRMED {statuses['CONFIRMED']} | CANCELLED {statuses['CANCELLED']}"
            f" | in progress {in_progress}"
        )
        print(f"double-booked seats: {len(double_booked)}")
        for problem in double_booked:
            print(f"  {problem}")


async def _print_progress(report: TrafficReport) -> None:
    while True:
        await asyncio.sleep(5)
        print(f"  ... {report.line()}")


if __name__ == "__main__":
    main()
