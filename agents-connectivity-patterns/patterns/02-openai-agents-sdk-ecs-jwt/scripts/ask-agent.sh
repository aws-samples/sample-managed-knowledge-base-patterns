#!/usr/bin/env bash
# Layer 3: ask the agent running in the ECS task one question (costs OpenAI usage).
# Uses ECS Exec to run ask_cli.py inside the task and prints its JSON result.
# Usage: scripts/ask-agent.sh "<question>"
set -euo pipefail
source "$(dirname "$0")/lib.sh"
load_config
require_outputs
require_cmd session-manager-plugin
cd "$PATTERN_DIR"
[[ -n "${1:-}" ]] || die 'Usage: scripts/ask-agent.sh "<question>"'

read -r task_id _ < <(running_task)
# ECS Exec passes one command string; keep the question shell-safe inside it.
question="$(printf '%q' "$1")"
aws ecs execute-command --cluster "$(output ClusterName)" --task "$task_id" \
  --container "$(output ContainerName)" --interactive \
  --command "/bin/sh -c '/app/.venv/bin/python src/ask_cli.py ${question}'" 2>&1 \
  | grep -E '^\{' | tail -1
