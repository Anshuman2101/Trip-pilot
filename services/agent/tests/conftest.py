import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from trippilot_agent.fare_rules.documents import load_chunks
from trippilot_agent.fare_rules.embeddings import HashingEmbedder, MiniLMEmbedder
from trippilot_agent.fare_rules.search import FareRuleSearch
from trippilot_agent.fare_rules.stores import Base, InMemoryRuleStore, PgVectorRuleStore, RuleStore
from trippilot_common.db import create_engine


@pytest.fixture(params=["memory", pytest.param("pgvector", marks=pytest.mark.integration)])
async def store(request: pytest.FixtureRequest) -> AsyncIterator[RuleStore]:
    """The in-memory store, and PostgreSQL + pgvector when TEST_DATABASE_URL is set (as in CI)."""
    if request.param == "memory":
        yield InMemoryRuleStore()
        return
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("set TEST_DATABASE_URL to run against PostgreSQL with pgvector")
    engine = create_engine(database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
    store = PgVectorRuleStore(engine)
    await store.prepare()
    yield store
    await engine.dispose()


@pytest.fixture
async def fast_search(store: RuleStore) -> FareRuleSearch:
    """Indexed with a model-free embedder: shared words count, meaning doesn't."""
    search = FareRuleSearch(store, HashingEmbedder(), min_similarity=0.1)
    await search.index(load_chunks())
    return search


@pytest.fixture(scope="session")
def minilm() -> MiniLMEmbedder:
    """The real embedding model, downloaded once into models/ (git-ignored, cached in CI)."""
    return MiniLMEmbedder(Path("models"))
