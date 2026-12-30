"""Retrieval evaluation: does the right rule section come back for each labelled question?

Two kinds of question: everyday wording ("money back") and exact terms ("MEDIF", "100 Wh"),
plus questions the rules don't cover, which should get "not in the rules".

Run: python -m trippilot_agent.evals.retrieval
"""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

from trippilot_agent.fare_rules.documents import load_chunks
from trippilot_agent.fare_rules.embeddings import MiniLMEmbedder
from trippilot_agent.fare_rules.search import FareRuleSearch, Method
from trippilot_agent.fare_rules.stores import InMemoryRuleStore

QUESTIONS_FILE = Path(__file__).parent / "retrieval_questions.json"
METHODS: tuple[Method, ...] = ("keyword", "vector", "hybrid")


@dataclass(frozen=True)
class Labelled:
    question: str
    expected: frozenset[str]


@dataclass(frozen=True)
class Questions:
    everyday: list[Labelled]
    exact_terms: list[Labelled]
    outside: list[str]


@dataclass(frozen=True)
class SubsetScore:
    hit_at_1: float  # share of questions whose right section came first
    hit_at_5: float  # ... came in the top 5
    mrr: float  # mean of 1 / rank of the right section (0 when missing)
    refused: int  # answered "not in the rules" although they are


@dataclass(frozen=True)
class Score:
    method: Method
    everyday: SubsetScore
    exact_terms: SubsetScore
    overall: SubsetScore
    outside_refused: int  # questions outside the rules that got "not in the rules"


def load_questions() -> Questions:
    data = json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))

    def labelled(items: list[dict]) -> list[Labelled]:
        return [Labelled(item["question"], frozenset(item["expected"])) for item in items]

    return Questions(
        labelled(data["answerable"]), labelled(data["exact_terms"]), data["not_in_the_rules"]
    )


async def evaluate(search: FareRuleSearch, method: Method) -> Score:
    questions = load_questions()
    everyday = await _score(search, method, questions.everyday)
    exact_terms = await _score(search, method, questions.exact_terms)
    overall = await _score(search, method, questions.everyday + questions.exact_terms)
    refused = sum([not await search.search(q, method=method) for q in questions.outside])
    return Score(method, everyday, exact_terms, overall, refused)


async def _score(search: FareRuleSearch, method: Method, subset: list[Labelled]) -> SubsetScore:
    ranks: list[int | None] = []
    refused = 0
    for labelled in subset:
        ids = [hit.chunk.chunk_id for hit in await search.search(labelled.question, method=method)]
        refused += not ids
        ranks.append(next((n for n, i in enumerate(ids, 1) if i in labelled.expected), None))
    return SubsetScore(
        hit_at_1=sum(rank == 1 for rank in ranks) / len(subset),
        hit_at_5=sum(rank is not None for rank in ranks) / len(subset),
        mrr=sum(1 / rank for rank in ranks if rank) / len(subset),
        refused=refused,
    )


def report(scores: list[Score]) -> str:
    questions = load_questions()
    lines = [
        f"{len(questions.everyday)} everyday questions, {len(questions.exact_terms)} exact-term "
        f"questions, {len(questions.outside)} questions outside the rules",
        "",
        "| Method | Everyday hit@1 / @5 | Exact terms hit@1 / @5 | All hit@1 / @5 | All MRR "
        "| Wrongly refused | Outside refused |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in scores:
        lines.append(
            f"| {s.method} | {s.everyday.hit_at_1:.0%} / {s.everyday.hit_at_5:.0%} "
            f"| {s.exact_terms.hit_at_1:.0%} / {s.exact_terms.hit_at_5:.0%} "
            f"| {s.overall.hit_at_1:.0%} / {s.overall.hit_at_5:.0%} | {s.overall.mrr:.2f} "
            f"| {s.overall.refused} | {s.outside_refused}/{len(questions.outside)} |"
        )
    return "\n".join(lines)


async def _main() -> None:
    search = FareRuleSearch(InMemoryRuleStore(), MiniLMEmbedder(Path("models")))
    await search.index(load_chunks())
    print(report([await evaluate(search, method) for method in METHODS]))


if __name__ == "__main__":
    asyncio.run(_main())
