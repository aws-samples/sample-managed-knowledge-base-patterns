#!/usr/bin/env bash
# Remove every Pattern 1 resource: the CloudFormation stack and the Runtime log groups.
set -euo pipefail
source "$(dirname "$0")/scripts/lib.sh"

assume_yes=0
for arg in "$@"; do
  case "$arg" in
    --yes) assume_yes=1 ;;  # CI only
    *) echo "Usage: ./destroy.sh [--yes]" >&2; exit 2 ;;
  esac
done

load_config
cd "$PATTERN_DIR"

stack_exists=1
aws cloudformation describe-stacks --stack-name "$STACK_NAME" >/dev/null 2>&1 || stack_exists=0

runtime_id=""
if [[ "$stack_exists" -eq 1 ]]; then
  runtime_id="$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" \
    --query "Stacks[0].Outputs[?OutputKey=='RuntimeId'].OutputValue | [0]" --output text)"
  [[ "$runtime_id" == "None" ]] && runtime_id=""
elif [[ -f build/stack-outputs.json ]]; then
  runtime_id="$("$PY" -c 'import json;print(json.load(open("build/stack-outputs.json")).get("RuntimeId",""))')"
fi

# Log groups created by services at runtime, outside CloudFormation: the AgentCore
# Runtime logs and the bucket auto-delete Lambda's logs.
log_groups=()
add_log_groups() {
  local group
  while IFS= read -r group; do
    [[ -n "$group" && "$group" != "None" ]] && log_groups+=("$group")
  done < <(aws logs describe-log-groups --log-group-name-prefix "$1" \
    --query 'logGroups[].logGroupName' --output text | tr '\t' '\n')
}
[[ -n "$runtime_id" ]] && add_log_groups "/aws/bedrock-agentcore/runtimes/${runtime_id}"
add_log_groups "/aws/lambda/${STACK_NAME}-"

echo
echo "The following will be permanently deleted:"
if [[ "$stack_exists" -eq 1 ]]; then
  echo "  CloudFormation stack $STACK_NAME and its resources:"
  aws cloudformation describe-stack-resources --stack-name "$STACK_NAME" \
    --query 'StackResources[].[ResourceType, PhysicalResourceId]' --output text \
    | sed 's/^/    /'
  echo "  This includes the corpus bucket and its objects, the Managed KB and its indexed"
  echo "  data, the Gateway and target, the Runtime, and their IAM roles."
else
  echo "  (stack $STACK_NAME not found)"
fi
for group in "${log_groups[@]+"${log_groups[@]}"}"; do
  echo "  Log group $group"
done
echo "  Local state in build/ (stack outputs, ingestion and smoke-test records)"

if [[ "$stack_exists" -eq 0 && ${#log_groups[@]} -eq 0 ]]; then
  echo; echo "Nothing to delete in AWS."
fi

if [[ "$assume_yes" -ne 1 ]]; then
  echo
  read -r -p "Type the stack name ($STACK_NAME) to confirm: " answer
  [[ "$answer" == "$STACK_NAME" ]] || die "Confirmation did not match; nothing was deleted."
fi

if [[ "$stack_exists" -eq 1 ]]; then
  echo "Deleting stack $STACK_NAME (this can take several minutes)"
  aws cloudformation delete-stack --stack-name "$STACK_NAME"
  aws cloudformation wait stack-delete-complete --stack-name "$STACK_NAME" \
    || die "Stack deletion did not complete. Check the CloudFormation console for $STACK_NAME."
fi
for group in "${log_groups[@]+"${log_groups[@]}"}"; do
  aws logs delete-log-group --log-group-name "$group"
  echo "Deleted log group $group"
done
find build -mindepth 1 ! -name .gitkeep -delete

echo
echo "Pattern 1 resources deleted."
echo "Retained (shared by every CDK app in this account and Region, not deleted):"
echo "  - the agent container image in the CDK bootstrap ECR repository"
echo "  - CDK asset files in the CDK bootstrap S3 bucket"
