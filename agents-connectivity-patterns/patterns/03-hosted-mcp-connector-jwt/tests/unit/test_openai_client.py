"""Unit tests for the OpenAI Responses API request and response handling (no network)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from hosted_mcp import MCP_SERVER_NAME
from openai_client import RESPONSES_URL, ask, build_request, parse_response

TOOL = "managed-kb___AgenticRetrieveStream"
GATEWAY_URL = "https://gw.example/mcp"
MODEL = "gpt-6-luna"

KB_RESULT = {
    "results": [
        {
            "content": {"text": "Severity 1: 30 minutes", "mimeType": "text/plain"},
            "metadata": {"_document_id": "s3://b/documents/support-policy.md"},
        }
    ],
    "generatedResponse": {"answer": "30 minutes.", "citations": [{"references": []}]},
}


def mcp_call(output: Any = None, error: Any = None) -> dict[str, Any]:
    return {
        "type": "mcp_call",
        "id": "mcp_1",
        "name": TOOL,
        "server_label": MCP_SERVER_NAME,
        "arguments": json.dumps(
            {"messages": [{"role": "user", "content": {"text": "severity 1 response"}}]}
        ),
        "output": output,
        "error": error,
    }


MESSAGE = {
    "type": "message",
    "role": "assistant",
    "content": [{"type": "output_text", "text": "The target is 30 minutes (support-policy.md)."}],
}


def response(*items: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": MODEL,
        "status": "completed",
        "output": [{"type": "mcp_list_tools", "server_label": MCP_SERVER_NAME}, *items],
        "usage": {"input_tokens": 1500, "output_tokens": 70},
    }


def test_request_sends_the_token_and_skips_approval_for_one_tool_only() -> None:
    request = build_request("q", GATEWAY_URL, "tok", TOOL, MODEL)
    assert request["tools"] == [
        {
            "type": "mcp",
            "server_label": MCP_SERVER_NAME,
            "server_url": GATEWAY_URL,
            "authorization": "tok",
            "allowed_tools": [TOOL],
            "require_approval": {"never": {"tool_names": [TOOL]}},
        }
    ]
    assert request["input"] == "q"
    assert request["store"] is False


def test_parses_grounded_answer() -> None:
    result = parse_response(response(mcp_call(json.dumps(KB_RESULT)), MESSAGE), duration_ms=900)
    assert result.provider == "openai"
    assert result.grounded
    assert result.sources == ["support-policy.md"]
    assert result.answer == "The target is 30 minutes (support-policy.md)."
    assert [(c.name, c.query) for c in result.tool_calls] == [(TOOL, "severity 1 response")]
    assert (result.input_tokens, result.output_tokens, result.duration_ms) == (1500, 70, 900)


def test_tool_error_is_not_grounded() -> None:
    result = parse_response(response(mcp_call(error={"message": "Unauthorized"})))
    assert not result.grounded
    assert result.tool_calls[0].is_error


def test_answer_without_tool_call_is_not_grounded() -> None:
    result = parse_response(response(MESSAGE))
    assert not result.grounded
    assert result.tool_calls == []


def transport(status: int, body: dict[str, Any], seen: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_ask_posts_with_the_api_key_as_bearer() -> None:
    seen: list[httpx.Request] = []
    body = response(mcp_call(json.dumps(KB_RESULT)), MESSAGE)
    with transport(200, body, seen) as http:
        result = ask(http, "api-key", "q", GATEWAY_URL, "tok", TOOL, MODEL)
    assert result.grounded
    assert str(seen[0].url) == RESPONSES_URL
    assert seen[0].headers["authorization"] == "Bearer api-key"


def test_ask_error_shows_status_and_message_only() -> None:
    seen: list[httpx.Request] = []
    body = {"error": {"message": "You exceeded your current quota"}}
    with (
        transport(429, body, seen) as http,
        pytest.raises(RuntimeError, match="HTTP 429: You exceeded") as error,
    ):
        ask(http, "api-key", "q", GATEWAY_URL, "tok", TOOL, MODEL)
    assert "tok" not in str(error.value)
    assert "api-key" not in str(error.value)
