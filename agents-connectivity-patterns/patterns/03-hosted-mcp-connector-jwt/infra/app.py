"""CDK entry point for Pattern 3. Configuration comes from the environment (.env)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import aws_cdk as cdk

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stack import HostedMcpConnectorJwtStack, PatternConfig  # noqa: E402


def require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"ERROR: {name} is not set. Check .env.")
    return value


def main() -> None:
    app = cdk.App()
    region = require("AWS_REGION")
    config = PatternConfig(
        knowledge_base_name=require("KNOWLEDGE_BASE_NAME"),
        gateway_name=require("GATEWAY_NAME"),
        cognito_domain_prefix=require("COGNITO_DOMAIN_PREFIX"),
    )
    stack = HostedMcpConnectorJwtStack(
        app,
        require("STACK_NAME"),
        config=config,
        env=cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region=region),
        description="Managed KB connectivity pattern 3: model provider hosted MCP connector, JWT",
    )
    cdk.Tags.of(stack).add("Project", "managed-kb-connectivity-patterns")
    cdk.Tags.of(stack).add("Pattern", "03-hosted-mcp-connector-jwt")
    app.synth()


if __name__ == "__main__":
    main()
