#!/usr/bin/env bash
# Layer diagnostics that cost no model usage: ingested corpus and direct Retrieve, then the
# Gateway with a Cognito JWT (rejections, tools/list, tools/call). OpenAI is not called.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
load_config
require_outputs
cd "$PATTERN_DIR"

echo
echo "== Layer 1: Managed KB (direct Retrieve)"
"$PY" scripts/direct_retrieve.py "$@"
echo
echo "== Layer 2: Gateway (Cognito JWT, tools/list and tools/call)"
"$PY" scripts/gateway_smoke.py "$@"
