#!/usr/bin/env bash
# Run the same agent image on this machine with NO AWS credentials, to show the agent is
# portable: it reaches the Gateway with a JWT only.
#
#   ./run-local.sh                    Streamlit at http://localhost:8501
#   ./run-local.sh --ask "<question>" one question, JSON result on stdout
#
# Your AWS credentials are used only here, before the container starts, to read the
# agent's Cognito client secret. The container receives that secret, the OpenAI key from
# .env, and the stack's public settings. No AWS_* variable or ~/.aws is passed in.
set -euo pipefail
source "$(dirname "$0")/scripts/lib.sh"
load_config
require_outputs
require_docker
cd "$PATTERN_DIR"

mode="ui"
if [[ "${1:-}" == "--ask" ]]; then
  [[ -n "${2:-}" ]] || die 'Usage: ./run-local.sh --ask "<question>"'
  mode="ask"
fi
[[ -n "${OPENAI_API_KEY:-}" ]] || die "OPENAI_API_KEY is not set in .env."

stage_image_inputs
docker build --quiet --platform linux/arm64 -f agent/Dockerfile -t "$LOCAL_IMAGE" . >/dev/null

COGNITO_CLIENT_SECRET="$(aws cognito-idp describe-user-pool-client \
  --user-pool-id "$(output UserPoolId)" --client-id "$(output AgentClientId)" \
  --query 'UserPoolClient.ClientSecret' --output text)"
GATEWAY_URL="$(output GatewayUrl)"
TOOL_NAME="$(output ToolName)"
COGNITO_DOMAIN_URL="$(output CognitoDomainUrl)"
COGNITO_CLIENT_ID="$(output AgentClientId)"
OAUTH_SCOPE="$(output OAuthScope)"
export COGNITO_CLIENT_SECRET GATEWAY_URL TOOL_NAME COGNITO_DOMAIN_URL COGNITO_CLIENT_ID \
  OAUTH_SCOPE OPENAI_API_KEY

# `-e NAME` without a value copies it from this shell, so secrets never appear on the
# command line. Only these names reach the container.
env_args=(-e GATEWAY_URL -e TOOL_NAME -e COGNITO_DOMAIN_URL -e COGNITO_CLIENT_ID
  -e COGNITO_CLIENT_SECRET -e OAUTH_SCOPE -e OPENAI_API_KEY
  -e "OPENAI_MODEL=${OPENAI_MODEL:-gpt-6-luna}" -e OPENAI_AGENTS_DISABLE_TRACING=1
  -e HOST_LABEL=local-container-no-aws-credentials)

if [[ "$mode" == "ask" ]]; then
  exec docker run --rm "${env_args[@]}" "$LOCAL_IMAGE" \
    /app/.venv/bin/python src/ask_cli.py "$2"
fi
port="${STREAMLIT_PORT:-8501}"
echo "Starting the agent container at http://localhost:${port} (no AWS credentials inside)"
# Published on 127.0.0.1 only: nothing else on the network can reach it.
exec docker run --rm -p "127.0.0.1:${port}:8501" "${env_args[@]}" "$LOCAL_IMAGE"
