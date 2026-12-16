#!/usr/bin/env bash
# Start the local Streamlit test console for Pattern 3 (asks a provider; needs its API key).
set -euo pipefail
source "$(dirname "$0")/scripts/lib.sh"
load_config
require_outputs
cd "$PATTERN_DIR"

"$PY" - <<'PY' || die "Corpus is not ingested at the current version. Run ./deploy.sh first."
import json, pathlib, sys
sys.path.insert(0, "scripts")
from pattern import corpus as gc
ing = pathlib.Path("build/ingestion.json")
out = json.loads(pathlib.Path("build/stack-outputs.json").read_text())
ok = ing.exists() and (d := json.loads(ing.read_text()))["status"] == "COMPLETE" \
    and d["knowledge_base_id"] == out["KnowledgeBaseId"] \
    and d["manifest_sha256"] == gc.manifest_hash(gc.MANIFEST_PATH.read_text())
sys.exit(0 if ok else 1)
PY

port="${STREAMLIT_PORT:-8501}"
echo "Starting Streamlit at http://localhost:${port}"
exec .venv/bin/streamlit run ui/streamlit_app.py \
  --server.port "$port" --server.address 127.0.0.1 --server.headless true \
  --browser.gatherUsageStats false
