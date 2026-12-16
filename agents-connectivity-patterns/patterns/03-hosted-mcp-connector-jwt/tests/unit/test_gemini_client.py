"""Unit tests for the Gemini Interactions API request and response handling (no network)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from gemini_client import INTERACTIONS_URL, ask, build_request, parse_response
from hosted_mcp import MCP_SERVER_NAME

TOOL = "managed-kb___AgenticRetrieveStream"
GATEWAY_URL = "https://gw.example/mcp"
MODEL = "gemini-3.5-flash-lite"

KB_RESULT = {
    "results": [
        {
            "content": {"text": "Severity 1: 30 minutes", "mimeType": "text/plain"},
            "metadata": {"_document_id": "s3://b/documents/support-policy.md"},
        }
    ],
    "generatedResponse": {"answer": "30 minutes.", "citations": [{"references": []}]},
}

TOOL_CALL = {
    "type": "mcp_server_tool_call",
    "id": "mcp_call_1",
    "name": TOOL,
    "server_name": MCP_SERVER_NAME,
    "arguments": {"messages": [{"role": "user", "content": {"text": "severity 1 response"}}]},
}


def tool_result(result: Any, is_error: bool = False) -> dict[str, Any]:
    return {
        "type": "mcp_server_tool_result",
        "call_id": "mcp_call_1",
        "name": TOOL,
        "server_name": MCP_SERVER_NAME,
        "is_error": is_error,
        "result": result,
    }


def interaction(*steps: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": MODEL,
        "status": "completed",
        "steps": list(steps),
        "usage": {"total_input_tokens": 900, "total_output_tokens": 60},
    }


ANSWER = {
    "type": "model_output",
    "content": [{"type": "text", "text": "The target is 30 minutes (support-policy.md)."}],
}


def test_request_sends_the_token_as_a_header_and_allows_one_tool() -> None:
    request = build_request("q", GATEWAY_URL, "tok", TOOL, MODEL)
    assert request["tools"] == [
        {
            "type": "mcp_server",
            "name": MCP_SERVER_NAME,
            "url": GATEWAY_URL,
            "headers": {"Authorization": "Bearer tok"},
            "allowed_tools": [{"mode": "auto", "tools": [TOOL]}],
        }
    ]
    assert "-" not in MCP_SERVER_NAME
    assert request["input"] == "q"
    assert request["store"] is False


def test_parses_grounded_answer() -> None:
    result = parse_response(
        interaction(
            TOOL_CALL, tool_result([{"type": "text", "text": json.dumps(KB_RESULT)}]), ANSWER
        ),
        duration_ms=1200,
    )
    assert result.provider == "gemini"
    assert result.grounded
    assert result.sources == ["support-policy.md"]
    assert result.answer == "The target is 30 minutes (support-policy.md)."
    assert [(c.name, c.query) for c in result.tool_calls] == [(TOOL, "severity 1 response")]
    assert (result.input_tokens, result.output_tokens, result.duration_ms) == (900, 60, 1200)
    assert result.stop_reason == "completed"


def test_parses_observed_live_shape() -> None:
    """Shape returned by the Interactions API through the Gateway: the tool name is
    prefixed with the server name and the result is a JSON-encoded CallToolResult."""
    call_tool_result = {"content": [{"type": "text", "text": json.dumps(KB_RESULT)}]}
    prefixed = f"{MCP_SERVER_NAME}:{TOOL}"
    observed = interaction(
        {**TOOL_CALL, "name": prefixed},
        {
            "type": "mcp_server_tool_result",
            "call_id": "mcp_call_1",
            "name": prefixed,
            "server_name": MCP_SERVER_NAME,
            "result": {"call_tool_result_json": json.dumps(call_tool_result)},
        },
        ANSWER,
    )
    observed["usage"] = {
        "total_input_tokens": 82,
        "total_tool_use_tokens": 4800,
        "total_output_tokens": 116,
    }
    result = parse_response(observed)
    assert [c.name for c in result.tool_calls] == [TOOL]
    assert result.sources == ["support-policy.md"]
    assert result.grounded
    assert result.input_tokens == 4882


def test_parses_string_tool_result() -> None:
    result = parse_response(interaction(TOOL_CALL, tool_result(json.dumps(KB_RESULT))))
    assert result.sources == ["support-policy.md"]


def test_tool_error_is_not_grounded() -> None:
    result = parse_response(interaction(TOOL_CALL, tool_result("Unauthorized", is_error=True)))
    assert not result.grounded
    assert result.tool_calls[0].is_error


def test_answer_without_tool_call_is_not_grounded() -> None:
    result = parse_response(interaction(ANSWER))
    assert not result.grounded
    assert result.answer.startswith("The target")


def transport(status: int, body: dict[str, Any], seen: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_ask_posts_with_the_api_key_header() -> None:
    seen: list[httpx.Request] = []
    body = interaction(TOOL_CALL, tool_result(json.dumps(KB_RESULT)), ANSWER)
    with transport(200, body, seen) as http:
        result = ask(http, "api-key", "q", GATEWAY_URL, "tok", TOOL, MODEL)
    assert result.grounded
    assert str(seen[0].url) == INTERACTIONS_URL
    assert seen[0].headers["x-goog-api-key"] == "api-key"


def test_ask_error_shows_status_and_message_only() -> None:
    seen: list[httpx.Request] = []
    body = {"error": {"code": 429, "message": "Quota exceeded"}}
    with (
        transport(429, body, seen) as http,
        pytest.raises(RuntimeError, match="HTTP 429: Quota exceeded") as error,
    ):
        ask(http, "api-key", "q", GATEWAY_URL, "tok", TOOL, MODEL)
    assert "tok" not in str(error.value)
    assert "api-key" not in str(error.value)
