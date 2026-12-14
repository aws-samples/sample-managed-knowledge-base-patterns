"""Layer 3: ask a model provider, whose hosted MCP connector calls the Gateway.

Fetches a fresh token from the provider's own Cognito app client, sends one question, and
checks the answer like the end-to-end tests do: required facts, expected sources, and at
least one successful tool call. Costs provider API usage.
"""

from __future__ import annotations

import argparse
import sys

from pattern import (
    LATEST_RESULT_PATH,
    PATTERN_ID,
    PROVIDERS,
    api_key_configured,
    ask_model,
    fetch_token,
    missing_facts,
    missing_sources,
    provider,
    question_by_id,
    stack_outputs,
    write_json,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=sorted(PROVIDERS), help="default: PROVIDER")
    parser.add_argument("--question", default="severity-one", help="question id")
    args = parser.parse_args(argv)

    chosen = provider(args.provider)
    if not api_key_configured(chosen):
        print(f"ERROR: {chosen.api_key_env} is not set. Add it to .env.", file=sys.stderr)
        return 2

    outputs = stack_outputs()
    question = question_by_id(args.question)
    token = fetch_token(outputs, chosen)
    try:
        result = ask_model(outputs, chosen, question.prompt, token.value)
    except Exception as error:
        # Provider SDK and HTTP errors carry a status and a message, not keys or tokens.
        print(f"ERROR from {chosen.label}: {type(error).__name__}: {error}", file=sys.stderr)
        return 1

    facts = missing_facts(result.answer, question.required_facts)
    sources = missing_sources(result.sources, question.expected_sources)
    ok = result.grounded and not facts and not sources
    print(f"Provider : {chosen.label} (Cognito client {outputs[chosen.client_id_output]})")
    print(f"Question : {question.id}: {question.prompt}")
    print(f"Model    : {result.model} ({result.duration_ms} ms, stop={result.stop_reason})")
    for call in result.tool_calls:
        state = "error" if call.is_error else f"sources={call.sources}"
        print(f"Tool call: {call.name} query={call.query!r} {state}")
    print(f"Tokens   : input={result.input_tokens} output={result.output_tokens}")
    print()
    print(result.answer)
    print()
    print(f"{'PASS' if ok else 'FAIL'} {question.id}: grounded={result.grounded}")
    if facts:
        print(f"  missing facts: {facts}")
    if sources:
        print(f"  missing sources: {sources}")

    write_json(
        LATEST_RESULT_PATH,
        {
            "pattern": PATTERN_ID,
            "provider": chosen.name,
            "question_id": question.id,
            "answer": result.answer,
            "sources": result.sources,
            "tool_calls": [call.__dict__ for call in result.tool_calls],
            "model": result.model,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "knowledge_base_id": outputs["KnowledgeBaseId"],
            "gateway_id": outputs["GatewayId"],
            "duration_ms": result.duration_ms,
        },
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
