"""Provider-costing end-to-end tests against the deployed Pattern 1 stack.

Run with ./test.sh --e2e after ./deploy.sh. Uses your local AWS credentials.
"""

from __future__ import annotations

import httpx
import pytest
from pattern import (
    LATEST_RESULT_PATH,
    PATTERN_ID,
    Question,
    load_questions,
    missing_facts,
    missing_sources,
    region,
    stack_outputs,
    write_json,
)
from runtime_client import collect, invoke_stream, new_session_id

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def outputs() -> dict[str, str]:
    return stack_outputs()


def test_gateway_rejects_unsigned_requests(outputs: dict[str, str]) -> None:
    response = httpx.post(
        outputs["GatewayUrl"],
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        timeout=30,
    )
    assert response.status_code in {401, 403}


@pytest.mark.parametrize("question", load_questions(), ids=lambda q: q.id)
def test_agent_answers_from_the_knowledge_base(question: Question, outputs: dict[str, str]) -> None:
    session_id = new_session_id()
    result = collect(
        invoke_stream(outputs["RuntimeArn"], region(outputs), question.prompt, session_id)
    )

    assert result["tool_name"] == outputs["ToolName"]
    assert result["tool_calls"] >= 1, "agent answered without calling the retrieval tool"
    assert result["grounded"], "answer has no retrieved sources"
    assert missing_facts(result["answer"], question.required_facts) == []
    assert missing_sources(result["sources"], question.expected_sources) == []

    write_json(
        LATEST_RESULT_PATH,
        {
            "pattern": PATTERN_ID,
            "question_id": question.id,
            "answer": result["answer"],
            "sources": result["sources"],
            "tool_name": result["tool_name"],
            "knowledge_base_id": outputs["KnowledgeBaseId"],
            "gateway_id": outputs["GatewayId"],
            "correlation_id": session_id,
            "duration_ms": result["duration_ms"],
        },
    )
