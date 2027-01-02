"""Retrieval quality with the real embedding model, on the labelled questions.

These thresholds are the measured results (see docs/decisions/0008); a drop fails the build.
"""

from trippilot_agent.evals.retrieval import evaluate, load_questions
from trippilot_agent.fare_rules.documents import load_chunks
from trippilot_agent.fare_rules.embeddings import MiniLMEmbedder
from trippilot_agent.fare_rules.search import FareRuleSearch
from trippilot_agent.fare_rules.stores import RuleStore


async def test_retrieval_quality_on_labelled_questions(
    store: RuleStore, minilm: MiniLMEmbedder
) -> None:
    search = FareRuleSearch(store, minilm)
    await search.index(load_chunks())

    keyword = await evaluate(search, "keyword")
    vector = await evaluate(search, "vector")
    hybrid = await evaluate(search, "hybrid")

    # The default, vector search: the right section first almost always, in the top 5 always.
    assert vector.overall.hit_at_1 >= 0.9
    assert vector.overall.hit_at_5 == 1.0
    assert vector.overall.refused == 0
    # Clearly unrelated questions are answered with "not in the rules".
    assert vector.outside_refused >= 2
    # The measured comparison that made vector search the default.
    assert hybrid.overall.hit_at_5 == 1.0
    assert keyword.overall.hit_at_1 < hybrid.overall.hit_at_1 <= vector.overall.hit_at_1
    assert keyword.exact_terms.hit_at_1 >= 0.9


def test_the_labelled_questions_point_at_sections_that_exist() -> None:
    chunk_ids = {chunk.chunk_id for chunk in load_chunks()}
    questions = load_questions()

    for labelled in questions.everyday + questions.exact_terms:
        assert labelled.expected <= chunk_ids, labelled.question
