"""OpenAI Agents SDK agent that reaches the Managed KB through AgentCore Gateway over MCP,
with a Cognito JWT only: no AWS SDK and no AWS credentials, so it runs on any host."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from agents import Agent, ModelSettings, RunContextWrapper, Runner
from agents.items import MessageOutputItem, ToolCallItem, ToolCallOutputItem
from agents.mcp import MCPServerStreamableHttp, create_static_tool_filter
from cognito_token import AccessToken, request_token
from retrieval_result import RetrievalSummary, summarize

INSTRUCTIONS = (
    "You answer questions about Northstar Fleet Services, a fictional company, using only "
    "the knowledge base tool. Always call the tool before answering, even for questions "
    "that look simple. Answer only from what the tool returns, keep exact figures, and "
    "name the documents you relied on. If the tool returns nothing relevant, say so "
    "instead of guessing. Pass each message's content as an object, for example "
    '{"messages": [{"role": "user", "content": {"text": "your question"}}]}.'
)
# AgenticRetrieveStream runs several retrievals and can take tens of seconds.
TOOL_TIMEOUT_SECONDS = 180.0
TOOL_ERROR_MARKER = "KB_TOOL_CALL_FAILED"


@dataclass(frozen=True)
class Settings:
    gateway_url: str
    tool_name: str
    cognito_domain_url: str
    client_id: str
    client_secret: str = field(repr=False)
    scope: str
    model: str

    @classmethod
    def from_env(cls) -> Settings:
        def need(name: str) -> str:
            value = os.environ.get(name, "").strip()
            if not value:
                raise RuntimeError(f"{name} is not set")
            return value

        if not os.environ.get("OPENAI_API_KEY", "").strip():
            raise RuntimeError("OPENAI_API_KEY is not set")
        return cls(
            gateway_url=need("GATEWAY_URL"),
            tool_name=need("TOOL_NAME"),
            cognito_domain_url=need("COGNITO_DOMAIN_URL"),
            client_id=need("COGNITO_CLIENT_ID"),
            client_secret=need("COGNITO_CLIENT_SECRET"),
            scope=need("OAUTH_SCOPE"),
            model=os.environ.get("OPENAI_MODEL", "").strip() or "gpt-6-luna",
        )


@dataclass
class ToolCall:
    name: str
    query: str
    is_error: bool = False
    sources: list[str] = field(default_factory=list)


@dataclass
class AskResult:
    answer: str
    tool_calls: list[ToolCall]
    sources: list[str]
    model: str
    input_tokens: int
    output_tokens: int
    duration_ms: int
    token_scope: str
    token_expires_in: int

    @property
    def grounded(self) -> bool:
        """True only if a tool call succeeded and returned at least one source."""
        return any(not call.is_error and call.sources for call in self.tool_calls)

    def to_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "grounded": self.grounded,
            "sources": self.sources,
            "tool_calls": [call.__dict__ for call in self.tool_calls],
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "duration_ms": self.duration_ms,
        }


def fetch_token(settings: Settings) -> AccessToken:
    with httpx.Client() as http:
        return request_token(
            http,
            settings.cognito_domain_url,
            settings.client_id,
            settings.client_secret,
            settings.scope,
        )


def tool_query(arguments: Any) -> str:
    """The text the model sent to AgenticRetrieveStream (last user message)."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return ""
    if not isinstance(arguments, dict):
        return ""
    for message in reversed(arguments.get("messages") or []):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, dict):
                return str(content.get("text", ""))
            if isinstance(content, str):
                return content
    return ""


def tool_failure(_context: RunContextWrapper[Any], error: Exception) -> str:
    """Model-visible text for a failed MCP call; the marker lets us detect it reliably."""
    return f"{TOOL_ERROR_MARKER}: {type(error).__name__}"


def is_error_output(output: Any) -> bool:
    text = output if isinstance(output, str) else json.dumps(output, default=str)
    return text.startswith(TOOL_ERROR_MARKER)


def parse_items(items: list[Any]) -> tuple[str, list[ToolCall], RetrievalSummary]:
    """Answer, tool calls, and sources from the run's new items."""
    calls: dict[str, ToolCall] = {}
    all_sources = RetrievalSummary()
    answer = ""
    for item in items:
        if isinstance(item, ToolCallItem):
            raw = item.raw_item
            call_id = str(getattr(raw, "call_id", "") or getattr(raw, "id", ""))
            calls[call_id] = ToolCall(
                name=str(getattr(raw, "name", "")),
                query=tool_query(getattr(raw, "arguments", None)),
            )
        elif isinstance(item, ToolCallOutputItem):
            output_raw = item.raw_item
            call_id = str(
                output_raw.get("call_id", "")
                if isinstance(output_raw, dict)
                else getattr(output_raw, "call_id", "")
            )
            call = calls.setdefault(call_id, ToolCall(name="", query=""))
            call.is_error = is_error_output(item.output)
            summary = summarize(item.output)
            call.sources = summary.sources
            if not call.is_error:
                all_sources.merge(summary)
        elif isinstance(item, MessageOutputItem):
            # Keep the last message: text before a tool result is narration.
            answer = "".join(getattr(part, "text", "") for part in item.raw_item.content).strip()
    return answer, list(calls.values()), all_sources


async def ask(question: str, settings: Settings) -> AskResult:
    """One question: a fresh token, a fresh MCP connection, one agent run."""
    token = fetch_token(settings)
    started = time.monotonic()
    async with MCPServerStreamableHttp(
        name="northstar_kb",
        params={
            "url": settings.gateway_url,
            "headers": {"Authorization": f"Bearer {token.value}"},
            "timeout": 30,
            "sse_read_timeout": TOOL_TIMEOUT_SECONDS,
        },
        client_session_timeout_seconds=TOOL_TIMEOUT_SECONDS,
        tool_filter=create_static_tool_filter(allowed_tool_names=[settings.tool_name]),
        failure_error_function=tool_failure,
    ) as server:
        agent = Agent(
            name="Northstar knowledge assistant",
            instructions=INSTRUCTIONS,
            mcp_servers=[server],
            model=settings.model,
            # Force a tool call on the first turn; the SDK relaxes it afterwards.
            model_settings=ModelSettings(tool_choice="required"),
        )
        result = await Runner.run(agent, question)
    duration_ms = int((time.monotonic() - started) * 1000)

    answer, calls, sources = parse_items(result.new_items)
    usage = result.context_wrapper.usage
    return AskResult(
        answer=answer or str(result.final_output or "").strip(),
        tool_calls=calls,
        sources=sources.sources,
        model=settings.model,
        input_tokens=int(usage.input_tokens),
        output_tokens=int(usage.output_tokens),
        duration_ms=duration_ms,
        token_scope=token.scope,
        token_expires_in=token.expires_in,
    )
