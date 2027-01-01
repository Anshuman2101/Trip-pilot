"""Full mode: the agent service on its own, with fare rules in PostgreSQL + pgvector, talking to
the booking service over HTTP (BOOKING_URL) and to the language model set by LLM_*.

Run with: uvicorn trippilot_agent.main:create_app --factory --port 8004
"""

from fastapi import FastAPI

from trippilot_agent.fare_rules.embeddings import MiniLMEmbedder
from trippilot_agent.fare_rules.stores import PgVectorRuleStore
from trippilot_agent.llm import model_from_settings
from trippilot_agent.module import AgentModule
from trippilot_common.adapters.memory_bus import InMemoryEventBus
from trippilot_common.app import build_app
from trippilot_common.config import Settings
from trippilot_common.db import create_engine


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = create_engine(settings.require_database_url())
    module = AgentModule(
        PgVectorRuleStore(engine),
        MiniLMEmbedder(settings.models_dir),
        model=model_from_settings(settings),
        booking_url=settings.booking_url,
    )
    # The agent neither publishes nor consumes events yet, so no Kafka connection is needed.
    return build_app(
        "TripPilot agent",
        settings.app_mode,
        InMemoryEventBus(),
        [module],
        on_shutdown=[engine.dispose],
    )
