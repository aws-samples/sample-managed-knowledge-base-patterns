"""Write the agent's two secrets to Secrets Manager, outside CloudFormation.

- The Cognito client secret, read from Cognito with the operator's IAM credentials.
- OPENAI_API_KEY from .env.

Values go straight from this process to Secrets Manager; they are never printed, logged,
or passed on a command line. Exits 0 if a value changed (the task must restart), 3 if
both were already up to date.
"""

from __future__ import annotations

import os
import sys
from typing import Any

import boto3
from pattern import cognito_token, region, stack_outputs


def put_if_changed(client: Any, arn: str, value: str, label: str) -> bool:
    if client.get_secret_value(SecretId=arn)["SecretString"] == value:
        print(f"{label}: up to date")
        return False
    client.put_secret_value(SecretId=arn, SecretString=value)
    print(f"{label}: written to Secrets Manager")
    return True


def main() -> int:
    outputs = stack_outputs()
    session = boto3.Session(region_name=region(outputs))
    secrets = session.client("secretsmanager")
    changed = put_if_changed(
        secrets,
        outputs["CognitoSecretArn"],
        cognito_token.read_client_secret(
            session.client("cognito-idp"), outputs["UserPoolId"], outputs["AgentClientId"]
        ),
        "Cognito client secret",
    )
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if key:
        changed |= put_if_changed(secrets, outputs["OpenAiKeySecretArn"], key, "OpenAI key")
    else:
        print("OPENAI_API_KEY is not set in .env; the agent cannot answer until it is.")
    return 0 if changed else 3


if __name__ == "__main__":
    sys.exit(main())
