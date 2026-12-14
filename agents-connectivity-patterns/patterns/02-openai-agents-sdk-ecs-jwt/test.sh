#!/usr/bin/env bash
# Format, lint, type-check, and run unit and contract tests. --e2e adds OpenAI-costing tests
# against the deployed stack: the ECS task and the local container with no AWS credentials.
set -euo pipefail
cd "$(dirname "$0")"

e2e=0
for arg in "$@"; do
  case "$arg" in
    --e2e) e2e=1 ;;
    *) echo "Usage: ./test.sh [--e2e]" >&2; exit 2 ;;
  esac
done

if [[ ! -x .venv/bin/python ]]; then
  echo "ERROR: .venv not found. Run ./bootstrap.sh first." >&2
  exit 1
fi

# ../../corpus is the shared corpus generator; lint it with this pattern's settings.
uv run --locked ruff format --check --config pyproject.toml . ../../corpus
uv run --locked ruff check --config pyproject.toml . ../../corpus
uv run --locked mypy scripts agent/src infra tests ../../corpus/generate_corpus.py
uv run --locked pytest tests/unit tests/contract

if [[ "$e2e" -eq 1 ]]; then
  echo "Running end-to-end tests against the deployed Pattern 2 stack."
  echo "Gateway checks cost no model usage; agent questions use your OPENAI_API_KEY."
  # Load .env for OPENAI_* settings; AWS credentials stay in the terminal.
  set -a
  # shellcheck disable=SC1091
  [[ -f .env ]] && source .env
  set +a
  uv run --locked pytest -o addopts="" -m e2e tests/end_to_end
fi
