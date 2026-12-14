"""Shared helpers for Pattern 3 scripts, tests, and the Streamlit app."""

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

# Re-exported so scripts work when run directly, not only under pytest:
# `from pattern import corpus, retrieval_result`.
sys.path.insert(0, str(CORPUS_DIR))
sys.path.insert(0, str(PATTERN_DIR / "app" / "src"))
import claude_client  # noqa: E402
import cognito_token  # noqa: E402
import gemini_client  # noqa: E402
import generate_corpus as corpus  # noqa: E402
import hosted_mcp  # noqa: E402
import openai_client  # noqa: E402
import retrieval_result  # noqa: E402

__all__ = [
    "claude_client",
    "cognito_token",
    "corpus",
    "gemini_client",
    "hosted_mcp",
    "openai_client",
    "retrieval_result",
]


@dataclass(frozen=True)
class Provider:
    name: str
    label: str
    api_key_env: str
    model_env: str
    default_model: str
    # Stack output holding this provider's own Cognito app client ID.
    client_id_output: str


# Small models keep the provider-costing tests cheap; any model with hosted MCP works.
PROVIDERS = {
    "claude": Provider(
        "claude",
        "Claude",
        "ANTHROPIC_API_KEY",
        "CLAUDE_MODEL",
        "claude-haiku-4-5-20251001",
        "ClaudeClientId",
    ),
    "gemini": Provider(
        "gemini",
        "Gemini",
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "gemini-3.5-flash-lite",
        "GeminiClientId",
    ),
    "openai": Provider(
        "openai", "OpenAI", "OPENAI_API_KEY", "OPENAI_MODEL", "gpt-6-luna", "OpenAIClientId"
    ),
}
DEFAULT_PROVIDER = "claude"

STACK_OUTPUTS_PATH = BUILD_DIR / "stack-outputs.json"
INGESTION_PATH = BUILD_DIR / "ingestion.json"
SMOKE_TEST_PATH = BUILD_DIR / "smoke-test.json"
LATEST_RESULT_PATH = BUILD_DIR / "latest-result.json"

PATTERN_ID = "hosted-mcp-connector"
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


def provider(name: str | None = None) -> Provider:
    chosen = (name or os.environ.get("PROVIDER", "") or DEFAULT_PROVIDER).strip().lower()
    if chosen not in PROVIDERS:
        raise SystemExit(f"Unknown provider {chosen!r}; use one of {sorted(PROVIDERS)}")
    return PROVIDERS[chosen]


def model(chosen: Provider) -> str:
    return os.environ.get(chosen.model_env, "").strip() or chosen.default_model


def api_key_configured(chosen: Provider) -> bool:
    """Whether the provider's API key is set, without exposing its value."""
    return bool(os.environ.get(chosen.api_key_env, "").strip())


def fetch_token(outputs: dict[str, str], chosen: Provider) -> cognito_token.AccessToken:
    import boto3

    session = boto3.Session(region_name=region(outputs))
    return cognito_token.fetch_access_token(session, outputs, outputs[chosen.client_id_output])


def ask_model(
    outputs: dict[str, str], chosen: Provider, question: str, token: str
) -> hosted_mcp.AskResult:
    """Send one question to the provider, which calls the Gateway with `token`."""
    args = (question, outputs["GatewayUrl"], token, outputs["ToolName"], model(chosen))
    api_key = os.environ[chosen.api_key_env].strip()
    if chosen.name == "claude":
        import anthropic

        return claude_client.ask(anthropic.Anthropic(api_key=api_key), *args)
    import httpx

    with httpx.Client() as http:
        if chosen.name == "gemini":
            return gemini_client.ask(http, api_key, *args)
        return openai_client.ask(http, api_key, *args)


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
