"""Shared helpers for Pattern 2 scripts and tests (operator side, not in the image)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PATTERN_DIR = Path(__file__).resolve().parent.parent
BUILD_DIR = PATTERN_DIR / "build"
# The corpus is shared by all patterns and lives once at the repository root.
CORPUS_DIR = PATTERN_DIR.parents[1] / "corpus"

# Re-exported so scripts work when run directly, not only under pytest.
sys.path.insert(0, str(CORPUS_DIR))
sys.path.insert(0, str(PATTERN_DIR / "agent" / "src"))
import cognito_token  # noqa: E402
import generate_corpus as corpus  # noqa: E402
import retrieval_result  # noqa: E402

__all__ = ["cognito_token", "corpus", "retrieval_result"]

STACK_OUTPUTS_PATH = BUILD_DIR / "stack-outputs.json"
INGESTION_PATH = BUILD_DIR / "ingestion.json"
SMOKE_TEST_PATH = BUILD_DIR / "smoke-test.json"

# One lookup and one cross-document question, per the smoke-test contract.
SMOKE_QUESTION_IDS = ("severity-one", "telemetry-export")


@dataclass(frozen=True)
class Question:
    id: str
    kind: str
    prompt: str
    expected_sources: list[str]
    required_facts: list[dict[str, Any]]


def read_json(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def stack_outputs() -> dict[str, str]:
    if not STACK_OUTPUTS_PATH.exists():
        raise SystemExit("build/stack-outputs.json not found. Run ./deploy.sh first.")
    return {k: str(v) for k, v in read_json(STACK_OUTPUTS_PATH).items()}


def region(outputs: dict[str, str] | None = None) -> str:
    return (outputs or {}).get("Region") or os.environ.get("AWS_REGION") or "us-east-1"


def fetch_token(outputs: dict[str, str], client_output: str, scope_output: str) -> Any:
    """Token for a stack client, using the operator's IAM credentials to read its secret."""
    import boto3
    import httpx

    session = boto3.Session(region_name=region(outputs))
    client_id = outputs[client_output]
    secret = cognito_token.read_client_secret(
        session.client("cognito-idp"), outputs["UserPoolId"], client_id
    )
    with httpx.Client() as http:
        return cognito_token.request_token(
            http, outputs["CognitoDomainUrl"], client_id, secret, outputs[scope_output]
        )


def load_questions() -> list[Question]:
    questions = yaml.safe_load((CORPUS_DIR / "suggested-questions.yaml").read_text("utf-8"))
    answers = yaml.safe_load((CORPUS_DIR / "expected-answers.yaml").read_text("utf-8"))
    facts = {a["id"]: a["required_facts"] for a in answers["answers"]}
    return [
        Question(
            id=q["id"],
            kind=q["kind"],
            prompt=" ".join(q["prompt"].split()),
            expected_sources=list(q["expected_sources"]),
            required_facts=facts[q["id"]],
        )
        for q in questions["questions"]
    ]


def question_by_id(question_id: str) -> Question:
    for question in load_questions():
        if question.id == question_id:
            return question
    raise SystemExit(f"Unknown question id {question_id!r}")


def missing_facts(text: str, required_facts: list[dict[str, Any]]) -> list[str]:
    """Return ids of required facts with no any_of option present in text."""
    lowered = text.lower()
    return [
        fact["id"]
        for fact in required_facts
        if not any(option.lower() in lowered for option in fact["any_of"])
    ]


def missing_sources(found: list[str], expected: list[str]) -> list[str]:
    return [source for source in expected if source not in found]
