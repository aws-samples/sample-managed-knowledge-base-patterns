#!/usr/bin/env bash
# Validate the shared root corpus, or regenerate it with --update.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ ! -x .venv/bin/python ]]; then
  echo "ERROR: .venv not found. Run ./bootstrap.sh first." >&2
  exit 1
fi

.venv/bin/python ../../corpus/generate_corpus.py "$@"
