"""MCP client for the Pattern 1 Gateway, signed with SigV4 using the Runtime role."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

import anyio
from mcp.shared.message import SessionMessage
from mcp.types import JSONRPCNotification
from mcp_proxy_for_aws.client import aws_iam_streamablehttp_client
from strands.tools.mcp import MCPClient

GATEWAY_SIGNING_SERVICE = "bedrock-agentcore"
# AgenticRetrieveStream plans and iterates server-side, so allow well over the 30 s default.
GATEWAY_TIMEOUT_SECONDS = 180
OBSERVED_METHODS = {"notifications/message", "notifications/progress"}

NotificationHandler = Callable[[str, dict[str, Any]], None]
logger = logging.getLogger("northstar.gateway")


def _notify(message: SessionMessage, on_notification: NotificationHandler) -> None:
    root = message.message.root
    if isinstance(root, JSONRPCNotification) and root.method in OBSERVED_METHODS:
        try:
            on_notification(root.method, dict(root.params or {}))
        except Exception:  # an observer must never break the MCP session
            logger.exception("notification observer failed")


@asynccontextmanager
async def _observed(
    transport: AbstractAsyncContextManager[Any], on_notification: NotificationHandler
) -> AsyncIterator[Any]:
    """Pass every message through to Strands, reporting Gateway notifications on the way.

    Strands ignores MCP logging and progress notifications, which is where the Managed KB
    connector streams its retrieval trace. Observing the transport surfaces them without
    changing what Strands receives.
    """
    async with transport as (read_stream, write_stream, *rest):
        send, receive = anyio.create_memory_object_stream[SessionMessage | Exception](0)

        async def pump() -> None:
            async with send:
                try:
                    async for message in read_stream:
                        if isinstance(message, SessionMessage):
                            _notify(message, on_notification)
                        await send.send(message)
                except (anyio.BrokenResourceError, anyio.ClosedResourceError):
                    pass  # the session closed its end

        async with anyio.create_task_group() as task_group:
            task_group.start_soon(pump)
            try:
                yield (receive, write_stream, *rest)
            finally:
                task_group.cancel_scope.cancel()


def gateway_client(
    gateway_url: str | None = None,
    region: str | None = None,
    on_notification: NotificationHandler | None = None,
) -> MCPClient:
    url = gateway_url or os.environ["GATEWAY_URL"]
    signing_region = region or os.environ["GATEWAY_REGION"]

    def transport() -> AbstractAsyncContextManager[Any]:
        # No credentials argument: boto3's default chain resolves the Runtime execution role.
        base = aws_iam_streamablehttp_client(
            endpoint=url,
            aws_service=GATEWAY_SIGNING_SERVICE,
            aws_region=signing_region,
            timeout=GATEWAY_TIMEOUT_SECONDS,
        )
        return _observed(base, on_notification) if on_notification else base

    return MCPClient(transport, startup_timeout=30)
