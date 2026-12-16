"""AgentCore Runtime entry point. Streams trace steps, answer text, and a result as SSE."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from typing import Any

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from gateway_client import gateway_client
from trace_events import Tracer, clip, retrieval_progress

from agent import answer_stream, build_agent, select_tool

MAX_PROMPT_CHARS = 2000

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("northstar.agent")
app = BedrockAgentCoreApp()


def validate_prompt(payload: Any) -> str:
    prompt = payload.get("prompt") if isinstance(payload, dict) else None
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("payload.prompt must be a non-empty string")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"payload.prompt must be at most {MAX_PROMPT_CHARS} characters")
    return prompt.strip()


async def run(prompt: str, tool_name: str, tracer: Tracer) -> AsyncIterator[dict[str, Any]]:
    """Run one question, merging agent events with live Gateway notifications.

    The MCP client runs on its own thread, and the agent stream is silent while a tool
    call is in flight. Both feed one queue so retrieval progress reaches the UI live.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    def on_notification(method: str, params: dict[str, Any]) -> None:
        progress = retrieval_progress(method, params)
        if progress and progress.get("kind") != "answer_chunk":
            loop.call_soon_threadsafe(
                queue.put_nowait, tracer.event("retrieval", "progress", **progress)
            )

    yield tracer.event("gateway", "running")
    # A new MCP session per invocation keeps questions independent.
    with gateway_client(on_notification=on_notification) as client:
        tools = client.list_tools_sync()
        tool = select_tool(tools, tool_name)
        yield tracer.event("gateway", "done", tools=sorted(t.tool_name for t in tools))
        agent = build_agent(tool)

        async def pump() -> None:
            try:
                async for event in answer_stream(agent, prompt, tool_name, tracer):
                    await queue.put(event)
            finally:
                await queue.put(None)

        task = asyncio.create_task(pump())
        while (event := await queue.get()) is not None:
            yield event
        await task  # re-raise any agent failure


@app.entrypoint
async def invoke(payload: Any) -> AsyncIterator[dict[str, Any]]:
    tracer = Tracer()
    yield tracer.event("runtime", "done")
    try:
        prompt = validate_prompt(payload)
    except ValueError as error:
        yield {"type": "error", "error": "invalid_request", "message": str(error)}
        return

    tool_name = os.environ["TOOL_NAME"]
    stage = "gateway"
    try:
        async for event in run(prompt, tool_name, tracer):
            if event.get("type") == "trace":
                stage = event["stage"] if event["stage"] != "retrieval" else "tool"
            if event["type"] == "result":
                # Log metadata only; never the prompt, answer, or any credentials.
                logger.info(
                    "result tool_calls=%s sources=%s grounded=%s duration_ms=%s",
                    event["tool_calls"],
                    event["sources"],
                    event["grounded"],
                    event["duration_ms"],
                )
            yield event
    except Exception as error:
        logger.exception("invocation failed at stage %s", stage)
        message = clip(f"{type(error).__name__}: {error}")
        yield tracer.event(stage, "failed", error=message)
        yield {"type": "error", "error": type(error).__name__, "message": message}


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)  # noqa: S104 - container must listen on all interfaces
