"""Provider-neutral pieces shared by the provider clients."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Gemini rejects `-` in MCP server names, so use one name that works for every provider.
MCP_SERVER_NAME = "northstar_kb"

SYSTEM_PROMPT = (
    "You answer questions about Northstar Fleet Services, a fictional company, using only "
    "the knowledge base tool. Always call the tool before answering, even for questions "
    "that look simple. Answer only from what the tool returns, keep exact figures, and "
    "name the documents you relied on. If the tool returns nothing relevant, say so "
    "instead of guessing. Pass each message's content as an object, for example "
    '{"messages": [{"role": "user", "content": {"text": "your question"}}]}.'
)


@dataclass
class ToolCall:
    name: str
    query: str
    is_error: bool = False
    sources: list[str] = field(default_factory=list)


@dataclass
class AskResult:
    provider: str
    answer: str
    tool_calls: list[ToolCall]
    sources: list[str]
    model: str
    stop_reason: str | None
    input_tokens: int
    output_tokens: int
    duration_ms: int

    @property
    def grounded(self) -> bool:
        """True only if a tool call succeeded and returned at least one source."""
        return any(not call.is_error and call.sources for call in self.tool_calls)


def tool_query(arguments: Any) -> str:
    """The text the model sent to AgenticRetrieveStream (last user message)."""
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
