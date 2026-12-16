"""Layer 2 diagnostic: call the Pattern 2 Gateway over MCP with the agent's Cognito JWT,
without OpenAI, and check that requests without a valid token are rejected."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import timedelta
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.types import LoggingMessageNotificationParams
from pattern import (
    SMOKE_QUESTION_IDS,
    SMOKE_TEST_PATH,
    fetch_token,
    missing_facts,
    missing_sources,
    question_by_id,
    read_json,
    retrieval_result,
    stack_outputs,
    write_json,
)

CALL_TIMEOUT = timedelta(seconds=180)
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "pattern2-smoke", "version": "1"},
    },
}


def schema_mentions(schema: Any, needle: str) -> bool:
    return needle.lower() in json.dumps(schema).lower()


def result_shape(result: dict[str, Any]) -> dict[str, Any]:
    content = result.get("content") or []
    return {
        "keys": sorted(result),
        "content_types": [item.get("type") for item in content if isinstance(item, dict)],
        "has_structured_content": result.get("structuredContent") is not None,
    }


def check_rejections(gateway_url: str, cases: dict[str, str | None]) -> list[str]:
    """The Gateway must refuse each case (label -> Authorization header, None = absent)."""
    failures: list[str] = []
    for label, authorization in cases.items():
        headers = {"Authorization": authorization} if authorization else {}
        response = httpx.post(
            gateway_url,
            json=INITIALIZE,
            headers={"Accept": "application/json, text/event-stream", **headers},
            timeout=30,
        )
        if response.status_code in {401, 403}:
            print(f"PASS rejects {label}: HTTP {response.status_code}")
        else:
            print(f"FAIL rejects {label}: HTTP {response.status_code}")
            failures.append(f"accepted request with {label}")
    return failures


async def run(question_ids: list[str]) -> int:
    outputs = stack_outputs()
    tool_name = outputs["ToolName"]
    report: dict[str, Any] = {"gateway_id": outputs["GatewayId"], "tool_name": tool_name}
    failures = check_rejections(
        outputs["GatewayUrl"],
        {"no token": None, "malformed token": "Bearer not-a-valid-jwt"},
    )
    notifications: list[str] = []

    token = fetch_token(outputs, "AgentClientId", "OAuthScope")
    report["token"] = {"scope": token.scope, "expires_in": token.expires_in}
    print(f"PASS token: scope={token.scope} expires_in={token.expires_in}s")

    # A real Cognito token from the same pool, but for a client and scope the Gateway does
    # not allow. It must be rejected like a forged one.
    probe = fetch_token(outputs, "ProbeClientId", "ProbeScope")
    failures += check_rejections(
        outputs["GatewayUrl"], {"other client and scope": f"Bearer {probe.value}"}
    )

    async def on_log(params: LoggingMessageNotificationParams) -> None:
        notifications.append(params.level)

    async with (
        streamablehttp_client(
            outputs["GatewayUrl"],
            headers={"Authorization": f"Bearer {token.value}"},
            timeout=CALL_TIMEOUT.total_seconds(),
        ) as (read, write, _),
        ClientSession(read, write, logging_callback=on_log) as session,
    ):
        await session.initialize()

        tools = (await session.list_tools()).tools
        names = sorted(tool.name for tool in tools)
        report["tools"] = names
        if names != [tool_name]:
            failures.append(f"tools/list returned {names}, expected only {tool_name}")
            print(f"FAIL tools/list: {names}")
        else:
            print(f"PASS tools/list: {names}")
        for tool in tools:
            if schema_mentions(tool.inputSchema, "knowledgeBaseId"):
                failures.append(f"{tool.name} input schema exposes knowledgeBaseId")
                print(f"FAIL schema: {tool.name} exposes knowledgeBaseId to the model")
        if tool_name not in names:
            return finish(report, failures)

        report["questions"] = []
        for question_id in question_ids:
            question = question_by_id(question_id)
            notifications.clear()
            result = await session.call_tool(
                tool_name,
                {"messages": [{"role": "user", "content": {"text": question.prompt}}]},
                read_timeout_seconds=CALL_TIMEOUT,
            )
            raw = result.model_dump(by_alias=True, exclude_none=True)
            summary = retrieval_result.summarize(raw)
            facts = missing_facts(summary.generated_answer or "", question.required_facts)
            sources = missing_sources(summary.sources, question.expected_sources)
            ok = not result.isError and bool(summary.sources) and not facts and not sources
            report["questions"].append(
                {
                    "question_id": question.id,
                    "passed": ok,
                    "is_error": bool(result.isError),
                    "sources": summary.sources,
                    "citation_count": summary.citation_count,
                    "missing_facts": facts,
                    "missing_sources": sources,
                    "trace_notifications": len(notifications),
                    "result_shape": result_shape(raw),
                }
            )
            status = "PASS" if ok else "FAIL"
            print(
                f"{status} tools/call {question.id}: sources={summary.sources} "
                f"citations={summary.citation_count} trace_events={len(notifications)}"
            )
            if facts:
                print(f"  missing facts in generated answer: {facts}")
            if sources:
                print(f"  missing expected sources: {sources}")
            if not ok:
                failures.append(question.id)

    return finish(report, failures)


def finish(report: dict[str, Any], failures: list[str]) -> int:
    report["passed"] = not failures
    smoke = read_json(SMOKE_TEST_PATH) if SMOKE_TEST_PATH.exists() else {}
    smoke["gateway"] = report
    write_json(SMOKE_TEST_PATH, smoke)
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question", action="append", help="question id (repeatable)")
    args = parser.parse_args(argv)
    return asyncio.run(run(args.question or list(SMOKE_QUESTION_IDS)))


if __name__ == "__main__":
    sys.exit(main())
