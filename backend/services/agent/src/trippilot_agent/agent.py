"""The agent loop: the model decides what to do next, MCP tools act, and code enforces limits.

Per traveller message, the loop asks the model, runs the tools it calls, feeds back the
results, and repeats until the model answers in words, or a limit stops it. An answer that cites
a fare-rule section this chat never retrieved is blocked.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from mcp import Client, MCPError
from mcp.server import MCPServer
from mcp.types import CallToolResult, Tool

from trippilot_agent.llm import ChatModel, LlmError, Message
from trippilot_agent.sessions import Proposal, Session
from trippilot_agent.tools import AIRPORTS, SESSION_META

MAX_MODEL_CALLS = 8  # model round trips per traveller message
MAX_TOOL_CALLS = 12  # tool calls per traveller message
MAX_TOKENS = 60_000  # input + output tokens per traveller message
MAX_HISTORY = 40  # messages kept from earlier turns
# A section id, such as monsoon-air-saver#cancellation-and-refunds, anywhere in a reply: models
# also write several in one bracket, [a#x, b#y], which must not slip past the guard.
CITATION = re.compile(r"(?<![\w#-])([a-z0-9]+(?:-[a-z0-9]+)*#[a-z0-9]+(?:-[a-z0-9]+)*)(?![\w#-])")
# 14 to 19 digits, grouped or not, not inside a word (hex ids). Ticket numbers have 13.
CARD_NUMBER = re.compile(r"(?<![0-9A-Za-z])\d(?:[ -]?\d){13,18}(?![0-9A-Za-z])")
CARD_CODE = re.compile(r"\b(?:cvv2?|cvc2?|cid|security code)\b\W{0,3}\d{3,4}\b", re.IGNORECASE)
CARD_REMOVED = "[card number removed]"
CODE_REMOVED = "[card code removed]"

SYSTEM_PROMPT = """You are TripPilot's travel assistant. You help travellers find flights, pick \
seats and understand the airlines' fare rules.

