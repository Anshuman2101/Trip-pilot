"""Wires the agent service into an app: fare-rule search, the chat agent, the traveller's
confirmation, and TripPilot's read-only MCP server for outside AI clients (at /mcp/)."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from datetime import datetime
from typing import Annotated, Any

import httpx2 as httpx
from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from trippilot_agent.agent import Agent, Reply, Step
from trippilot_agent.approvals import ApprovalError, confirm
from trippilot_agent.booking_api import BookingApi
from trippilot_agent.fare_rules.documents import load_chunks
from trippilot_agent.fare_rules.embeddings import Embedder
from trippilot_agent.fare_rules.search import FareRuleSearch, Method
from trippilot_agent.fare_rules.stores import RuleStore, Scope
from trippilot_agent.llm import ChatModel, LlmError
from trippilot_agent.sessions import Session, Sessions
from trippilot_agent.tools import build_tool_servers
from trippilot_common.events import EventBus

logger = logging.getLogger(__name__)


class AgentModule:
    name = "agent"

    def __init__(
        self,
        store: RuleStore,
        embedder: Embedder,
        *,
        model: ChatModel | None = None,
        booking_url: str | None = None,
    ) -> None:
        """``booking_url`` None means the booking service runs in this same app (local mode)."""
        self._store = store
        self.fare_rules = FareRuleSearch(store, embedder)
        self.model = model
        self._booking_url = booking_url
        self.sessions = Sessions()
        self.chats: set[asyncio.Task[None]] = set()  # streamed chats still running
        self._running = AsyncExitStack()

    def register(self, app: FastAPI, bus: EventBus) -> None:
        if self._booking_url:
            http = httpx.AsyncClient(base_url=self._booking_url, timeout=10)
        else:
            http = httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://booking.local", timeout=10
            )
        self.booking = BookingApi(http)
        self.public_tools, self.agent_tools = build_tool_servers(
            self.booking, self.fare_rules, self.sessions
        )
        self.agent = Agent(self.model, self.agent_tools) if self.model else None
        app.include_router(_fare_rules_router(self.fare_rules))
        app.include_router(_agent_router(self))
        app.mount("/mcp", self.public_tools.streamable_http_app(streamable_http_path="/"))

    async def start(self) -> None:
        await self._store.prepare()
        await self.fare_rules.index(load_chunks())
        # A mounted MCP app's own lifespan never runs, so its session manager is started here.
        await self._running.enter_async_context(self.public_tools.session_manager.run())

    async def stop(self) -> None:
        await asyncio.gather(*self.chats, return_exceptions=True)
        await self._running.aclose()
        await self.booking.aclose()
        if (close := getattr(self.model, "aclose", None)) is not None:
            await close()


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


def _fare_rules_router(fare_rules: FareRuleSearch) -> APIRouter:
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


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=64)
    # Set by the traveller, not read from the chat: the tools refuse anything above it.
    budget_inr: int | None = Field(default=None, ge=1, le=10_000_000)


class ProposalOut(BaseModel):
    proposal_id: str
    flight_id: str
    seats: list[str]
    passenger_name: str
    total_inr: int
    expires_at: datetime


class StepOut(BaseModel):
    tool: str
    arguments: dict[str, Any]
    ok: bool
    result: str


class CitationOut(BaseModel):
    id: str
    citation: str


class UsageOut(BaseModel):
    model_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int


class ChatOut(BaseModel):
    session_id: str
    reply: str
    proposals: list[ProposalOut]  # waiting for the traveller's Confirm
    citations: list[CitationOut]
    steps: list[StepOut]
    usage: UsageOut
    stopped: str | None


class ConfirmIn(BaseModel):
    # From the payment provider's card form. Test tokens: tok_visa, tok_chargeDeclined.
    payment_token: str = Field(default="tok_visa", min_length=1, max_length=100)


def _agent_router(module: AgentModule) -> APIRouter:
    router = APIRouter(tags=["agent"])

    def start_chat(request: ChatIn) -> tuple[Agent, Session]:
        if module.agent is None:
            raise HTTPException(
                503,
                "No language model configured: set LLM_BASE_URL, LLM_MODEL and LLM_API_KEY "
                "(see .env.example).",
            )
        if request.session_id is None:
            session = module.sessions.create()
        elif (session := module.sessions.get(request.session_id)) is None:
            raise HTTPException(404, "Unknown chat session: start a new one without session_id.")
        if request.budget_inr is not None:
            session.budget_inr = request.budget_inr
        return module.agent, session

    @router.post("/agent/chat")
    async def chat(request: ChatIn) -> ChatOut:
        agent, session = start_chat(request)
        try:
            reply = await agent.chat(session, request.message)
        except LlmError as error:
            raise HTTPException(502, f"The language model failed: {error}") from error
        return _chat_out(session.session_id, reply)

    @router.post("/agent/chat/stream", response_class=StreamingResponse)
    async def chat_stream(request: ChatIn) -> StreamingResponse:
        """The same chat, streamed as server-sent events: `session` first, then a `step` after
        each tool call, then `reply` (the same body as /agent/chat) or `error`."""
        agent, session = start_chat(request)
        updates: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()

        async def on_step(step: Step) -> None:
            await updates.put(("step", _step_out(step).model_dump(mode="json")))

        async def run() -> None:
            try:
                reply = await agent.chat(session, request.message, on_step=on_step)
                out = _chat_out(session.session_id, reply)
                await updates.put(("reply", out.model_dump(mode="json")))
            except LlmError as error:
                detail = f"The language model failed: {error}"
                await updates.put(("error", {"status": 502, "detail": detail}))
            except Exception:
                logger.exception("chat failed")
                await updates.put(("error", {"status": 500, "detail": "The assistant failed."}))

        # Not tied to the response: if the browser leaves, the chat still finishes and is kept.
        task = asyncio.create_task(run())
        module.chats.add(task)
        task.add_done_callback(module.chats.discard)

        async def events() -> AsyncIterator[str]:
            yield _sse("session", {"session_id": session.session_id})
            while True:
                name, data = await updates.get()
                yield _sse(name, data)
                if name != "step":
                    return

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/agent/proposals/{proposal_id}/confirm", status_code=201)
    async def confirm_proposal(proposal_id: str, request: ConfirmIn) -> dict[str, Any]:
        """The traveller's Confirm button: books exactly the proposed seats at that price."""
        try:
            return await confirm(
                module.sessions, module.booking, proposal_id, request.payment_token
            )
        except ApprovalError as error:
            raise HTTPException(error.status_code, error.detail) from error

    return router


def _step_out(step: Step) -> StepOut:
    return StepOut(tool=step.tool, arguments=step.arguments, ok=step.ok, result=step.result)


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _chat_out(session_id: str, reply: Reply) -> ChatOut:
    return ChatOut(
        session_id=session_id,
        reply=reply.text,
        proposals=[
            ProposalOut(
                proposal_id=p.proposal_id,
                flight_id=p.flight_id,
                seats=p.seats,
                passenger_name=p.passenger_name,
                total_inr=p.total_inr,
                expires_at=p.expires_at,
            )
            for p in reply.proposals
        ],
        citations=[CitationOut(id=i, citation=c) for i, c in reply.citations],
        steps=[_step_out(s) for s in reply.steps],
        usage=UsageOut(
            model_calls=reply.usage.model_calls,
            tool_calls=reply.usage.tool_calls,
            input_tokens=reply.usage.input_tokens,
            output_tokens=reply.usage.output_tokens,
        ),
        stopped=reply.stopped,
    )
