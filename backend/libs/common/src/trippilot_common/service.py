"""Contract each service implements so it can run inside the local-mode monolith or on its own."""

from typing import Protocol

from fastapi import FastAPI

from trippilot_common.events import EventBus


class ServiceModule(Protocol):
    name: str

    def register(self, app: FastAPI, bus: EventBus) -> None:
        """Add this service's HTTP routes to ``app`` and its event handlers to ``bus``."""
        ...

    async def start(self) -> None:
        """Prepare storage (tables, seed data) and start background work."""
        ...

    async def stop(self) -> None:
        """Stop background work."""
        ...
