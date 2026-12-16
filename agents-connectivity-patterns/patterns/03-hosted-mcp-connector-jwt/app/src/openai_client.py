"""Ask an OpenAI model through the Responses API; OpenAI's remote MCP tool calls the Gateway."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
from hosted_mcp import MCP_SERVER_NAME, SYSTEM_PROMPT, AskResult, ToolCall, tool_query
from retrieval_result import RetrievalSummary, summarize

PROVIDER = "openai"
RESPONSES_URL = "https://api.openai.com/v1/responses"
# AgenticRetrieveStream can take tens of seconds, and OpenAI waits for it inside this call.
REQUEST_TIMEOUT_SECONDS = 300


def build_request(
    question: str, gateway_url: str, token: str, tool_name: str, model: str
) -> dict[str, Any]:
    """Responses API body. Only `tool_name` is imported, and only it skips approval."""
    return {
        "model": model,
        "instructions": SYSTEM_PROMPT,
        "input": question,
        "tools": [
            {
                "type": "mcp",
                "server_label": MCP_SERVER_NAME,
                "server_url": gateway_url,
                "authorization": token,
                "allowed_tools": [tool_name],
                # Approval is OpenAI's default; skip it for this read-only tool only.
                "require_approval": {"never": {"tool_names": [tool_name]}},
            }
        ],
        "store": False,
    }


def _arguments(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return {}
    return raw


def parse_response(response: dict[str, Any], duration_ms: int = 0) -> AskResult:
    calls: list[ToolCall] = []
    answer_parts: list[str] = []
    all_sources = RetrievalSummary()

    for item in response.get("output") or []:
        kind = item.get("type")
        if kind == "message":
            answer_parts += [
                str(part.get("text", ""))
                for part in item.get("content") or []
                if part.get("type") == "output_text"
            ]
        elif kind == "mcp_call":
            # One item holds both the call and the Gateway's output.
            call = ToolCall(
                name=str(item.get("name", "")),
                query=tool_query(_arguments(item.get("arguments"))),
                is_error=item.get("error") is not None,
            )
            summary = summarize({"content": item.get("output") or []})
            call.sources = summary.sources
            if not call.is_error:
                all_sources.merge(summary)
            calls.append(call)

    usage = response.get("usage") or {}
    return AskResult(
        provider=PROVIDER,
        answer="".join(answer_parts).strip(),
        tool_calls=calls,
        sources=all_sources.sources,
        model=str(response.get("model", "")),
        stop_reason=response.get("status"),
        input_tokens=int(usage.get("input_tokens") or 0),
        output_tokens=int(usage.get("output_tokens") or 0),
        duration_ms=duration_ms,
    )


def ask(
    http: httpx.Client,
    api_key: str,
    question: str,
    gateway_url: str,
    token: str,
    tool_name: str,
    model: str,
) -> AskResult:
    """Raises with the HTTP status and OpenAI's error message, never the request body."""
    started = time.monotonic()
    response = http.post(
        RESPONSES_URL,
        json=build_request(question, gateway_url, token, tool_name, model),
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    duration_ms = int((time.monotonic() - started) * 1000)
    if response.status_code != 200:
        raise RuntimeError(
            f"OpenAI API returned HTTP {response.status_code}: {_error_message(response)}"
        )
    return parse_response(response.json(), duration_ms)


def _error_message(response: httpx.Response) -> str:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        return "no error details"
    return str(error.get("message") or "no error details")[:300]
