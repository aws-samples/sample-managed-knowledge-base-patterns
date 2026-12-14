# Shared helpers for Pattern 2 shell scripts. Source this file; do not execute it.
# shellcheck shell=bash

PATTERN_NAME="02-openai-agents-sdk-ecs-jwt"
LOCAL_IMAGE="mkb-pattern2-agent:local"
PATTERN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$PATTERN_DIR/.venv/bin/python"
DEFAULT_REGION="us-east-1"

# Pinned AWS CDK CLI, run through npx so no global install is needed.
CDK_CLI_VERSION="2.1148.0"
cdk() { npx --yes "aws-cdk@${CDK_CLI_VERSION}" "$@"; }

# ---------------------------------------------------------------------------
# Pretty printing
# ---------------------------------------------------------------------------
say()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✔\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m! %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m✘ %s\033[0m\n' "$*" >&2; exit 1; }

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "Required command not found on PATH: $1"
}

# ---------------------------------------------------------------------------
# Configuration and AWS target
# ---------------------------------------------------------------------------
# Load .env, resolve the AWS target from the terminal's credentials, and print it.
# Credentials are never read from .env: whatever `aws sts get-caller-identity`
# returns in this terminal (exported keys, AWS_PROFILE, SSO, default profile) is used.
load_config() {
  require_cmd aws
  [[ -x "$PY" ]] || die ".venv not found. Run ./bootstrap.sh first."
  [[ -f "$PATTERN_DIR/.env" ]] || die ".env not found. Run ./bootstrap.sh first."

  local terminal_region="${AWS_REGION:-${AWS_DEFAULT_REGION:-}}"
  local terminal_profile="${AWS_PROFILE:-}"
  set -a
  # shellcheck disable=SC1091
  source "$PATTERN_DIR/.env"
  set +a
  # Credentials always come from the terminal; ignore any AWS_PROFILE left in .env.
  if [[ -n "$terminal_profile" ]]; then export AWS_PROFILE="$terminal_profile"; else unset AWS_PROFILE; fi

  # Region: .env > terminal AWS_REGION > `aws configure get region` > us-east-1.
  AWS_REGION="${AWS_REGION:-$terminal_region}"
  if [[ -z "$AWS_REGION" ]]; then
    AWS_REGION="$(aws configure get region 2>/dev/null || true)"
  fi
  if [[ -z "$AWS_REGION" ]]; then
    AWS_REGION="$DEFAULT_REGION"
    warn "AWS_REGION not set; defaulting to $DEFAULT_REGION"
  fi
  export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"

  local name
  for name in STACK_NAME KNOWLEDGE_BASE_NAME GATEWAY_NAME COGNITO_DOMAIN_PREFIX; do
    [[ -n "${!name:-}" ]] || die "$name is not set in .env"
  done
  # Cognito domain prefixes: lowercase letters, digits, hyphens; the account ID is appended.
  [[ "$COGNITO_DOMAIN_PREFIX" =~ ^[a-z0-9]([a-z0-9-]{0,48}[a-z0-9])?$ ]] \
    || die "COGNITO_DOMAIN_PREFIX must be lowercase letters, digits, and hyphens"
  [[ "$COGNITO_DOMAIN_PREFIX" =~ (aws|amazon|cognito) ]] \
    && die "COGNITO_DOMAIN_PREFIX must not contain 'aws', 'amazon', or 'cognito'"

  local identity
  identity="$(aws sts get-caller-identity --query '[Account, Arn]' --output text 2>/dev/null)" \
    || die "Could not determine the AWS account. Verify your credentials with 'aws sts get-caller-identity'."
  AWS_ACCOUNT_ID="${identity%%$'\t'*}"
  AWS_CALLER_ARN="${identity#*$'\t'}"
  [[ -n "$AWS_ACCOUNT_ID" && "$AWS_ACCOUNT_ID" != "None" ]] \
    || die "Could not determine the AWS account. Verify your credentials with 'aws sts get-caller-identity'."

  # CDK reads these.
  export AWS_ACCOUNT_ID CDK_DEFAULT_ACCOUNT="$AWS_ACCOUNT_ID" CDK_DEFAULT_REGION="$AWS_REGION"

  # deploy.sh prints the target once and exports this so its step scripts stay quiet.
  [[ "${MKB_TARGET_PRINTED:-}" == "1" ]] && return 0
  say "Deployment target"
  printf '   Pattern     : %s\n' "$PATTERN_NAME"
  printf '   AWS account : %s\n' "$AWS_ACCOUNT_ID"
  printf '   AWS identity: %s\n' "$AWS_CALLER_ARN"
  printf '   AWS profile : %s\n' "${AWS_PROFILE:-<default credential chain>}"
  printf '   AWS region  : %s\n' "$AWS_REGION"
  printf '   Stack       : %s\n' "$STACK_NAME"
}

require_outputs() {
  [[ -f "$PATTERN_DIR/build/stack-outputs.json" ]] \
    || die "build/stack-outputs.json not found. Run ./deploy.sh first."
}

# ---------------------------------------------------------------------------
# Agent image
# ---------------------------------------------------------------------------
require_docker() {
  require_cmd docker
  docker info >/dev/null 2>&1 || die "Docker is not running. Start Docker, Finch, or Colima first."
}

# The image shows the suggested questions; copy them from the shared corpus into the
# build context (ignored by git).
stage_image_inputs() {
  cp "$PATTERN_DIR/../../corpus/suggested-questions.yaml" "$PATTERN_DIR/agent/src/"
}

output() {
  "$PY" -c "import json,sys; print(json.load(open('build/stack-outputs.json'))[sys.argv[1]])" "$1"
}

# First running task of the service, as "<task id> <runtime id>" for ECS Exec targets.
running_task() {
  local cluster service task_arn
  cluster="$(output ClusterName)"
  service="$(output ServiceName)"
  task_arn="$(aws ecs list-tasks --cluster "$cluster" --service-name "$service" \
    --desired-status RUNNING --query 'taskArns[0]' --output text)"
  [[ -n "$task_arn" && "$task_arn" != "None" ]] || die "No running task for $service. Check ./deploy.sh output."
  aws ecs describe-tasks --cluster "$cluster" --tasks "$task_arn" \
    --query "tasks[0].[taskArn, containers[?name=='$(output ContainerName)'].runtimeId | [0]]" \
    --output text | awk '{n=split($1,a,"/"); print a[n], $2}'
}
