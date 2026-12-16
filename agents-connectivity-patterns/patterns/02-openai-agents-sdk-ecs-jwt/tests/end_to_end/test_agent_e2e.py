"""End-to-end tests against the deployed Pattern 2 stack. Run with ./test.sh --e2e.

The Gateway check costs no model usage. The agent checks ask the smoke-test questions
twice: once in the ECS task (ECS Exec) and once in the same image run locally with no AWS
credentials. Set E2E_QUESTIONS=all (or a comma-separated list of ids) for more.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any

import httpx
import pytest
from pattern import (
    PATTERN_DIR,
    SMOKE_QUESTION_IDS,
    Question,
    load_questions,
    missing_facts,
    missing_sources,
    stack_outputs,
)

pytestmark = pytest.mark.e2e

HOSTS = {
    "ecs": ["scripts/ask-agent.sh"],
    "local-no-aws-credentials": ["./run-local.sh", "--ask"],
}


def selected_questions() -> list[Question]:
    wanted = os.environ.get("E2E_QUESTIONS", "").strip()
    questions = load_questions()
    if wanted == "all":
        return questions
    ids = [i.strip() for i in wanted.split(",") if i.strip()] or list(SMOKE_QUESTION_IDS)
    return [q for q in questions if q.id in ids]


def ask(command: list[str], question: str) -> dict[str, Any]:
    completed = subprocess.run(  # noqa: S603 - fixed scripts from this repository
        [*command, question],
        cwd=PATTERN_DIR,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    lines = [line for line in completed.stdout.splitlines() if line.startswith("{")]
    assert lines, f"no JSON result (exit {completed.returncode}): {completed.stderr[-500:]}"
    result: dict[str, Any] = json.loads(lines[-1])
    assert "error" not in result, result["error"]
    return result


def test_gateway_rejects_requests_without_a_token() -> None:
    response = httpx.post(
        stack_outputs()["GatewayUrl"],
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Accept": "application/json, text/event-stream"},
        timeout=30,
    )
    assert response.status_code in {401, 403}


@pytest.mark.skipif(not os.environ.get("OPENAI_API_KEY"), reason="OPENAI_API_KEY is not set")
@pytest.mark.parametrize("host", HOSTS, ids=list(HOSTS))
@pytest.mark.parametrize("question", selected_questions(), ids=lambda q: q.id)
def test_agent_answers_through_the_gateway(host: str, question: Question) -> None:
    result = ask(HOSTS[host], question.prompt)
    tool_name = stack_outputs()["ToolName"]

    assert result["tool_calls"], "the agent answered without calling the tool"
    assert all(call["name"] == tool_name for call in result["tool_calls"])
    assert result["grounded"], "no successful tool call returned sources"
    assert missing_facts(result["answer"], question.required_facts) == []
    assert missing_sources(result["sources"], question.expected_sources) == []
