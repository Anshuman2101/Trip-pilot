import httpx2 as httpx
from fastapi import FastAPI

from trippilot_agent.fare_rules.embeddings import HashingEmbedder
from trippilot_agent.fare_rules.stores import InMemoryRuleStore
from trippilot_agent.module import AgentModule
from trippilot_common.adapters.memory_bus import InMemoryEventBus


async def make_client() -> httpx.AsyncClient:
    module = AgentModule(InMemoryRuleStore(), HashingEmbedder())
    app = FastAPI()
    module.register(app, InMemoryEventBus())
    await module.start()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_search_returns_cited_rule_sections() -> None:
    async with await make_client() as client:
        response = await client.get(
            "/fare-rules/search",
            params={
                "q": "Monsoon Air Saver baggage allowance checked bag",
                "airline": "Monsoon Air",
            },
        )

    body = response.json()
    assert response.status_code == 200
    assert body["found"] is True
    top = body["results"][0]
    assert top["chunk_id"] == "monsoon-air-saver#baggage-allowance"
    assert top["citation"] == "Monsoon Air Saver fare > Baggage allowance"
    assert "15 kg" in top["text"]


async def test_an_uncovered_question_is_reported_as_not_found() -> None:
    async with await make_client() as client:
        body = (await client.get("/fare-rules/search", params={"q": "zebra xylophone"})).json()

    assert (body["found"], body["results"]) == (False, [])


async def test_rejects_unreasonable_input() -> None:
    async with await make_client() as client:
        assert (await client.get("/fare-rules/search", params={"q": "a"})).status_code == 422
        too_many = {"q": "baggage", "limit": 50}
        assert (await client.get("/fare-rules/search", params=too_many)).status_code == 422
