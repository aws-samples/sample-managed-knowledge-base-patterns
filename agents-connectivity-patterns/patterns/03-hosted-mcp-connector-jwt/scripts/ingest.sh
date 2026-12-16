#!/usr/bin/env bash
# Upload the corpus, run Managed KB ingestion, wait, and record build/ingestion.json.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
load_config
require_outputs
cd "$PATTERN_DIR"
"$PY" scripts/ingest.py "$@"
