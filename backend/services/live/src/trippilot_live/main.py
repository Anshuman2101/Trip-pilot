"""Full mode: live updates on their own, listening to Kafka. Stateless: run as many as needed.

Run with: uvicorn trippilot_live.main:create_app --factory --port 8005
"""

from fastapi import FastAPI

from trippilot_common.adapters.kafka_bus import KafkaEventBus
from trippilot_common.app import build_app
from trippilot_common.config import Settings
from trippilot_live.module import LiveModule


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    bus = KafkaEventBus(settings.kafka_bootstrap_servers, topic_prefix=settings.kafka_topic_prefix)
    return build_app("TripPilot live updates", settings.app_mode, bus, [LiveModule()])
