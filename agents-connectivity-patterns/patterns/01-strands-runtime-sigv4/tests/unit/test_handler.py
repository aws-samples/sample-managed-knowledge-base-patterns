"""Unit tests for Runtime payload validation."""

import pytest
from handler import MAX_PROMPT_CHARS, validate_prompt


def test_accepts_prompt() -> None:
    assert validate_prompt({"prompt": "  When is the EU window?  "}) == "When is the EU window?"


@pytest.mark.parametrize(
    "payload",
    [
        None,
        "text",
        {},
        {"prompt": ""},
        {"prompt": "   "},
        {"prompt": ["list"]},
        {"prompt": {"toolUse": {}}},
        {"prompt": "x" * (MAX_PROMPT_CHARS + 1)},
    ],
)
def test_rejects_invalid_payloads(payload: object) -> None:
    with pytest.raises(ValueError):
        validate_prompt(payload)


# --- live merge of agent events and Gateway notifications ------------------------------
import asyncio  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402
from collections.abc import AsyncIterator, Callable  # noqa: E402
from typing import Any  # noqa: E402

import handler  # noqa: E402
from trace_events import Tracer  # noqa: E402

TOOL = "managed-kb___AgenticRetrieveStream"
RESULT = json.dumps(
    {
        "results": [
            {
                "content": {"text": "x"},
                "metadata": {"x-amz-bedrock-kb-source-uri": "s3://b/documents/a.md"},
            }
        ]
    }
)


class FakeTool:
    tool_name = TOOL


class FakeClient:
    def __init__(self, on_notification: Callable[[str, dict[str, Any]], None]) -> None:
        self.on_notification = on_notification

    def __enter__(self) -> "FakeClient":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def list_tools_sync(self) -> list[FakeTool]:
        return [FakeTool()]


class FakeAgent:
    """Sends a Gateway notification from another thread mid tool call, like the MCP client."""

    def __init__(self, client: FakeClient) -> None:
        self.client = client
        self.messages: list[dict[str, Any]] = [
            {"role": "user", "content": [{"text": "q"}]},
            {
                "role": "assistant",
                "content": [{"toolUse": {"toolUseId": "t1", "name": TOOL, "input": {}}}],
            },
            {
                "role": "user",
                "content": [
                    {
                        "toolResult": {
                            "toolUseId": "t1",
                            "status": "success",
                            "content": [{"text": RESULT}],
                        }
                    }
                ],
            },
        ]

    async def stream_async(self, prompt: str) -> AsyncIterator[dict[str, Any]]:
        yield {"message": self.messages[1]}
        thread = threading.Thread(
            target=self.client.on_notification,
            args=(
                "notifications/message",
                {
                    "data": {
                        "attributes": {
                            "step": "Planning",
                            "status": "IN_PROGRESS",
                            "message": "planning",
                        }
                    }
                },
            ),
        )
        thread.start()
        thread.join()
        await asyncio.sleep(0.05)  # the tool call is still "in flight"
        yield {"message": self.messages[2]}
        yield {"data": "Answer."}


def test_run_streams_retrieval_progress_during_the_tool_call(monkeypatch: Any) -> None:
    clients: list[FakeClient] = []

    def fake_gateway_client(on_notification: Callable[[str, dict[str, Any]], None]) -> FakeClient:
        clients.append(FakeClient(on_notification))
        return clients[-1]

    monkeypatch.setattr(handler, "gateway_client", fake_gateway_client)
    monkeypatch.setattr(handler, "build_agent", lambda tool: FakeAgent(clients[-1]))

    async def drain() -> list[dict[str, Any]]:
        return [e async for e in handler.run("q", TOOL, Tracer())]

    events = asyncio.run(drain())
    order = [(e.get("stage"), e.get("status")) for e in events if e["type"] == "trace"]
    assert order[:2] == [("gateway", "running"), ("gateway", "done")]
    running = order.index(("tool", "running"))
    progress = order.index(("retrieval", "progress"))
    done = order.index(("tool", "done"))
    assert running < progress < done
    assert events[-1]["type"] == "result" and events[-1]["grounded"] is True
