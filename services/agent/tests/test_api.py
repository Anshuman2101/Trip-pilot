import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2 as httpx
from fastapi import FastAPI

from trippilot_agent.fare_rules.embeddings import HashingEmbedder
from trippilot_agent.fare_rules.stores import InMemoryRuleStore
from trippilot_agent.llm import ChatModel, LlmError, ScriptedModel, say
from trippilot_agent.module import AgentModule
from trippilot_common.adapters.memory_bus import InMemoryEventBus


@asynccontextmanager
async def serve(model: ChatModel | None = None) -> AsyncIterator[httpx.AsyncClient]:
    """The agent service alone (no booking service behind it), started and stopped in this task."""
    module = AgentModule(InMemoryRuleStore(), HashingEmbedder(), model=model)
    app = FastAPI()
    module.register(app, InMemoryEventBus())
    await module.start()
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        await module.stop()


async def test_search_returns_cited_rule_sections() -> None:
    async with serve() as client:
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
    async with serve() as client:
        body = (await client.get("/fare-rules/search", params={"q": "zebra xylophone"})).json()

    assert (body["found"], body["results"]) == (False, [])


async def test_rejects_unreasonable_input() -> None:
    async with serve() as client:
        assert (await client.get("/fare-rules/search", params={"q": "a"})).status_code == 422
        too_many = {"q": "baggage", "limit": 50}
        assert (await client.get("/fare-rules/search", params=too_many)).status_code == 422


async def test_chat_needs_a_configured_model() -> None:
    async with serve() as client:
        response = await client.post("/agent/chat", json={"message": "Hi"})

    assert response.status_code == 503
    assert "LLM_BASE_URL" in response.json()["detail"]


async def test_chat_continues_a_session() -> None:
    model = ScriptedModel([say("Where to?"), say("Goa it is. Which day?")])
    async with serve(model) as client:
        first = (
            await client.post("/agent/chat", json={"message": "Hi", "budget_inr": 9000})
        ).json()
        second = await client.post(
            "/agent/chat", json={"message": "Goa", "session_id": first["session_id"]}
        )
        unknown = await client.post("/agent/chat", json={"message": "Hi", "session_id": "nope"})

    assert (first["reply"], second.json()["reply"]) == ("Where to?", "Goa it is. Which day?")
    assert second.json()["usage"]["model_calls"] == 1
    assert "budget is \u20b99,000" in model.calls[1][0]["content"]  # kept from the first message
    assert unknown.status_code == 404


async def test_a_failing_model_is_a_bad_gateway() -> None:
    def quota_exceeded(_: Any) -> Any:
        raise LlmError("model provider answered 429: quota exceeded")

    async with serve(ScriptedModel([quota_exceeded])) as client:
        response = await client.post("/agent/chat", json={"message": "Hi"})

    assert response.status_code == 502
    assert "quota exceeded" in response.json()["detail"]


async def test_chat_input_is_bounded() -> None:
    async with serve(ScriptedModel([])) as client:
        long = await client.post("/agent/chat", json={"message": "x" * 2001})
        budget = await client.post("/agent/chat", json={"message": "Hi", "budget_inr": 0})

    assert (long.status_code, budget.status_code) == (422, 422)


async def test_confirming_an_unknown_proposal_is_404() -> None:
    async with serve() as client:
        response = await client.post("/agent/proposals/made-up/confirm", json={})

    assert response.status_code == 404


async def test_mcp_clients_on_this_machine_get_the_read_only_tools() -> None:
    async with serve() as client:
        local = {"Host": "localhost:8000", "Accept": "application/json, text/event-stream"}
        started = await client.post("/mcp/", headers=local, json=INITIALIZE)
        session = {**local, "Mcp-Session-Id": started.headers["mcp-session-id"]}
        await client.post("/mcp/", headers=session, json=INITIALIZED)
        tools = await client.post("/mcp/", headers=session, json=LIST_TOOLS)
        # DNS rebinding: a web page on another host making the browser call this server.
        elsewhere = {**local, "Host": "attacker.example"}
        refused = await client.post("/mcp/", headers=elsewhere, json=INITIALIZE)

    assert event(started)["result"]["serverInfo"]["name"] == "TripPilot"
    names = {tool["name"] for tool in event(tools)["result"]["tools"]}
    assert names == {"search_flights", "get_seat_map", "search_fare_rules"}
    assert refused.status_code == 421


INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}


def event(response: httpx.Response) -> dict[str, Any]:
    """The JSON-RPC message in a server-sent-events answer."""
    assert response.status_code == 200, response.text
    data = next(line for line in response.text.splitlines() if line.startswith("data:"))
    return json.loads(data.removeprefix("data:"))
