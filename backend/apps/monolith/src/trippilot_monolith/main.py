"""Local mode: every service in this one process, on an in-memory event bus, SQLite and fakeredis.
Also serves the web app, once built (cd frontend && npm run build), at http://127.0.0.1:8000/.

Run with: uvicorn trippilot_monolith.main:create_app --factory --reload
"""

from fakeredis import FakeAsyncRedis, FakeServer
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from trippilot_agent.fare_rules.embeddings import MiniLMEmbedder
from trippilot_agent.fare_rules.stores import InMemoryRuleStore
from trippilot_agent.llm import ChatModel, model_from_settings
from trippilot_agent.module import AgentModule
from trippilot_booking.module import BookingModule
from trippilot_common.adapters.memory_bus import InMemoryEventBus
from trippilot_common.app import build_app
from trippilot_common.config import AppMode, Settings
from trippilot_common.db import create_engine
from trippilot_live.module import LiveModule
from trippilot_payment.module import PaymentModule
from trippilot_ticketing.module import TicketingModule


def create_app(settings: Settings | None = None, *, model: ChatModel | None = None) -> FastAPI:
    """``model`` replaces the language model set by LLM_* (tests pass a scripted one)."""
    settings = settings or Settings()
    if settings.app_mode is not AppMode.LOCAL:
        raise ValueError(
            "The monolith only runs in local mode; in full mode each service runs on its own."
        )

    # One database per service, as in full mode.
    settings.local_data_dir.mkdir(parents=True, exist_ok=True)
    engines = {
        name: create_engine(f"sqlite+aiosqlite:///{(settings.local_data_dir / name).as_posix()}.db")
        for name in ("booking", "payment", "ticketing")
    }
    # In-process Redis: runs the same Lua scripts as real Redis. Holds vanish on restart.
    redis = FakeAsyncRedis(server=FakeServer(), decode_responses=True)
    modules = [
        BookingModule(engines["booking"], redis),
        PaymentModule(engines["payment"], decline_rate=settings.payment_decline_rate),
        TicketingModule(engines["ticketing"], failure_rate=settings.ticketing_failure_rate),
        AgentModule(
            InMemoryRuleStore(),
            MiniLMEmbedder(settings.models_dir),
            model=model or model_from_settings(settings),
        ),
        LiveModule(),
    ]
    app = build_app(
        "TripPilot (local mode)",
        settings.app_mode,
        InMemoryEventBus(),
        modules,
        on_shutdown=[redis.aclose, *(engine.dispose for engine in engines.values())],
    )
    if (settings.frontend_dist / "index.html").is_file():
        # Mounted last, so every API route above takes precedence over the web app's files.
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="web")
    return app
