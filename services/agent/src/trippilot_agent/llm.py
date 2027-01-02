"""The language model port: one interface, a provider chosen by settings.

- ``OpenAICompatibleModel``: any chat-completions API with tool calling: Google Gemini, OpenAI,
  or Ollama on a laptop. Only the base URL, model name and key differ.
- ``ScriptedModel``: plays back prepared turns, so tests and CI need no network and no key.
"""

import asyncio
import json
import re
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol

import httpx2 as httpx

from trippilot_common.config import Settings

Message = dict[str, Any]
# Longest wait between retries. A provider asking for longer (a spent daily quota) fails at once.
MAX_RETRY_WAIT = 30.0


class LlmError(Exception):
    """The model provider failed or refused the request."""

    def __init__(
        self, message: str, *, status_code: int | None = None, retry_after: float | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after  # seconds the provider asked to wait, if it said


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ModelTurn:
    text: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    input_tokens: int = 0
    output_tokens: int = 0
    # The provider's own message, sent back unchanged: some (Gemini) attach data they need later.
    raw: Message | None = None

    @property
    def message(self) -> Message:
        if self.raw is not None:
            return self.raw
        message: Message = {"role": "assistant", "content": self.text}
        if self.tool_calls:
            message["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                }
                for call in self.tool_calls
            ]
        return message


class ChatModel(Protocol):
    name: str

    async def complete(self, messages: list[Message], tools: list[Message]) -> ModelTurn: ...


class OpenAICompatibleModel:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None,
        *,
        client: httpx.AsyncClient | None = None,
        retries: int = 3,
    ) -> None:
        self.name = model
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = client or httpx.AsyncClient(timeout=90)
        self._retries = retries

    async def complete(self, messages: list[Message], tools: list[Message]) -> ModelTurn:
        body: Message = {"model": self.name, "messages": messages, "temperature": 0}
        if tools:
            body["tools"] = [_portable_tool(tool) for tool in tools]
            body["tool_choice"] = "auto"
        attempt = 0
        while True:
            try:
                response = await self._http.post(self._url, json=body, headers=self._headers)
            except httpx.TransportError as error:
                if attempt == self._retries:
                    raise LlmError(f"could not reach the model provider: {error}") from error
                wait = None
            else:
                if response.status_code != 429 and response.status_code < 500:
                    if response.is_error:
                        raise _refused(response)
                    return _parse(response.json())
                wait = _requested_wait(response)
                if attempt == self._retries or (wait or 0) > MAX_RETRY_WAIT:
                    raise _refused(response, wait)
            await asyncio.sleep(wait if wait is not None else min(2**attempt, MAX_RETRY_WAIT))
            attempt += 1

    async def aclose(self) -> None:
        await self._http.aclose()


class ScriptedModel:
    """Plays back turns in order. A turn can be a function of the conversation so far."""

    name = "scripted"

    def __init__(self, turns: Iterable[ModelTurn | Callable[[list[Message]], ModelTurn]]) -> None:
        self._turns = list(turns)
        self.calls: list[list[Message]] = []
        self.tools: list[Message] = []

    async def complete(self, messages: list[Message], tools: list[Message]) -> ModelTurn:
        self.calls.append(list(messages))
        self.tools = tools
        if not self._turns:
            return ModelTurn(text="(the script has no more turns)")
        turn = self._turns.pop(0)
        return turn(messages) if callable(turn) else turn


def say(text: str) -> ModelTurn:
    return ModelTurn(text=text)


def call(name: str, **arguments: Any) -> ModelTurn:
    return ModelTurn(tool_calls=(ToolCall(f"call_{uuid.uuid4().hex[:8]}", name, arguments),))


def model_from_settings(settings: Settings, *, retries: int = 3) -> ChatModel | None:
    """``retries``: 3 (about 7 s of waiting) suits a traveller in a chat; a batch job can wait
    longer."""
    if not (settings.llm_base_url and settings.llm_model):
        return None
    key = settings.llm_api_key.get_secret_value() if settings.llm_api_key else None
    return OpenAICompatibleModel(settings.llm_base_url, settings.llm_model, key, retries=retries)


def last_tool_result(messages: list[Message]) -> dict[str, Any]:
    """The newest tool result as JSON, for scripted turns that depend on it."""
    content = next(m["content"] for m in reversed(messages) if m.get("role") == "tool")
    return json.loads(content)


def _parse(payload: Message) -> ModelTurn:
    try:
        message = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as error:
        raise LlmError(
            f"unexpected answer from the model provider: {str(payload)[:300]}"
        ) from error
    calls = []
    for raw in message.get("tool_calls") or []:
        function = raw.get("function") or {}
        try:
            arguments = json.loads(function.get("arguments") or "{}")
        except json.JSONDecodeError:
            arguments = {}  # the tool then reports the missing arguments back to the model
        calls.append(
            ToolCall(
                raw.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                function.get("name", ""),
                arguments if isinstance(arguments, dict) else {},
            )
        )
    usage = payload.get("usage") or {}
    text = message.get("content")
    if isinstance(text, list):
        text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
    raw_message = {**message, "role": "assistant"}
    if calls and not all(raw.get("id") for raw in message.get("tool_calls") or []):
        raw_message = ModelTurn(text=text, tool_calls=tuple(calls)).message
    return ModelTurn(
        text=text,
        tool_calls=tuple(calls),
        input_tokens=int(usage.get("prompt_tokens") or 0),
        output_tokens=int(usage.get("completion_tokens") or 0),
        raw=raw_message,
    )


_KEEP = {"type", "description", "properties", "required", "items", "enum"}


def _portable_tool(tool: Message) -> Message:
    function = tool["function"]
    parameters = _portable_schema(function.get("parameters") or {"type": "object"}, function)
    return {"type": "function", "function": {**function, "parameters": parameters}}


def _portable_schema(schema: Any, root: Message) -> Any:
    """Keep the JSON Schema subset every provider accepts; the tool server still checks the rest."""
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        return _portable_schema(root.get("parameters", {}).get("$defs", {}).get(name, {}), root)
    for union in ("anyOf", "oneOf"):
        if union in schema:
            options = [s for s in schema[union] if s.get("type") != "null"]
            merged = (
                {**options[0], **{k: v for k, v in schema.items() if k != union}} if options else {}
            )
            return _portable_schema(merged, root)
    result = {k: v for k, v in schema.items() if k in _KEEP}
    if "properties" in result:
        result["properties"] = {
            k: _portable_schema(v, root) for k, v in result["properties"].items()
        }
    if "items" in result:
        result["items"] = _portable_schema(result["items"], root)
    return result


def _requested_wait(response: httpx.Response) -> float | None:
    """Seconds the provider asked to wait: the Retry-After header, or Google's RetryInfo."""
    if (header := response.headers.get("retry-after")) is not None:
        try:
            return max(float(header), 0.0)
        except ValueError:
            return None  # an HTTP date: rare, so plain backoff is used
    match = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', response.text)
    return float(match.group(1)) if match else None


def _refused(response: httpx.Response, retry_after: float | None = None) -> LlmError:
    return LlmError(
        f"model provider answered {response.status_code}: {response.text[:300]}",
        status_code=response.status_code,
        retry_after=retry_after,
    )
