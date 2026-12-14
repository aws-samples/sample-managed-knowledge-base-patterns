"""Invoke the Pattern 1 agent on AgentCore Runtime and parse its SSE stream.

The call is SigV4-signed with the caller's local AWS credentials, which need
bedrock-agentcore:InvokeAgentRuntime on this Runtime.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Iterator
from typing import Any

import boto3
from botocore.config import Config

READ_TIMEOUT_SECONDS = 300


def new_session_id() -> str:
    # runtimeSessionId must be 33-256 characters.
    return f"northstar-{uuid.uuid4()}"


def parse_sse(lines: Iterable[bytes]) -> Iterator[dict[str, Any]]:
    for line in lines:
        if not line.startswith(b"data: "):
            continue
        event = json.loads(line[6:])
        if isinstance(event, dict):
            yield event
        else:
            yield {"type": "text", "data": str(event)}


def invoke_stream(
    runtime_arn: str, region: str, prompt: str, session_id: str
) -> Iterator[dict[str, Any]]:
    client = boto3.client(
        "bedrock-agentcore",
        region_name=region,
        config=Config(read_timeout=READ_TIMEOUT_SECONDS, retries={"mode": "standard"}),
    )
    response = client.invoke_agent_runtime(
        agentRuntimeArn=runtime_arn,
        runtimeSessionId=session_id,
        contentType="application/json",
        accept="text/event-stream",
        payload=json.dumps({"prompt": prompt}).encode("utf-8"),
    )
    body = response["response"]
    if "text/event-stream" in response.get("contentType", ""):
        yield from parse_sse(body.iter_lines(chunk_size=64))
    else:
        data = json.loads(b"".join(body).decode("utf-8"))
        yield data if isinstance(data, dict) else {"type": "text", "data": str(data)}


def collect(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Drain a stream into its final result event, raising on agent errors."""
    for event in events:
        # The AgentCore SDK reports mid-stream exceptions as an event with an "error" key.
        if event.get("type") == "error" or "error" in event:
            raise RuntimeError(f"agent error: {event.get('message') or event.get('error')}")
        if event.get("type") == "result":
            return event
    raise RuntimeError("agent stream ended without a result event")
