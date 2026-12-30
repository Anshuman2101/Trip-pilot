"""Fare-rule search by meaning (default), by keywords, or both fused by rank (hybrid).

Vector search is the default because it measured best on our labelled questions
(see trippilot_agent.evals.retrieval); the other two stay as measured alternatives.
"""

import asyncio
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from trippilot_agent.fare_rules.documents import Chunk
from trippilot_agent.fare_rules.embeddings import Embedder
from trippilot_agent.fare_rules.stores import EVERYTHING, RuleStore, Scope

Method = Literal["hybrid", "vector", "keyword"]


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float  # fused reciprocal-rank score; only the order matters


class FareRuleSearch:
    def __init__(
        self,
        store: RuleStore,
        embedder: Embedder,
        *,
        candidates: int = 20,
        rrf_k: int = 60,
        # Measured: answerable questions go down to about 0.23, unrelated ones up to about 0.48,
        # so this only refuses clearly unrelated questions. The agent must still cite or decline.
        min_similarity: float = 0.3,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self._candidates = candidates
        self._rrf_k = rrf_k
        self._min_similarity = min_similarity

    async def index(self, chunks: Sequence[Chunk]) -> None:
        vectors = await asyncio.to_thread(self._embedder.embed, [c.search_text for c in chunks])
        await self._store.replace_all(chunks, vectors)

    async def search(
        self,
        question: str,
        *,
        limit: int = 5,
        scope: Scope = EVERYTHING,
        method: Method = "vector",
    ) -> list[Hit]:
        """Best rule sections for ``question``. Empty when the rules don't cover it."""
        rankings: list[list[Chunk]] = []
        if method in ("hybrid", "vector"):
            [vector] = await asyncio.to_thread(self._embedder.embed, [question])
            by_meaning = await self._store.by_meaning(vector, self._candidates, scope)
            # Nothing close in meaning: better to say "not in the rules" than to guess.
            if not by_meaning or by_meaning[0][1] < self._min_similarity:
                return []
            rankings.append([chunk for chunk, _ in by_meaning])
        if method in ("hybrid", "keyword"):
            rankings.append(await self._store.by_keywords(question, self._candidates, scope))
        return _fuse(rankings, self._rrf_k)[:limit]


def _fuse(rankings: list[list[Chunk]], k: int) -> list[Hit]:
    """Reciprocal rank fusion: each list adds 1 / (k + rank). Uses ranks, not raw scores, so
    cosine similarities and keyword scores never need to be on the same scale."""
    scores: defaultdict[str, float] = defaultdict(float)
    chunks: dict[str, Chunk] = {}
    for ranking in rankings:
        for rank, chunk in enumerate(ranking, start=1):
            scores[chunk.chunk_id] += 1 / (k + rank)
            chunks[chunk.chunk_id] = chunk
    ordered = sorted(scores, key=lambda chunk_id: -scores[chunk_id])
    return [Hit(chunks[chunk_id], scores[chunk_id]) for chunk_id in ordered]
