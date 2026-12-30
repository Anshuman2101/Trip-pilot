"""Wires the agent service into an app. Step 3a: the fare-rule search API."""

from typing import Annotated

from fastapi import APIRouter, FastAPI, Query
from pydantic import BaseModel

from trippilot_agent.fare_rules.documents import load_chunks
from trippilot_agent.fare_rules.embeddings import Embedder
from trippilot_agent.fare_rules.search import FareRuleSearch, Method
from trippilot_agent.fare_rules.stores import RuleStore, Scope
from trippilot_common.events import EventBus


class RuleOut(BaseModel):
    chunk_id: str
    citation: str
    airline: str
    fare: str
    text: str


class SearchOut(BaseModel):
    question: str
    found: bool  # False: the rules don't cover the question; never guess an answer
    results: list[RuleOut]


class AgentModule:
    name = "agent"

    def __init__(self, store: RuleStore, embedder: Embedder) -> None:
        self._store = store
        self.fare_rules = FareRuleSearch(store, embedder)

    def register(self, app: FastAPI, bus: EventBus) -> None:
        app.include_router(_router(self.fare_rules))

    async def start(self) -> None:
        await self._store.prepare()
        await self.fare_rules.index(load_chunks())

    async def stop(self) -> None:
        pass


def _router(fare_rules: FareRuleSearch) -> APIRouter:
    router = APIRouter(tags=["fare rules"])

    @router.get("/fare-rules/search")
    async def search(
        q: Annotated[str, Query(min_length=3, max_length=300)],
        airline: str | None = None,
        fare: str | None = None,
        method: Method = "vector",
        limit: Annotated[int, Query(ge=1, le=10)] = 5,
    ) -> SearchOut:
        hits = await fare_rules.search(
            q, limit=limit, scope=Scope(airline=airline, fare=fare), method=method
        )
        return SearchOut(
            question=q,
            found=bool(hits),
            results=[
                RuleOut(
                    chunk_id=hit.chunk.chunk_id,
                    citation=hit.chunk.citation,
                    airline=hit.chunk.airline,
                    fare=hit.chunk.fare,
                    text=hit.chunk.text,
                )
                for hit in hits
            ],
        )

    return router
