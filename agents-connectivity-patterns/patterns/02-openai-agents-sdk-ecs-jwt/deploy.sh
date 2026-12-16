#!/usr/bin/env bash
# deploy.sh
#
# One-command deployment for Pattern 2 (OpenAI Agents SDK on ECS Fargate with a JWT).
# Uses the AWS credentials of this terminal, whatever `aws sts get-caller-identity`
# returns. Reads pattern settings from .env (created by ./bootstrap.sh), then runs:
#
#   1. Validate the shared corpus
#   2. cdk bootstrap (idempotent)        (skippable: --skip-bootstrap)
#   3. cdk deploy (builds the agent image) + write build/stack-outputs.json
#      + write the Cognito secret and OPENAI_API_KEY to Secrets Manager, wait for the task
#   4. Upload and ingest the corpus      (skippable: --skip-ingest)
#   5. Smoke test, layer by layer        (skippable: --skip-smoke)
#
# Idempotent: rerun after any failure. Deploys only this pattern's resources. Never calls
# OpenAI: the smoke test uses a local MCP client with the agent's JWT.
#
# Flags:
#   --skip-bootstrap     skip cdk bootstrap (account/Region already bootstrapped)
#   --skip-ingest        stop after cdk deploy (also skips the smoke test)
#   --skip-smoke         skip the smoke test
#   --yes                do not prompt for IAM/security changes (CI only)
#   -h, --help           show this help

set -euo pipefail

source "$(dirname "$0")/scripts/lib.sh"
cd "$PATTERN_DIR"

usage() {
  sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'
}

# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------
RUN_BOOTSTRAP=1
RUN_INGEST=1
RUN_SMOKE=1
APPROVAL="broadening"

while [[ "$#" -gt 0 ]]; do
  case "$1" in
    --skip-bootstrap) RUN_BOOTSTRAP=0; shift ;;
    --skip-ingest)    RUN_INGEST=0; RUN_SMOKE=0; shift ;;
    --skip-smoke)     RUN_SMOKE=0; shift ;;
    --yes)            APPROVAL="never"; shift ;;
    -h|--help)        usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

require_cmd npx
require_docker

# ---------------------------------------------------------------------------
# Phase 0: config and AWS target (prints account, identity, Region, stack)
# ---------------------------------------------------------------------------
load_config
export MKB_TARGET_PRINTED=1

# ---------------------------------------------------------------------------
# Phase 1: corpus
# ---------------------------------------------------------------------------
say "Phase 1/5  Validating corpus"
scripts/generate-corpus.sh
ok "Corpus valid"

# ---------------------------------------------------------------------------
# Phase 2 + 3: CDK bootstrap + deploy
# ---------------------------------------------------------------------------
if [[ "$RUN_BOOTSTRAP" -eq 1 ]]; then
  say "Phase 2/5  cdk bootstrap (idempotent)"
  cdk bootstrap "aws://${AWS_ACCOUNT_ID}/${AWS_REGION}"
  ok "Bootstrap complete"
else
  say "Phase 2/5  cdk bootstrap (skipped)"
fi

say "Phase 3/5  cdk deploy ($STACK_NAME, builds the agent image)"
mkdir -p build
stage_image_inputs
cdk deploy "$STACK_NAME" --require-approval "$APPROVAL" --outputs-file build/cdk-outputs.json
"$PY" scripts/stack_outputs.py

# Secrets are written here, never through CloudFormation. ECS reads secrets only when a
# task starts, so a changed value needs a new task.
set +e
"$PY" scripts/put_secrets.py
secrets_status=$?
set -e
[[ "$secrets_status" -eq 0 || "$secrets_status" -eq 3 ]] || die "Could not write the agent secrets."
if [[ "$secrets_status" -eq 0 ]]; then
  echo "Restarting the agent task so it picks up the secrets"
  aws ecs update-service --cluster "$(output ClusterName)" --service "$(output ServiceName)" \
    --force-new-deployment >/dev/null
fi
echo "Waiting for the agent service to be stable"
aws ecs wait services-stable --cluster "$(output ClusterName)" --services "$(output ServiceName)"
ok "Stack deployed, agent task running"

# ---------------------------------------------------------------------------
# Phase 4: ingest
# ---------------------------------------------------------------------------
if [[ "$RUN_INGEST" -eq 1 ]]; then
  say "Phase 4/5  Uploading and ingesting the corpus"
  scripts/ingest.sh --if-changed
  ok "Corpus ingested"
else
  say "Phase 4/5  Ingestion (skipped)"
fi

# ---------------------------------------------------------------------------
# Phase 5: smoke test
# ---------------------------------------------------------------------------
if [[ "$RUN_SMOKE" -eq 1 ]]; then
  say "Phase 5/5  Smoke test (direct Retrieve, then Gateway with a Cognito JWT)"
  scripts/smoke-test.sh
  ok "Smoke test passed"
else
  say "Phase 5/5  Smoke test (skipped)"
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
say "Done"
"$PY" - <<'PY'
import json, pathlib
build = pathlib.Path("build")
out = json.loads((build / "stack-outputs.json").read_text())
keys = ["StackName", "KnowledgeBaseId", "GatewayUrl", "ToolName"]
keys += sorted(k for k in out if k.endswith("ClientId"))
for key in keys:
    print(f"   {key:<16}: {out.get(key, '-')}")
ing = build / "ingestion.json"
if ing.exists():
    data = json.loads(ing.read_text())
    print(f"   {'Ingestion':<16}: {data['ingestion_job_id']} ({data['status']})")
PY
echo
echo "  Next: ./run-ui.sh (UI through an SSM tunnel), scripts/ask-agent.sh, or ./run-local.sh"
