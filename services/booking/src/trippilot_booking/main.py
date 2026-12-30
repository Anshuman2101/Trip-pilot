"""Full mode: the booking service on its own, on PostgreSQL, Redis and Kafka.

Run with: uvicorn trippilot_booking.main:create_app --factory --port 8001
"""

from fastapi import FastAPI
from redis.asyncio import Redis

from trippilot_booking.module import BookingModule
from trippilot_common.adapters.kafka_bus import KafkaEventBus
from trippilot_common.app import build_app
from trippilot_common.config import Settings
from trippilot_common.db import create_engine


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = create_engine(settings.require_database_url())
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    bus = KafkaEventBus(settings.kafka_bootstrap_servers, topic_prefix=settings.kafka_topic_prefix)
    return build_app(
        "TripPilot booking",
        settings.app_mode,
        bus,
        [BookingModule(engine, redis)],
        on_shutdown=[redis.aclose, engine.dispose],
    )