Rules:
- Use the tools for every fact about flights, seats, prices and rules. Never invent them.
- For questions about refunds, changes, baggage, seats, special assistance, delays or check-in, \
call search_fare_rules and answer only from the sections it returns. Cite each section you use \
with its id in square brackets, like [monsoon-air-saver#cancellation-and-refunds]. If it finds \
nothing, say that the fare rules don't cover the question.
- You cannot book or pay. To book: hold the seats with hold_seats, then call propose_booking with \
the passenger's name. The traveller then confirms and pays with a button outside this chat.
- Never ask for card details. The traveller enters them in the payment form after pressing \
Confirm; card numbers typed into this chat are removed before you see them.
- Ask for what you need and don't know, such as the passenger's name or the travel date.
- Keep answers short.

Today is {today}. Airports: {airports}.{budget}"""

BLOCKED = (
    "I can't back that answer with a fare-rule section I actually looked up, so I won't guess. "
    "Please ask again, or check the fare rules."
)
STOPPED = "I had to stop before finishing: that took too many steps. Please ask more specifically."


@dataclass
class Step:
    tool: str
    arguments: dict[str, Any]
    ok: bool
    result: str


@dataclass
class Usage:
    model_calls: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class Reply:
    text: str
    steps: list[Step] = field(default_factory=list)
    proposals: list[Proposal] = field(default_factory=list)  # open, waiting for the traveller
    citations: list[tuple[str, str]] = field(default_factory=list)  # (section id, citation)
    usage: Usage = field(default_factory=Usage)
    stopped: str | None = None  # why the reply was cut short or blocked


class Agent:
    def __init__(
        self, model: ChatModel, tools: MCPServer, *, today: Callable[[], date] = date.today
    ) -> None:
        self.model = model
        self._tools = tools
        self._today = today

    async def chat(
        self,
        session: Session,
        message: str,
        *,
        on_step: Callable[[Step], Awaitable[None]] | None = None,
    ) -> Reply:
        """``on_step`` is called after each tool call, to show progress while the model works."""
        async with session.lock:
            session.messages = _trim(session.messages)
            session.messages.append({"role": "user", "content": redact_card_numbers(message)})
            async with Client(self._tools) as mcp:
                try:
                    return await self._loop(session, mcp, on_step)
                except LlmError as error:
                    failure = error
            # Raised out here: inside, the MCP client's task group would wrap it in a group.
            raise failure

    async def _loop(
        self,
        session: Session,
        mcp: Client,
        on_step: Callable[[Step], Awaitable[None]] | None,
    ) -> Reply:
        steps: list[Step] = []
        usage = Usage()
        tools = [_function(tool) for tool in (await mcp.list_tools()).tools]
        while True:
            if usage.model_calls >= MAX_MODEL_CALLS or usage.tool_calls >= MAX_TOOL_CALLS:
                return _stop(session, steps, usage, "step limit")
            if usage.input_tokens + usage.output_tokens >= MAX_TOKENS:
                return _stop(session, steps, usage, "token budget")
            turn = await self.model.complete([self._system(session), *session.messages], tools)
            usage.model_calls += 1
            usage.input_tokens += turn.input_tokens
            usage.output_tokens += turn.output_tokens
            session.messages.append(turn.message)
            if not turn.tool_calls:
                return _finish(session, turn.text or "", steps, usage)
            for call in turn.tool_calls:
                if usage.tool_calls >= MAX_TOOL_CALLS:
                    ok, content = False, "Not run: this message reached its tool-call limit."
                else:
                    usage.tool_calls += 1
                    ok, content = await _run(mcp, call.name, call.arguments, session)
                steps.append(Step(call.name, call.arguments, ok, content[:500]))
                session.messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": content}
                )
                if on_step is not None:
                    await on_step(steps[-1])

    def _system(self, session: Session) -> Message:
        budget = ""
        if session.budget_inr is not None:
            budget = (
                f"\nThe traveller's budget is \u20b9{session.budget_inr:,} in total; "
                "the tools refuse anything above it."
            )
        airports = ", ".join(f"{code} {city}" for code, city in AIRPORTS.items())
        content = SYSTEM_PROMPT.format(today=self._today(), airports=airports, budget=budget)
        return {"role": "system", "content": content}


async def _run(
    mcp: Client, name: str, arguments: dict[str, Any], session: Session
) -> tuple[bool, str]:
    try:
        result = await mcp.call_tool(name, arguments, meta={SESSION_META: session.session_id})
    except MCPError as error:
        return False, f"Error: {error}"
    return not result.is_error, _text(result)


def _finish(session: Session, text: str, steps: list[Step], usage: Usage) -> Reply:
    cited = list(dict.fromkeys(CITATION.findall(text)))
    if unsupported := [c for c in cited if c not in session.retrieved]:
        session.messages[-1] = {"role": "assistant", "content": BLOCKED}
        return Reply(
            BLOCKED,
            steps,
            _open(session),
            [],
            usage,
            f"unsupported citation: {', '.join(unsupported)}",
        )
    return Reply(text, steps, _open(session), [(c, session.retrieved[c]) for c in cited], usage)


def _stop(session: Session, steps: list[Step], usage: Usage, reason: str) -> Reply:
    session.messages.append({"role": "assistant", "content": STOPPED})
    return Reply(STOPPED, steps, _open(session), [], usage, reason)


def _open(session: Session) -> list[Proposal]:
    return [p for p in session.proposals.values() if p.open]


def _function(tool: Tool) -> Message:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": tool.input_schema,
        },
    }


def _text(result: CallToolResult) -> str:
    return "\n".join(part.text for part in result.content if getattr(part, "type", "") == "text")


def redact_card_numbers(text: str) -> str:
    """Card numbers and security codes never reach the model provider, nor the stored chat."""
    text = CARD_NUMBER.sub(lambda m: CARD_REMOVED if _luhn(m.group()) else m.group(), text)
    return CARD_CODE.sub(CODE_REMOVED, text)


def _luhn(number: str) -> bool:
    """The check digit every card number carries, so random digit strings rarely qualify."""
    digits = [int(d) for d in reversed(number) if d.isdigit()]
    doubled = (d * 2 - 9 if d > 4 else d * 2 for d in digits[1::2])
    return (sum(digits[::2]) + sum(doubled)) % 10 == 0


def _trim(messages: list[Message]) -> list[Message]:
    """Keep the newest messages, starting at a traveller message so no tool call is cut in two."""
    if len(messages) <= MAX_HISTORY:
        return messages
    recent = messages[-MAX_HISTORY:]
    starts = [i for i, m in enumerate(recent) if m.get("role") == "user"]
    return recent[starts[0] :] if starts else []
