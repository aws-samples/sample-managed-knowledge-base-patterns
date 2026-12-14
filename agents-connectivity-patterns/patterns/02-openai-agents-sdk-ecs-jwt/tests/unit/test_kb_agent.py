"""Unit tests for the agent's settings and run-item parsing (no network, no model)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from agents import Agent
from agents.items import MessageOutputItem, ToolCallItem, ToolCallOutputItem
from kb_agent import (
    TOOL_ERROR_MARKER,
    AskResult,
    Settings,
    parse_items,
    tool_failure,
    tool_query,
)
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
)

TOOL = "managed-kb___AgenticRetrieveStream"
AGENT = Agent(name="test")
KB_RESULT = {
    "results": [
        {
            "content": {"text": "Severity 1: 30 minutes", "mimeType": "text/plain"},
            "metadata": {"_document_id": "s3://b/documents/support-policy.md"},
        }
    ],
    "generatedResponse": {"answer": "30 minutes.", "citations": [{"references": []}]},
}
ARGS = {"messages": [{"role": "user", "content": {"text": "severity 1 response"}}]}
ENV = {
    "GATEWAY_URL": "https://gw.example/mcp",
    "TOOL_NAME": TOOL,
    "COGNITO_DOMAIN_URL": "https://t.auth.us-east-1.amazoncognito.com",
    "COGNITO_CLIENT_ID": "client",
    "COGNITO_CLIENT_SECRET": "s3cr3t",
    "OAUTH_SCOPE": "northstar-kb/retrieve",
    "OPENAI_API_KEY": "sk-test",
}


def call(call_id: str = "c1") -> ToolCallItem:
    raw = ResponseFunctionToolCall(
        type="function_call", call_id=call_id, name=TOOL, arguments=json.dumps(ARGS)
    )
    return ToolCallItem(agent=AGENT, raw_item=raw)


def output(value: Any, call_id: str = "c1") -> ToolCallOutputItem:
    raw = {"type": "function_call_output", "call_id": call_id, "output": str(value)}
    return ToolCallOutputItem(agent=AGENT, raw_item=raw, output=value)


def message(text: str) -> MessageOutputItem:
    raw = ResponseOutputMessage(
        id="m",
        type="message",
        role="assistant",
        status="completed",
        content=[ResponseOutputText(type="output_text", text=text, annotations=[])],
    )
    return MessageOutputItem(agent=AGENT, raw_item=raw)


def test_parses_a_grounded_run() -> None:
    answer, calls, sources = parse_items(
        [call(), output(json.dumps(KB_RESULT)), message("30 minutes (support-policy.md).")]
    )
    assert answer == "30 minutes (support-policy.md)."
    assert [(c.name, c.query, c.is_error) for c in calls] == [(TOOL, "severity 1 response", False)]
    assert sources.sources == ["support-policy.md"]


def test_tool_error_is_not_a_source() -> None:
    _, calls, sources = parse_items([call(), output(f"{TOOL_ERROR_MARKER}: HTTPStatusError")])
    assert calls[0].is_error
    assert sources.sources == []


def test_failure_text_carries_the_marker_and_no_details() -> None:
    text = tool_failure(None, RuntimeError("token abc123 rejected"))  # type: ignore[arg-type]
    assert text.startswith(TOOL_ERROR_MARKER)
    assert "abc123" not in text


def test_keeps_only_the_last_message() -> None:
    answer, _, _ = parse_items(
        [message("Let me search."), call(), output(json.dumps(KB_RESULT)), message("Final.")]
    )
    assert answer == "Final."


def test_grounded_requires_a_successful_call_with_sources() -> None:
    _, calls, _ = parse_items([call(), output(json.dumps(KB_RESULT))])

    def result(tool_calls: list[Any]) -> AskResult:
        return AskResult("x", tool_calls, [], "m", 0, 0, 0, "s", 300)

    assert result(calls).grounded
    assert not result([]).grounded


def test_tool_query_accepts_string_or_dict_arguments() -> None:
    assert tool_query(json.dumps(ARGS)) == "severity 1 response"
    assert tool_query(ARGS) == "severity 1 response"
    assert tool_query("not json") == ""


def test_settings_from_env_and_secret_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    settings = Settings.from_env()
    assert settings.tool_name == TOOL
    assert settings.model == "gpt-6-luna"
    assert "s3cr3t" not in repr(settings)


def test_settings_fail_without_the_openai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        Settings.from_env()


def test_agent_code_has_no_aws_sdk() -> None:
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "agent" / "src").glob("*.py")
    for path in source:
        text = path.read_text("utf-8")
        assert "import boto3" not in text, path.name
        assert "botocore" not in text, path.name
