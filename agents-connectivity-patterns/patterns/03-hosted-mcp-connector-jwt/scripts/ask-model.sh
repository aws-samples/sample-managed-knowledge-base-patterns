#!/usr/bin/env bash
# Layer 3: ask one question through a provider's hosted MCP connector. Costs provider usage.
# Usage: scripts/ask-model.sh [--provider claude|gemini|openai] [--question <id>]
#        (ids: corpus/suggested-questions.yaml; provider defaults to PROVIDER in .env)
set -euo pipefail
source "$(dirname "$0")/lib.sh"
load_config
require_outputs
cd "$PATTERN_DIR"
"$PY" scripts/ask_model.py "$@"
