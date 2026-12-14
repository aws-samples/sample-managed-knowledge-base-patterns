"""End-to-end tests against the deployed Pattern 3 stack. Run with ./test.sh --e2e.

The Gateway check costs no model usage. The provider checks call each provider whose API
key is set in .env and skip the others. They run only the two smoke-test questions by
default; set E2E_QUESTIONS=all (or a comma-separated list of ids) for more.
"""

from __future__ import annotations

import os

import httpx
import pytest
from pattern import (
    PROVIDERS,
    SMOKE_QUESTION_IDS,
    Provider,
    Question,
    api_key_configured,
    ask_model,
    fetch_token,
    load_questions,
    missing_facts,
    missing_sources,
    stack_outputs,
)

pytestmark = pytest.mark.e2e


def selected_questions() -> list[Question]:
    wanted = os.environ.get("E2E_QUESTIONS", "").strip()
    questions = load_questions()
    if wanted == "all":
        return questions
    ids = [i.strip() for i in wanted.split(",") if i.strip()] or list(SMOKE_QUESTION_IDS)
    return [q for q in questions if q.id in ids]


@pytest.fixture(scope="module")
def outputs() -> dict[str, str]:
    return stack_outputs()


def test_gateway_rejects_requests_without_a_token(outputs: dict[str, str]) -> None:
    response = httpx.post(
        outputs["GatewayUrl"],
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Accept": "application/json, text/event-stream"},
        timeout=30,
    )
    assert response.status_code in {401, 403}


@pytest.mark.parametrize("chosen", PROVIDERS.values(), ids=lambda p: p.name)
@pytest.mark.parametrize("question", selected_questions(), ids=lambda q: q.id)
def test_provider_answers_through_the_gateway(
    chosen: Provider, question: Question, outputs: dict[str, str]
) -> None:
    if not api_key_configured(chosen):
        pytest.skip(f"{chosen.api_key_env} is not set")
    token = fetch_token(outputs, chosen)
    result = ask_model(outputs, chosen, question.prompt, token.value)

    assert [c.name for c in result.tool_calls], "the model answered without calling the tool"
    assert all(c.name == outputs["ToolName"] for c in result.tool_calls)
    assert result.grounded, "no successful tool call returned sources"
    assert missing_facts(result.answer, question.required_facts) == []
    assert missing_sources(result.sources, question.expected_sources) == []
