"""Ask Gemini through the Interactions API; Google's remote MCP support calls the Gateway."""

from __future__ import annotations

import time
from typing import Any

import httpx
from hosted_mcp import MCP_SERVER_NAME, SYSTEM_PROMPT, AskResult, ToolCall, tool_query
from retrieval_result import RetrievalSummary, summarize

PROVIDER = "gemini"
INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
# AgenticRetrieveStream can take tens of seconds, and Google waits for it inside this call.
REQUEST_TIMEOUT_SECONDS = 300


def build_request(
    question: str, gateway_url: str, token: str, tool_name: str, model: str
) -> dict[str, Any]:
    """Interactions API body. Only `tool_name` is allowed; nothing is stored server side."""
    return {
        "model": model,
        "system_instruction": SYSTEM_PROMPT,
        "input": question,
        "tools": [
            {
                "type": "mcp_server",
                "name": MCP_SERVER_NAME,
                "url": gateway_url,
                "headers": {"Authorization": f"Bearer {token}"},
                "allowed_tools": [{"mode": "auto", "tools": [tool_name]}],
            }
        ],
        "store": False,
    }


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


def _tool_name(step: dict[str, Any]) -> str:
    """Gemini reports tools as `<server_name>:<tool>`; return the Gateway's tool name."""
    return str(step.get("name", "")).removeprefix(f"{step.get('server_name', '')}:")


def parse_response(interaction: dict[str, Any], duration_ms: int = 0) -> AskResult:
    calls: dict[str, ToolCall] = {}
    answer_parts: list[str] = []
    all_sources = RetrievalSummary()

    for step in interaction.get("steps") or []:
        kind = step.get("type")
        if kind == "model_output":
            answer_parts.append(_text(step.get("content")))
        elif kind == "mcp_server_tool_call":
            calls[str(step.get("id", ""))] = ToolCall(
                name=_tool_name(step), query=tool_query(step.get("arguments"))
            )
        elif kind == "mcp_server_tool_result":
            call = calls.setdefault(str(step.get("call_id", "")), ToolCall(name="", query=""))
            call.name = call.name or _tool_name(step)
            call.is_error = bool(step.get("is_error"))
            summary = summarize({"content": step.get("result") or []})
            call.sources = summary.sources
            if not call.is_error:
                all_sources.merge(summary)

    usage = interaction.get("usage") or {}
    answer = "".join(answer_parts).strip() or str(interaction.get("output_text") or "").strip()
    return AskResult(
        provider=PROVIDER,
        answer=answer,
        tool_calls=list(calls.values()),
        sources=all_sources.sources,
        model=str(interaction.get("model", "")),
        stop_reason=interaction.get("status"),
        # Tool results are counted apart from the prompt; both are billed as input.
        input_tokens=int(usage.get("total_input_tokens") or 0)
        + int(usage.get("total_tool_use_tokens") or 0),
        output_tokens=int(usage.get("total_output_tokens") or 0),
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
    """Raises with the HTTP status and Google's error message, never the request body."""
    started = time.monotonic()
    response = http.post(
        INTERACTIONS_URL,
        json=build_request(question, gateway_url, token, tool_name, model),
        headers={"x-goog-api-key": api_key},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    duration_ms = int((time.monotonic() - started) * 1000)
    if response.status_code != 200:
        raise RuntimeError(
            f"Gemini API returned HTTP {response.status_code}: {_error_message(response)}"
        )
    return parse_response(response.json(), duration_ms)


def _error_message(response: httpx.Response) -> str:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        return "no error details"
    return str(error.get("message") or "no error details")[:300]
