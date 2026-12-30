"""Where chunks and their vectors live. Local mode: in memory. Full mode: PostgreSQL + pgvector.

Both answer the same two questions: nearest chunks by meaning, and best chunks by keywords.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np
from pgvector.sqlalchemy import VECTOR
from sqlalchemy import Computed, Index, String, Text, delete, func, select, text
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from trippilot_agent.fare_rules.documents import ALL, Chunk
from trippilot_agent.fare_rules.embeddings import DIMENSIONS
from trippilot_agent.fare_rules.keywords import BM25, keywords, terms


@dataclass(frozen=True)
class Scope:
    """Optional filters: rules for this airline and fare, plus the rules that apply to all."""

    airline: str | None = None
    fare: str | None = None

    def allows(self, chunk: Chunk) -> bool:
        return (self.airline is None or chunk.airline in (self.airline, ALL)) and (
            self.fare is None or chunk.fare in (self.fare, ALL)
        )


EVERYTHING = Scope()


class RuleStore(Protocol):
    async def prepare(self) -> None:
        """Create whatever storage is needed (tables, extensions)."""
        ...

    async def replace_all(self, chunks: Sequence[Chunk], vectors: np.ndarray) -> None: ...

    async def by_meaning(
        self, vector: np.ndarray, limit: int, scope: Scope
    ) -> list[tuple[Chunk, float]]:
        """Nearest chunks first, with their cosine similarity (1 = same meaning)."""
        ...

    async def by_keywords(self, query: str, limit: int, scope: Scope) -> list[Chunk]:
        """Chunks containing the query's words, best match first."""
        ...


class InMemoryRuleStore:
    """Local mode: cosine similarity with NumPy and BM25 keyword scoring."""

    def __init__(self) -> None:
        self._chunks: list[Chunk] = []
        self._vectors = np.zeros((0, DIMENSIONS), dtype=np.float32)
        self._bm25 = BM25([])

    async def prepare(self) -> None:
        pass

    async def replace_all(self, chunks: Sequence[Chunk], vectors: np.ndarray) -> None:
        self._chunks, self._vectors = list(chunks), vectors
        self._bm25 = BM25([terms(chunk.search_text) for chunk in chunks])

    async def by_meaning(
        self, vector: np.ndarray, limit: int, scope: Scope
    ) -> list[tuple[Chunk, float]]:
        similarities = self._vectors @ vector
        ranked = [(self._chunks[i], float(similarities[i])) for i in np.argsort(-similarities)]
        return [(chunk, score) for chunk, score in ranked if scope.allows(chunk)][:limit]

    async def by_keywords(self, query: str, limit: int, scope: Scope) -> list[Chunk]:
        scores = self._bm25.scores(terms(query))
        ranked = [self._chunks[i] for i in np.argsort(-scores) if scores[i] > 0]
        return [chunk for chunk in ranked if scope.allows(chunk)][:limit]


class Base(DeclarativeBase):
    pass


class RuleChunkRow(Base):
    __tablename__ = "fare_rule_chunks"
    __table_args__ = (
        # Approximate nearest-neighbour index for cosine distance.
        Index(
            "ix_fare_rule_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_fare_rule_chunks_search", "search_vector", postgresql_using="gin"),
    )

    chunk_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    airline: Mapped[str] = mapped_column(String(40))
    fare: Mapped[str] = mapped_column(String(20))
    document: Mapped[str] = mapped_column(String(200))
    section: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text)
    search_text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[Any] = mapped_column(VECTOR(DIMENSIONS))
    # Kept in step with search_text by PostgreSQL itself, with English stemming.
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', search_text)", persisted=True)
    )

    def to_chunk(self) -> Chunk:
        return Chunk(
            chunk_id=self.chunk_id,
            airline=self.airline,
            fare=self.fare,
            document=self.document,
            section=self.section,
            text=self.text,
        )


class PgVectorRuleStore:
    """Full mode: vectors in pgvector (HNSW index) and keywords in PostgreSQL full-text search."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def prepare(self) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await connection.run_sync(Base.metadata.create_all)

    async def replace_all(self, chunks: Sequence[Chunk], vectors: np.ndarray) -> None:
        async with self._sessions.begin() as session:
            await session.execute(delete(RuleChunkRow))
            session.add_all(
                RuleChunkRow(
                    chunk_id=chunk.chunk_id,
                    airline=chunk.airline,
                    fare=chunk.fare,
                    document=chunk.document,
                    section=chunk.section,
                    text=chunk.text,
                    search_text=chunk.search_text,
                    embedding=vector.tolist(),
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            )

    async def by_meaning(
        self, vector: np.ndarray, limit: int, scope: Scope
    ) -> list[tuple[Chunk, float]]:
        distance = RuleChunkRow.embedding.cosine_distance(vector.tolist())
        query = (
            select(RuleChunkRow, distance)
            .where(*_scope_filter(scope))
            .order_by(distance)
            .limit(limit)
        )
        async with self._sessions() as session:
            rows = (await session.execute(query)).all()
        return [(row.to_chunk(), 1 - float(row_distance)) for row, row_distance in rows]

    async def by_keywords(self, query: str, limit: int, scope: Scope) -> list[Chunk]:
        words = keywords(query)
        if not words:
            return []
        # Any of the words may match (OR); PostgreSQL stems them the same way as the documents.
        tsquery = func.to_tsquery("english", " | ".join(words))
        statement = (
            select(RuleChunkRow)
            .where(RuleChunkRow.search_vector.op("@@")(tsquery), *_scope_filter(scope))
            .order_by(func.ts_rank_cd(RuleChunkRow.search_vector, tsquery).desc())
            .limit(limit)
        )
        async with self._sessions() as session:
            rows = (await session.scalars(statement)).all()
        return [row.to_chunk() for row in rows]


def _scope_filter(scope: Scope) -> list[Any]:
    conditions = []
    if scope.airline is not None:
        conditions.append(RuleChunkRow.airline.in_([scope.airline, ALL]))
    if scope.fare is not None:
        conditions.append(RuleChunkRow.fare.in_([scope.fare, ALL]))
    return conditions
