"""Ask Claude through the Messages API; Anthropic's MCP connector calls the Gateway."""

from __future__ import annotations

import time
from typing import Any

from hosted_mcp import MCP_SERVER_NAME, SYSTEM_PROMPT, AskResult, ToolCall, tool_query
from retrieval_result import RetrievalSummary, summarize

PROVIDER = "claude"
MCP_BETA = "mcp-client-2025-11-20"
MAX_TOKENS = 1500


def build_request(
    question: str, gateway_url: str, token: str, tool_name: str, model: str
) -> dict[str, Any]:
    """Keyword arguments for `client.beta.messages.create`. Only `tool_name` is enabled."""
    return {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": question}],
        "mcp_servers": [
            {
                "type": "url",
                "url": gateway_url,
                "name": MCP_SERVER_NAME,
                "authorization_token": token,
            }
        ],
        "tools": [
            {
                "type": "mcp_toolset",
                "mcp_server_name": MCP_SERVER_NAME,
                "default_config": {"enabled": False},
                "configs": {tool_name: {"enabled": True}},
            }
        ],
        "betas": [MCP_BETA],
    }


def parse_response(response: dict[str, Any], duration_ms: int = 0) -> AskResult:
    calls: dict[str, ToolCall] = {}
    answer_parts: list[str] = []
    all_sources = RetrievalSummary()

    for block in response.get("content") or []:
        kind = block.get("type")
        if kind == "text":
            answer_parts.append(str(block.get("text", "")))
        elif kind == "mcp_tool_use":
            calls[block["id"]] = ToolCall(
                name=str(block.get("name", "")), query=tool_query(block.get("input"))
            )
        elif kind == "mcp_tool_result":
            # Text before a tool result is narration ("I'll search..."); keep the final answer.
            answer_parts.clear()
            call = calls.setdefault(block.get("tool_use_id", ""), ToolCall(name="", query=""))
            call.is_error = bool(block.get("is_error"))
            summary = summarize({"content": block.get("content") or []})
            call.sources = summary.sources
            if not call.is_error:
                all_sources.merge(summary)

    usage = response.get("usage") or {}
    return AskResult(
        provider=PROVIDER,
        answer="".join(answer_parts).strip(),
        tool_calls=list(calls.values()),
        sources=all_sources.sources,
        model=str(response.get("model", "")),
        stop_reason=response.get("stop_reason"),
        input_tokens=int(usage.get("input_tokens") or 0),
        output_tokens=int(usage.get("output_tokens") or 0),
        duration_ms=duration_ms,
    )


def ask(
    client: Any, question: str, gateway_url: str, token: str, tool_name: str, model: str
) -> AskResult:
    """`client` is an `anthropic.Anthropic` instance."""
    started = time.monotonic()
    response = client.beta.messages.create(
        **build_request(question, gateway_url, token, tool_name, model)
    )
    duration_ms = int((time.monotonic() - started) * 1000)
    return parse_response(response.model_dump(mode="json"), duration_ms)
