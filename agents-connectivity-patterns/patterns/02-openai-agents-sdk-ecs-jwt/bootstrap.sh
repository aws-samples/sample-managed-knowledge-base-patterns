#!/usr/bin/env bash
# Check local tools, create the venv from uv.lock, and seed .env. Creates no cloud resources.
set -euo pipefail
cd "$(dirname "$0")"

missing=0
require() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "MISSING: $1 ($2)" >&2
    missing=1
  fi
}
require uv "https://docs.astral.sh/uv/"
require aws "AWS CLI v2"
require node "Node.js, required by the AWS CDK CLI"
require npx "npm, required to run the AWS CDK CLI"
require docker "Docker, Finch, or Colima, to build the agent image"
require session-manager-plugin "AWS Session Manager plugin, for run-ui.sh and ask-agent.sh"
if [[ "$missing" -ne 0 ]]; then
  echo "Install the missing tools and rerun ./bootstrap.sh." >&2
  exit 1
fi

uv python install 3.12
uv sync --locked --python 3.12

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "Created .env from .env.example. Review it before running ./deploy.sh."
else
  echo ".env already exists; left unchanged."
fi

echo "Bootstrap complete."
