"""Full mode: the payment service on its own, on PostgreSQL and Kafka.

Run with: uvicorn trippilot_payment.main:create_app --factory --port 8002
"""

from fastapi import FastAPI

from trippilot_common.adapters.kafka_bus import KafkaEventBus
from trippilot_common.app import build_app
from trippilot_common.config import Settings
from trippilot_common.db import create_engine
from trippilot_payment.module import PaymentModule


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = create_engine(settings.require_database_url())
    bus = KafkaEventBus(settings.kafka_bootstrap_servers, topic_prefix=settings.kafka_topic_prefix)
    module = PaymentModule(engine, decline_rate=settings.payment_decline_rate)
    return build_app(
        "TripPilot payment", settings.app_mode, bus, [module], on_shutdown=[engine.dispose]
    )
