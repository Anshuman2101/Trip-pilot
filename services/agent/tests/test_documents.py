from trippilot_agent.fare_rules.documents import load_chunks
from trippilot_agent.fare_rules.keywords import BM25, keywords, terms


def test_every_section_becomes_one_chunk_with_a_unique_id() -> None:
    chunks = load_chunks()

    assert len(chunks) > 40
    assert len({chunk.chunk_id for chunk in chunks}) == len(chunks)
    assert all(chunk.text and chunk.section for chunk in chunks)


def test_a_chunk_carries_its_airline_fare_and_section_into_the_searchable_text() -> None:
    chunk = next(c for c in load_chunks() if c.chunk_id == "monsoon-air-saver#baggage-allowance")

    assert (chunk.airline, chunk.fare) == ("Monsoon Air", "Saver")
    assert chunk.search_text.startswith("Monsoon Air Saver fare. Baggage allowance. ")
    assert chunk.citation == "Monsoon Air Saver fare > Baggage allowance"


def test_general_rules_apply_to_all_airlines_and_fares() -> None:
    chunk = next(c for c in load_chunks() if c.chunk_id == "baggage#liquids")

    assert (chunk.airline, chunk.fare) == ("All", "All")
    assert chunk.search_text.startswith("All airlines and fares. Liquids. ")


def test_keywords_drop_stopwords_and_terms_are_stems() -> None:
    assert keywords("Can I get a refund on my ticket?") == ["get", "refund", "ticket"]
    assert terms("refundable refunds refunded") == ["refund", "refund", "refund"]


def test_bm25_prefers_the_rarer_matching_word() -> None:
    documents = [terms("cabin bag rules"), terms("cabin crew"), terms("refund rules for the cabin")]

    scores = BM25(documents).scores(terms("refund"))

    assert scores.argmax() == 2
    assert scores[0] == scores[1] == 0
