"""Strands agent that answers only from the Managed KB, reached through Gateway."""

from __future__ import annotations

import os
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

from retrieval_result import RetrievalSummary, summarize
from strands import Agent
from strands.models import BedrockModel
from strands.types.tools import AgentTool
from trace_events import Tracer, clip, tool_query

SYSTEM_PROMPT = """\
You answer questions about Northstar Fleet Services using only its knowledge base.

- Always call the knowledge base retrieval tool before answering, even for simple
  questions. Pass the user's question as the message text.
- Answer only with facts from the retrieved results. If they do not contain the answer,
  say that the knowledge base does not cover it.
- Keep the exact figures, days, and times from the sources.
- End with a "Sources:" line listing the source document names you used.
"""


class ToolNotAvailableError(RuntimeError):
    """The Gateway did not expose the expected retrieval tool."""


def select_tool(tools: Sequence[AgentTool], name: str) -> AgentTool:
    """Restrict the agent to exactly the configured Gateway tool."""
    matches = [tool for tool in tools if tool.tool_name == name]
    if not matches:
        available = sorted(tool.tool_name for tool in tools)
        raise ToolNotAvailableError(f"Gateway tool {name!r} not found; available: {available}")
    return matches[0]


def tool_results_for(messages: Sequence[Any], name: str) -> list[dict[str, Any]]:
    """Return toolResult blocks produced by calls to the named tool."""
    tool_use_ids: set[str] = set()
    results: list[dict[str, Any]] = []
    for message in messages:
        for block in message.get("content", []):
            if "toolUse" in block and block["toolUse"].get("name") == name:
                tool_use_ids.add(block["toolUse"]["toolUseId"])
            elif "toolResult" in block and block["toolResult"].get("toolUseId") in tool_use_ids:
                results.append(block["toolResult"])
    return results


def build_agent(tool: AgentTool, model_id: str | None = None, region: str | None = None) -> Agent:
    model = BedrockModel(
        model_id=model_id or os.environ["MODEL_ID"],
        region_name=region or os.environ["GATEWAY_REGION"],
    )
    return Agent(model=model, tools=[tool], system_prompt=SYSTEM_PROMPT, callback_handler=None)


def result_event(agent: Agent, tool_name: str, answer: str, started: float) -> dict[str, Any]:
    tool_results = tool_results_for(agent.messages, tool_name)
    summary = RetrievalSummary()
    for tool_result in tool_results:
        summary.merge(summarize(tool_result))
    errors = sum(1 for r in tool_results if r.get("status") == "error")
    return {
        "type": "result",
        "answer": answer.strip(),
        "sources": summary.sources,
        "tool_name": tool_name,
        "tool_calls": len(tool_results),
        "tool_errors": errors,
        "citation_count": summary.citation_count,
        # An answer without retrieved sources is never treated as grounded.
        "grounded": bool(summary.sources) and errors < len(tool_results),
        "duration_ms": int((time.monotonic() - started) * 1000),
    }


async def answer_stream(
    agent: Agent, prompt: str, tool_name: str, tracer: Tracer | None = None
) -> AsyncIterator[dict[str, Any]]:
    """Yield JSON-safe events: trace steps and text deltas, then one final result."""
    tracer = tracer or Tracer()
    started = time.monotonic()
    parts: list[str] = []
    tool_started: dict[str, float] = {}
    yield tracer.event("model", "running")
    async for event in agent.stream_async(prompt):
        data = event.get("data")
        if isinstance(data, str):
            parts.append(data)
            yield {"type": "text", "data": data}

        # Completed messages: the model's turn (maybe with a tool call) or a tool result.
        message = event.get("message")
        if not isinstance(message, dict):
            continue
        blocks = message.get("content", [])
        tool_uses = [b["toolUse"] for b in blocks if "toolUse" in b]
        if message.get("role") == "assistant" and tool_uses:
            yield tracer.event("model", "done", decision="call_tool")
            for tool_use in tool_uses:
                tool_use_id = str(tool_use.get("toolUseId"))
                tool_started[tool_use_id] = time.monotonic()
                yield tracer.event(
                    "tool",
                    "running",
                    tool=tool_use.get("name"),
                    tool_use_id=tool_use_id,
                    query=tool_query(tool_use.get("input")),
                )
        elif message.get("role") == "assistant" and not tool_started:
            yield tracer.event("model", "done", decision="answer_without_tool")
        for block in blocks:
            if "toolResult" not in block:
                continue
            tool_result = block["toolResult"]
            tool_use_id = str(tool_result.get("toolUseId"))
            summary = summarize(tool_result)
            failed = tool_result.get("status") == "error"
            began = tool_started.get(tool_use_id, started)
            yield tracer.event(
                "tool",
                "failed" if failed else "done",
                tool_use_id=tool_use_id,
                results=summary.result_count,
                sources=summary.sources,
                citations=summary.citation_count,
                duration_ms=int((time.monotonic() - began) * 1000),
                error=clip(_result_text(tool_result)) if failed else None,
            )
            yield tracer.event("answer", "running")

    result = result_event(agent, tool_name, "".join(parts), started)
    yield tracer.event(
        "answer",
        "done" if result["grounded"] else "failed",
        grounded=result["grounded"],
        sources=result["sources"],
    )
    yield result


def _result_text(tool_result: dict[str, Any]) -> str:
    return " ".join(
        item["text"] for item in tool_result.get("content", []) if isinstance(item.get("text"), str)
    )
