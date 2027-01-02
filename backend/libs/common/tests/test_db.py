import asyncio
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Column, Integer, MetaData, Table, select, text

from trippilot_common.db import UTCDateTime, create_engine, read_only


async def test_a_long_read_on_sqlite_does_not_block_writers(tmp_path: Path) -> None:
    # Found under load: every read took the write lock, so status polling starved the saga.
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as connection:
        await connection.execute(text("CREATE TABLE counter (n INTEGER)"))
        await connection.execute(text("INSERT INTO counter VALUES (0)"))

    async with read_only(engine).begin() as reader:
        assert (await reader.execute(text("SELECT n FROM counter"))).scalar_one() == 0

        async def write() -> None:
            async with engine.begin() as writer:
                await writer.execute(text("UPDATE counter SET n = 1"))

        await asyncio.wait_for(write(), timeout=2)
        # The reader keeps its snapshot until it finishes.
        assert (await reader.execute(text("SELECT n FROM counter"))).scalar_one() == 0

    async with read_only(engine).connect() as connection:
        assert (await connection.execute(text("SELECT n FROM counter"))).scalar_one() == 1
    await engine.dispose()


async def test_concurrent_read_then_write_transactions_on_sqlite_neither_fail_nor_lose_updates(
    tmp_path: Path,
) -> None:
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as connection:
        await connection.execute(text("CREATE TABLE counter (n INTEGER)"))
        await connection.execute(text("INSERT INTO counter VALUES (0)"))

    async def increment() -> None:
        async with engine.begin() as connection:
            n = (await connection.execute(text("SELECT n FROM counter"))).scalar_one()
            await asyncio.sleep(0.01)
            await connection.execute(text("UPDATE counter SET n = :n"), {"n": n + 1})

    await asyncio.gather(*(increment() for _ in range(5)))

    async with engine.connect() as connection:
        assert (await connection.execute(text("SELECT n FROM counter"))).scalar_one() == 5
    await engine.dispose()


async def test_timestamps_come_back_in_utc_on_sqlite(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    table = Table(
        "events", MetaData(), Column("id", Integer, primary_key=True), Column("at", UTCDateTime)
    )
    stamp = datetime(2027, 1, 8, 9, 30, tzinfo=UTC)
    async with engine.begin() as connection:
        await connection.run_sync(table.metadata.create_all)
        await connection.execute(table.insert().values(id=1, at=stamp))

    async with engine.connect() as connection:
        assert (await connection.execute(select(table.c.at))).scalar_one() == stamp
    await engine.dispose()
