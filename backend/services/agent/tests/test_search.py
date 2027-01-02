from trippilot_agent.fare_rules.documents import Chunk, load_chunks
from trippilot_agent.fare_rules.embeddings import HashingEmbedder
from trippilot_agent.fare_rules.search import FareRuleSearch, _fuse
from trippilot_agent.fare_rules.stores import Scope


def ids(hits) -> list[str]:
    return [hit.chunk.chunk_id for hit in hits]


async def test_keyword_search_finds_an_exact_term(fast_search: FareRuleSearch) -> None:
    hits = await fast_search.search("MEDIF form", method="keyword")

    assert ids(hits)[0] == "special-assistance#medical-conditions"


async def test_scope_keeps_one_airline_and_the_rules_for_all(fast_search: FareRuleSearch) -> None:
    scope = Scope(airline="Monsoon Air", fare="Saver")

    for method in ("vector", "keyword", "hybrid"):
        hits = await fast_search.search("cancellation refund fee", scope=scope, method=method)
        assert hits
        assert {hit.chunk.airline for hit in hits} <= {"Monsoon Air", "All"}
        assert {hit.chunk.fare for hit in hits} <= {"Saver", "All"}


async def test_a_weak_best_match_means_not_in_the_rules(store) -> None:
    strict = FareRuleSearch(store, HashingEmbedder(), min_similarity=0.99)
    await strict.index(load_chunks())

    assert await strict.search("baggage allowance") == []
    assert await strict.search("baggage allowance", method="hybrid") == []
    # Keyword-only search can't judge meaning, so it never refuses.
    assert await strict.search("baggage allowance", method="keyword") != []


async def test_indexing_again_replaces_instead_of_duplicating(fast_search: FareRuleSearch) -> None:
    await fast_search.index(load_chunks())

    hits = await fast_search.search("MEDIF form", method="keyword", limit=10)
    assert len(ids(hits)) == len(set(ids(hits)))


def test_rank_fusion_rewards_agreement_between_the_lists() -> None:
    def chunk(chunk_id: str) -> Chunk:
        return Chunk(chunk_id, "All", "All", "doc", "section", "text")

    a, b, c = chunk("a"), chunk("b"), chunk("c")

    fused = _fuse([[a, b], [c, b]], k=60)

    assert [hit.chunk.chunk_id for hit in fused] == ["b", "a", "c"]
