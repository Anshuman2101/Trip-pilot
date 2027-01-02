"""The OpenAI-compatible model adapter against a fake provider: what it sends, what it parses,
and when it retries. The same adapter talks to Gemini, OpenAI and Ollama."""

import json
from collections.abc import Callable
from typing import Any

import httpx2 as httpx
import pytest

from trippilot_agent.llm import LlmError, OpenAICompatibleModel, model_from_settings
from trippilot_common.config import Settings

# Shaped like the schemas the MCP tools publish: patterns, titles, a $ref and an optional field.
TOOL = {
    "type": "function",
    "function": {
        "name": "hold_seats",
        "description": "Hold seats on a flight.",
        "parameters": {
            "type": "object",
            "title": "hold_seatsArguments",
            "properties": {
                "flight_id": {"type": "string", "pattern": "^[A-Z]{2}\\d{1,4}-\\d{8}$"},
                "seats": {
                    "type": "array",
                    "items": {"type": "string", "pattern": "^[1-9][A-F]$"},
                    "minItems": 1,
                },
                "note": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
                "fare": {"$ref": "#/$defs/Fare"},
            },
            "required": ["flight_id", "seats"],
            "$defs": {"Fare": {"type": "string", "enum": ["Saver", "Flexi"], "title": "Fare"}},
        },
    },
}


def provider(*answers: httpx.Response) -> tuple[list[httpx.Request], httpx.AsyncClient]:
    requests: list[httpx.Request] = []
    queue = list(answers)

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return queue.pop(0)

    return requests, httpx.AsyncClient(transport=httpx.MockTransport(handle))


def answer(message: dict[str, Any], **usage: int) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": message}], "usage": usage})


def model(client: httpx.AsyncClient, **options: Any) -> OpenAICompatibleModel:
    return OpenAICompatibleModel(
        "https://llm.example/v1/", "some-model", "sk-test", client=client, **options
    )


async def test_sends_tools_every_provider_accepts_and_parses_the_calls() -> None:
    requests, client = provider(
        answer(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "hold_seats",
                            "arguments": '{"flight_id": "TP105-20270108", "seats": ["3A"]}',
                        },
                    }
                ],
                "extra_content": {"google": {"thought_signature": "c2lnbmF0dXJl"}},
            },
            prompt_tokens=812,
            completion_tokens=31,
        )
    )

    turn = await model(client).complete([{"role": "user", "content": "Hold 3A"}], [TOOL])

    sent = requests[0]
    assert str(sent.url) == "https://llm.example/v1/chat/completions"
    assert sent.headers["Authorization"] == "Bearer sk-test"
    body = json.loads(sent.content)
    assert (body["model"], body["temperature"], body["tool_choice"]) == ("some-model", 0, "auto")
    # Patterns, titles and $refs dropped or inlined; the MCP server still validates the calls.
    assert body["tools"][0]["function"]["parameters"] == {
        "type": "object",
        "properties": {
            "flight_id": {"type": "string"},
            "seats": {"type": "array", "items": {"type": "string"}},
            "note": {"type": "string"},
            "fare": {"type": "string", "enum": ["Saver", "Flexi"]},
        },
        "required": ["flight_id", "seats"],
    }
    [call] = turn.tool_calls
    assert (call.id, call.name, call.arguments) == (
        "call_1",
        "hold_seats",
        {"flight_id": "TP105-20270108", "seats": ["3A"]},
    )
    assert (turn.input_tokens, turn.output_tokens) == (812, 31)
    # Sent back unchanged next time: Gemini needs its thought signature to continue.
    assert turn.message["extra_content"] == {"google": {"thought_signature": "c2lnbmF0dXJl"}}


async def test_tolerates_sloppy_tool_calls() -> None:
    _, client = provider(
        answer(
            {
                "role": "assistant",
                "content": [{"type": "text", "text": "Let me look."}],
                "tool_calls": [{"function": {"name": "search_flights", "arguments": "{oops"}}],
            }
        )
    )

    turn = await model(client).complete([{"role": "user", "content": "Flights?"}], [])

    [call] = turn.tool_calls
    assert turn.text == "Let me look."
    assert call.arguments == {}  # the tool reports the missing arguments back to the model
    # An id is made up, and the stored message uses it, so the tool result can refer to it.
    assert turn.message["tool_calls"][0]["id"] == call.id


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_retries_rate_limits_and_server_errors(status: int) -> None:
    requests, client = provider(
        httpx.Response(status, headers={"Retry-After": "0"}),
        answer({"role": "assistant", "content": "Hello"}),
    )

    turn = await model(client).complete([{"role": "user", "content": "Hi"}], [])

    assert (turn.text, len(requests)) == ("Hello", 2)


async def test_gives_up_after_the_last_retry() -> None:
    busy = [httpx.Response(503, headers={"Retry-After": "0"}, text="overloaded")] * 3
    requests, client = provider(*busy)

    with pytest.raises(LlmError, match="503: overloaded"):
        await model(client, retries=2).complete([{"role": "user", "content": "Hi"}], [])
    assert len(requests) == 3


async def test_a_refused_request_is_not_retried() -> None:
    requests, client = provider(httpx.Response(400, json={"error": "tools[0]: bad schema"}))

    with pytest.raises(LlmError, match="400"):
        await model(client).complete([{"role": "user", "content": "Hi"}], [TOOL])
    assert len(requests) == 1


def quota(delay: str) -> httpx.Response:
    """Gemini's answer when a quota is spent: the wait is in the body, not in a header."""
    body = [{"error": {"code": 429, "details": [{"retryDelay": delay}]}}]
    return httpx.Response(429, json=body)


async def test_a_spent_daily_quota_fails_at_once() -> None:
    requests, client = provider(quota("6840s"))

    with pytest.raises(LlmError) as refused:
        await model(client).complete([{"role": "user", "content": "Hi"}], [])

    assert (refused.value.status_code, refused.value.retry_after) == (429, 6840)
    assert len(requests) == 1  # no point retrying for almost 2 hours


async def test_waits_as_long_as_the_provider_asks_when_it_is_short() -> None:
    requests, client = provider(quota("0s"), answer({"role": "assistant", "content": "Hello"}))

    turn = await model(client).complete([{"role": "user", "content": "Hi"}], [])

    assert (turn.text, len(requests)) == ("Hello", 2)


@pytest.fixture
def settings_from(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Settings]:
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return lambda **values: Settings(_env_file=None, **values)


def test_no_model_is_configured_by_default(settings_from: Callable[..., Settings]) -> None:
    assert model_from_settings(settings_from()) is None


def test_a_configured_model_and_a_hidden_key(settings_from: Callable[..., Settings]) -> None:
    settings = settings_from(
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        llm_model="gemini-3.8-flash",
        llm_api_key="sk-very-secret",
    )

    chat_model = model_from_settings(settings)

    assert chat_model is not None and chat_model.name == "gemini-3.8-flash"
    # Settings get printed in logs and error reports; the key must not be in them.
    assert "sk-very-secret" not in f"{settings!r} {settings} {settings.model_dump_json()}"
