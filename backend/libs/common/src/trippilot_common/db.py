"""Database port: one SQLAlchemy async engine for SQLite (local mode) or PostgreSQL (full mode)."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, event
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.types import TypeDecorator


def create_engine(url: str) -> AsyncEngine:
    if not url.startswith("sqlite"):
        return create_async_engine(url, pool_pre_ping=True)

    # Wait up to 30 s for the write lock instead of failing at once with "database is locked".
    engine = create_async_engine(url, connect_args={"timeout": 30})

    @event.listens_for(engine.sync_engine, "connect")
    def _on_connect(dbapi_connection: Any, _: Any) -> None:
        dbapi_connection.isolation_level = None  # we emit BEGIN ourselves, see below
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        # Write-ahead log: readers see a snapshot and never wait for the writer, or it for them.
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA synchronous = NORMAL")
        cursor.close()

    @event.listens_for(engine.sync_engine, "begin")
    def _on_begin(connection: Any) -> None:
        if connection.get_execution_options().get(_READ_ONLY):
            connection.exec_driver_sql("BEGIN")
        else:
            # Writers take the write lock up front. With a plain BEGIN, two transactions that read
            # and then write deadlock, and SQLite fails one of them at once with SQLITE_BUSY.
            connection.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


_READ_ONLY = "trippilot_read_only"


def read_only(engine: AsyncEngine) -> AsyncEngine:
    """The same engine for transactions that only read: on SQLite they don't take the write lock."""
    return engine.execution_options(**{_READ_ONLY: True})


class UTCDateTime(TypeDecorator[datetime]):
    """Timezone-aware UTC timestamps on every database (SQLite drops the timezone on read)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value
