from enum import StrEnum
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppMode(StrEnum):
    LOCAL = "local"
    FULL = "full"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_mode: AppMode = AppMode.LOCAL
    # Local mode: one SQLite file per service in this folder.
    local_data_dir: Path = Path("data")
    # Downloaded machine-learning models (the embedding model), shared by every mode.
    models_dir: Path = Path("models")
    # The built web app (npm run build in frontend/). Local mode serves it at /, if it exists.
    frontend_dist: Path = Path("../frontend/dist")
    # Full mode: the service's own database, e.g. postgresql+asyncpg://user:password@host/booking
    database_url: str | None = None
    redis_url: str = "redis://localhost:6379/0"
    kafka_bootstrap_servers: str = "localhost:9092"
    # Prepended to every topic and consumer group, to keep test runs apart on one broker.
    kafka_topic_prefix: str = ""
    # Simulated failures, between 0 (never) and 1 (always).
    payment_decline_rate: float = Field(default=0.0, ge=0, le=1)
    ticketing_failure_rate: float = Field(default=0.0, ge=0, le=1)
    # The AI agent's language model: any OpenAI-compatible chat API with tool calling.
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key: SecretStr | None = None
    # Full mode: where the agent reaches the booking service. Local mode calls it in-process.
    booking_url: str = "http://localhost:8001"

    def require_database_url(self) -> str:
        if not self.database_url:
            raise ValueError("DATABASE_URL must be set to run a service on its own (full mode)")
        return self.database_url
