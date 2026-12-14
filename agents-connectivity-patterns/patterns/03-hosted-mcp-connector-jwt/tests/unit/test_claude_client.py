"""Unit tests for the Claude API request and response handling (no network)."""

from __future__ import annotations

import json
from typing import Any

from claude_client import MCP_BETA, ask, build_request, parse_response
from hosted_mcp import MCP_SERVER_NAME

TOOL = "managed-kb___AgenticRetrieveStream"
GATEWAY_URL = "https://gw.example/mcp"

# AgenticRetrieveStream result in the shape observed from the Managed KB connector.
KB_RESULT = {
    "results": [
        {
            "content": {"text": "Severity 1: 30 minutes", "mimeType": "text/plain"},
            "metadata": {
                "_document_id": "s3://b/documents/support-policy.md",
                "_source_uri": "https://b.s3.us-east-1.amazonaws.com/documents/support-policy.md",
            },
        }
    ],
    "generatedResponse": {"answer": "30 minutes.", "citations": [{"references": []}]},
}


def response(*blocks: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": "claude-haiku-4-5-20251001",
        "stop_reason": "end_turn",
        "content": list(blocks),
        "usage": {"input_tokens": 1200, "output_tokens": 80},
    }


TOOL_USE = {
    "type": "mcp_tool_use",
    "id": "mcptoolu_1",
    "name": TOOL,
    "server_name": MCP_SERVER_NAME,
    "input": {"messages": [{"role": "user", "content": {"text": "severity 1 response"}}]},
}


def tool_result(content: Any, is_error: bool = False) -> dict[str, Any]:
    return {
        "type": "mcp_tool_result",
        "tool_use_id": "mcptoolu_1",
        "is_error": is_error,
        "content": content,
    }


def test_request_allowlists_only_the_retrieval_tool() -> None:
    request = build_request("q", GATEWAY_URL, "tok", TOOL, "claude-haiku-4-5-20251001")
    assert request["betas"] == [MCP_BETA]
    assert request["mcp_servers"] == [
        {"type": "url", "url": GATEWAY_URL, "name": MCP_SERVER_NAME, "authorization_token": "tok"}
    ]
    assert request["tools"] == [
        {
            "type": "mcp_toolset",
            "mcp_server_name": MCP_SERVER_NAME,
            "default_config": {"enabled": False},
            "configs": {TOOL: {"enabled": True}},
        }
    ]
    assert request["messages"] == [{"role": "user", "content": "q"}]


def test_parses_grounded_answer_from_list_content() -> None:
    result = parse_response(
        response(
            TOOL_USE,
            tool_result([{"type": "text", "text": json.dumps(KB_RESULT)}]),
            {"type": "text", "text": "The target is 30 minutes (support-policy.md)."},
        ),
        duration_ms=1500,
    )
    assert result.grounded
    assert result.sources == ["support-policy.md"]
    assert result.answer == "The target is 30 minutes (support-policy.md)."
    assert [(c.name, c.query) for c in result.tool_calls] == [(TOOL, "severity 1 response")]
    assert (result.input_tokens, result.output_tokens, result.duration_ms) == (1200, 80, 1500)


def test_retry_after_validation_error_keeps_only_the_final_answer() -> None:
    """Shape observed live: Haiku first sends `content` as a string, the Gateway rejects
    it, and Claude retries with the object form."""
    retry = {**TOOL_USE, "id": "mcptoolu_2"}
    error = tool_result(
        [{"type": "text", "text": "ValidationException - '/messages/0/content' has invalid type"}],
        is_error=True,
    )
    success = {**tool_result([{"type": "text", "text": json.dumps(KB_RESULT)}])}
    success["tool_use_id"] = "mcptoolu_2"
    result = parse_response(
        response(
            {"type": "text", "text": "I'll search the knowledge base."},
            TOOL_USE,
            error,
            {"type": "text", "text": "Let me correct that format:"},
            retry,
            success,
            {"type": "text", "text": "The target is 30 minutes (support-policy.md)."},
        )
    )
    assert [c.is_error for c in result.tool_calls] == [True, False]
    assert result.grounded
    assert result.answer == "The target is 30 minutes (support-policy.md)."


def test_parses_string_tool_result_content() -> None:
    result = parse_response(response(TOOL_USE, tool_result(json.dumps(KB_RESULT))))
    assert result.sources == ["support-policy.md"]


def test_tool_error_is_not_grounded() -> None:
    result = parse_response(
        response(TOOL_USE, tool_result([{"type": "text", "text": "Unauthorized"}], is_error=True))
    )
    assert not result.grounded
    assert result.sources == []
    assert result.tool_calls[0].is_error


def test_answer_without_tool_call_is_not_grounded() -> None:
    result = parse_response(response({"type": "text", "text": "I think 30 minutes."}))
    assert not result.grounded
    assert result.tool_calls == []


class FakeResponse:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def model_dump(self, mode: str = "python") -> dict[str, Any]:
        return self.data


class FakeMessages:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> FakeResponse:
        self.kwargs = kwargs
        return FakeResponse(response(TOOL_USE, tool_result(json.dumps(KB_RESULT))))


class FakeClient:
    def __init__(self) -> None:
        self.beta = type("Beta", (), {"messages": FakeMessages()})()


def test_ask_sends_the_request_and_parses_the_response() -> None:
    client = FakeClient()
    result = ask(client, "q", GATEWAY_URL, "tok", TOOL, "claude-haiku-4-5-20251001")
    assert client.beta.messages.kwargs["mcp_servers"][0]["authorization_token"] == "tok"
    assert result.grounded
