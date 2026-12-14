"""Unit tests for the transport observer that surfaces Gateway notifications."""

from contextlib import asynccontextmanager
from typing import Any

import anyio
from gateway_client import _observed
from mcp.shared.message import SessionMessage
from mcp.types import JSONRPCMessage, JSONRPCNotification, JSONRPCResponse


def notification(method: str, params: dict[str, Any]) -> SessionMessage:
    return SessionMessage(
        JSONRPCMessage(JSONRPCNotification(jsonrpc="2.0", method=method, params=params))
    )


def response() -> SessionMessage:
    return SessionMessage(JSONRPCMessage(JSONRPCResponse(jsonrpc="2.0", id=1, result={})))


def test_observer_reports_notifications_and_passes_everything_through() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    incoming = [
        notification("notifications/message", {"level": "info", "data": {"step": "Planning"}}),
        notification("notifications/tools/list_changed", {}),
        response(),
    ]

    async def scenario() -> list[SessionMessage | Exception]:
        send, receive = anyio.create_memory_object_stream[SessionMessage | Exception](10)

        @asynccontextmanager
        async def transport() -> Any:
            yield receive, None, lambda: None

        for message in incoming:
            await send.send(message)
        await send.aclose()

        received: list[SessionMessage | Exception] = []
        observer = _observed(transport(), lambda m, p: seen.append((m, p)))
        async with observer as (read, *_), read:
            async for message in read:
                received.append(message)
        return received

    received = anyio.run(scenario)
    assert received == incoming
    assert seen == [("notifications/message", {"level": "info", "data": {"step": "Planning"}})]


def test_observer_errors_do_not_break_the_session() -> None:
    def broken(method: str, params: dict[str, Any]) -> None:
        raise RuntimeError("observer bug")

    async def scenario() -> int:
        send, receive = anyio.create_memory_object_stream[SessionMessage | Exception](10)

        @asynccontextmanager
        async def transport() -> Any:
            yield receive, None, lambda: None

        await send.send(notification("notifications/message", {"data": "x"}))
        await send.aclose()
        count = 0
        async with _observed(transport(), broken) as (read, *_), read:
            async for _message in read:
                count += 1
        return count

    assert anyio.run(scenario) == 1
