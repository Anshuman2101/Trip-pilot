from enum import StrEnum

from pydantic_settings import BaseSettings, SettingsConfigDict


class AppMode(StrEnum):
    LOCAL = "local"
    FULL = "full"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_mode: AppMode = AppMode.LOCAL
    # Local mode: a SQLite file. Full mode: e.g. postgresql+asyncpg://user:pass@host/trippilot
    database_url: str = "sqlite+aiosqlite:///trippilot.db"
