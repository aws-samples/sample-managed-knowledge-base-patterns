"""Unit tests for the agent's tool restriction, grounding rule, and event stream."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest

from agent import ToolNotAvailableError, answer_stream, select_tool, tool_results_for

TOOL = "managed-kb___AgenticRetrieveStream"
RESULT_TEXT = json.dumps(
    {
        "results": [
            {
                "content": {"text": "x"},
                "metadata": {"x-amz-bedrock-kb-source-uri": "s3://b/documents/support-policy.md"},
            }
        ]
    }
)


class FakeTool:
    def __init__(self, name: str) -> None:
        self.tool_name = name


def test_select_tool_picks_only_the_configured_tool() -> None:
    tools: list[Any] = [FakeTool("managed-kb___Retrieve"), FakeTool(TOOL)]
    assert select_tool(tools, TOOL).tool_name == TOOL


def test_select_tool_fails_when_missing() -> None:
    with pytest.raises(ToolNotAvailableError):
        select_tool([FakeTool("other___tool")], TOOL)  # type: ignore[list-item]


def messages(status: str = "success", text: str = RESULT_TEXT) -> list[dict[str, Any]]:
    return [
        {"role": "user", "content": [{"text": "q"}]},
        {
            "role": "assistant",
            "content": [{"toolUse": {"toolUseId": "t1", "name": TOOL, "input": {}}}],
        },
        {
            "role": "user",
            "content": [
                {"toolResult": {"toolUseId": "t1", "status": status, "content": [{"text": text}]}}
            ],
        },
        {
            "role": "assistant",
            "content": [{"toolUse": {"toolUseId": "t2", "name": "other", "input": {}}}],
        },
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "t2",
                        "status": "success",
                        "content": [{"text": RESULT_TEXT}],
                    }
                }
            ],
        },
    ]


def test_tool_results_for_ignores_other_tools() -> None:
    results = tool_results_for(messages(), TOOL)
    assert [r["toolUseId"] for r in results] == ["t1"]


class FakeAgent:
    """Replays a conversation the way Strands streams it: messages, then answer text."""

    def __init__(self, history: list[dict[str, Any]]) -> None:
        self.messages = history

    async def stream_async(self, prompt: str) -> AsyncIterator[dict[str, Any]]:
        for message in self.messages[1:]:
            yield {"message": message}
        yield {"data": "The target is "}
        yield {"data": "30 minutes."}
        yield {"message": {"role": "assistant", "content": [{"text": "The target is 30 minutes."}]}}


async def drain(agent: FakeAgent) -> list[dict[str, Any]]:
    return [e async for e in answer_stream(agent, "q", TOOL)]  # type: ignore[arg-type]


def steps(events: list[dict[str, Any]]) -> list[tuple[str, ...]]:
    return [(e["stage"], e["status"]) if e["type"] == "trace" else (e["type"],) for e in events]


def test_stream_traces_each_hop_and_ends_with_grounded_result() -> None:
    events = asyncio.run(drain(FakeAgent(messages())))
    assert steps(events) == [
        ("model", "running"),
        ("model", "done"),
        ("tool", "running"),
        ("tool", "done"),
        ("answer", "running"),
        # Every tool call is traced; only calls to TOOL count toward grounding.
        ("model", "done"),
        ("tool", "running"),
        ("tool", "done"),
        ("answer", "running"),
        ("text",),
        ("text",),
        ("answer", "done"),
        ("result",),
    ]
    tool_done = events[3]["detail"]
    assert tool_done["sources"] == ["support-policy.md"]
    assert tool_done["tool_use_id"] == "t1"
    result = events[-1]
    assert result["answer"] == "The target is 30 minutes."
    assert result["sources"] == ["support-policy.md"]
    assert result["tool_calls"] == 1
    assert result["grounded"] is True
    json.dumps(events)  # every event must be JSON-serializable for SSE


def test_tool_running_event_carries_the_model_query() -> None:
    history = messages()
    history[1]["content"][0]["toolUse"]["input"] = {
        "messages": [{"role": "user", "content": {"text": "Severity 1 response target"}}]
    }
    events = asyncio.run(drain(FakeAgent(history)))
    assert events[2]["detail"]["query"] == "Severity 1 response target"


def test_failed_tool_call_is_traced_as_failed() -> None:
    events = asyncio.run(drain(FakeAgent(messages(status="error", text="AccessDenied"))))
    assert ("tool", "failed") in steps(events)
    assert events[3]["detail"]["error"] == "AccessDenied"


def test_answer_without_sources_is_not_grounded() -> None:
    events = asyncio.run(drain(FakeAgent(messages(text="no results"))))
    assert events[-1]["grounded"] is False
    assert ("answer", "failed") in steps(events)


def test_failed_tool_call_is_not_grounded() -> None:
    events = asyncio.run(drain(FakeAgent(messages(status="error"))))
    assert events[-1]["grounded"] is False


def test_no_tool_call_is_not_grounded() -> None:
    events = asyncio.run(drain(FakeAgent([{"role": "user", "content": [{"text": "q"}]}])))
    assert ("model", "done") in steps(events)
    assert events[-1]["tool_calls"] == 0
    assert events[-1]["grounded"] is False
