#!/usr/bin/env bash
# Open the Streamlit UI running in the ECS task, through an SSM port forward (ECS Exec).
# The task has no inbound rule and no load balancer: this tunnel is the only way in, and
# opening it requires IAM permission for ssm:StartSession on the task.
set -euo pipefail
source "$(dirname "$0")/scripts/lib.sh"
load_config
require_outputs
require_cmd session-manager-plugin
cd "$PATTERN_DIR"

read -r task_id runtime_id < <(running_task)
port="${STREAMLIT_PORT:-8501}"
echo "Forwarding localhost:${port} to the agent task ${task_id}"
echo "Open http://localhost:${port} and press Ctrl+C here to close the tunnel."
exec aws ssm start-session \
  --target "ecs:$(output ClusterName)_${task_id}_${runtime_id}" \
  --document-name AWS-StartPortForwardingSession \
  --parameters "portNumber=$(output StreamlitPort),localPortNumber=${port}"
