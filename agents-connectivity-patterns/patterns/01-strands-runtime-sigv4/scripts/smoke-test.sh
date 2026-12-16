#!/usr/bin/env bash
# Layer diagnostics: ingested corpus, direct Retrieve, then Gateway tools/list and tools/call.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
load_config
require_outputs
cd "$PATTERN_DIR"

echo
echo "== Layer 1: Managed KB (direct Retrieve)"
"$PY" scripts/direct_retrieve.py "$@"
echo
echo "== Layer 2: Gateway (SigV4 tools/list and tools/call)"
"$PY" scripts/gateway_smoke.py "$@"
