"""Retry policy shared by the EventBus adapters: retry a failing handler, then dead-letter it."""

import asyncio
import logging
from collections.abc import Sequence

from trippilot_common.events import Event, Handler

logger = logging.getLogger(__name__)

# Seconds to wait before the 2nd and the 3rd attempt.
RETRY_DELAYS: tuple[float, ...] = (0.1, 0.5)


def dead_letter_topic(topic: str) -> str:
    return f"{topic}.dead-letter"


async def deliver(event: Event, handler: Handler, retry_delays: Sequence[float]) -> bool:
    """Run ``handler``, retrying on failure. False means every attempt failed."""
    attempts = len(retry_delays) + 1
    for attempt in range(1, attempts + 1):
        try:
            await handler(event)
            return True
        except Exception:
            logger.exception(
                "handler failed on attempt %d/%d (%s %s)",
                attempt,
                attempts,
                event.type,
                event.event_id,
            )
            if attempt < attempts:
                await asyncio.sleep(retry_delays[attempt - 1])
    return False


def at_most_once(handler: Handler) -> Handler:
    """For listeners: a failure is logged and the event dropped, never retried."""

    async def handle(event: Event) -> None:
        try:
            await handler(event)
        except Exception:
            logger.exception("listener failed on %s %s", event.type, event.event_id)

    return handle
