"""Contract tests on the synthesized Pattern 2 template: the security and portability rules."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra"))

from stack import (  # noqa: E402
    OAUTH_SCOPE,
    SECRET_PLACEHOLDER,
    STREAMLIT_PORT,
    OpenAiAgentsEcsJwtStack,
    PatternConfig,
)

CONFIG = PatternConfig(
    knowledge_base_name="northstar-openai-ecs-kb",
    gateway_name="northstar-openai-ecs-gateway",
    cognito_domain_prefix="northstar-agent-tokens",
    openai_model="gpt-6-luna",
)


@pytest.fixture(scope="module")
def template() -> dict[str, Any]:
    app = cdk.App()
    stack = OpenAiAgentsEcsJwtStack(
        app,
        "TestStack",
        config=CONFIG,
        env=cdk.Environment(account="123456789012", region="us-east-1"),
    )
    return dict(Template.from_stack(stack).to_json())


def resources(template: dict[str, Any], type_name: str) -> list[dict[str, Any]]:
    return [r for r in template["Resources"].values() if r["Type"] == type_name]


def one(template: dict[str, Any], type_name: str) -> dict[str, Any]:
    found = resources(template, type_name)
    assert len(found) == 1, f"expected one {type_name}, found {len(found)}"
    properties: dict[str, Any] = found[0]["Properties"]
    return properties


def logical_ids(template: dict[str, Any], type_name: str) -> list[str]:
    return sorted(str(k) for k, r in template["Resources"].items() if r["Type"] == type_name)


def role_statements(template: dict[str, Any], role_logical_id: str) -> list[dict[str, Any]]:
    statements: list[dict[str, Any]] = []
    for resource in template["Resources"].values():
        if resource["Type"] != "AWS::IAM::Policy":
            continue
        if {"Ref": role_logical_id} in resource["Properties"]["Roles"]:
            statements += resource["Properties"]["PolicyDocument"]["Statement"]
    return statements


def actions(statement: dict[str, Any]) -> list[str]:
    value = statement["Action"]
    return value if isinstance(value, list) else [value]


def task_definition(template: dict[str, Any]) -> dict[str, Any]:
    return one(template, "AWS::ECS::TaskDefinition")


def role_id(reference: Any) -> str:
    return str(reference["Fn::GetAtt"][0])


# --- Managed KB and Gateway -------------------------------------------------------------


def test_knowledge_base_uses_managed_embedding_only(template: dict[str, Any]) -> None:
    kb = one(template, "AWS::Bedrock::KnowledgeBase")
    assert kb["KnowledgeBaseConfiguration"]["Type"] == "MANAGED"
    assert "StorageConfiguration" not in kb


def test_gateway_requires_the_agent_client_and_scope(template: dict[str, Any]) -> None:
    gateway = one(template, "AWS::BedrockAgentCore::Gateway")
    assert gateway["AuthorizerType"] == "CUSTOM_JWT"
    jwt = gateway["AuthorizerConfiguration"]["CustomJWTAuthorizer"]
    clients = {
        key: r["Properties"]["ClientName"]
        for key, r in template["Resources"].items()
        if r["Type"] == "AWS::Cognito::UserPoolClient"
    }
    allowed = [clients[ref["Ref"]] for ref in jwt["AllowedClients"]]
    assert allowed == ["openai-agents-app"]
    assert jwt["AllowedScopes"] == [OAUTH_SCOPE]


def test_probe_client_exists_but_is_not_allowed(template: dict[str, Any]) -> None:
    clients = resources(template, "AWS::Cognito::UserPoolClient")
    names = sorted(c["Properties"]["ClientName"] for c in clients)
    assert names == ["openai-agents-app", "rejection-probe"]
    for client in clients:
        props = client["Properties"]
        assert props["AllowedOAuthFlows"] == ["client_credentials"]
        assert props["AccessTokenValidity"] == 5
        assert props.get("ExplicitAuthFlows", []) == []


def test_target_exposes_only_agentic_retrieve_stream(template: dict[str, Any]) -> None:
    target = one(template, "AWS::BedrockAgentCore::GatewayTarget")
    connector = target["TargetConfiguration"]["Mcp"]["Connector"]
    assert connector["Enabled"] == ["AgenticRetrieveStream"]
    entry = connector["Configurations"][0]
    assert "ParameterOverrides" not in entry


# --- Portability: the container has no AWS path to the Gateway --------------------------


def test_task_role_cannot_invoke_gateway_or_read_the_kb(template: dict[str, Any]) -> None:
    task_role = role_id(task_definition(template)["TaskRoleArn"])
    granted = {a for s in role_statements(template, task_role) for a in actions(s)}
    assert not any(a.startswith(("bedrock-agentcore:", "bedrock:")) for a in granted)
    assert not any(a == "*" or a.endswith(":*") for a in granted)
    # Only what ECS Exec needs: SSM messages for the tunnel and logs for the session.
    assert granted <= {
        "ssmmessages:CreateControlChannel",
        "ssmmessages:CreateDataChannel",
        "ssmmessages:OpenControlChannel",
        "ssmmessages:OpenDataChannel",
        "logs:CreateLogStream",
        "logs:DescribeLogGroups",
        "logs:DescribeLogStreams",
        "logs:PutLogEvents",
    }


def test_secrets_are_read_by_the_execution_role_only(template: dict[str, Any]) -> None:
    td = task_definition(template)
    task_role = role_id(td["TaskRoleArn"])
    execution_role = role_id(td["ExecutionRoleArn"])
    task_actions = {a for s in role_statements(template, task_role) for a in actions(s)}
    exec_actions = {a for s in role_statements(template, execution_role) for a in actions(s)}
    assert "secretsmanager:GetSecretValue" not in task_actions
    assert "secretsmanager:GetSecretValue" in exec_actions


def test_container_gets_secrets_by_reference_not_value(template: dict[str, Any]) -> None:
    container = task_definition(template)["ContainerDefinitions"][0]
    secret_names = {s["Name"] for s in container["Secrets"]}
    assert secret_names == {"COGNITO_CLIENT_SECRET", "OPENAI_API_KEY"}
    env_names = {e["Name"] for e in container["Environment"]}
    assert not env_names & {"COGNITO_CLIENT_SECRET", "OPENAI_API_KEY"}
    assert not any(name.startswith("AWS_") for name in env_names)


def test_task_runs_on_arm64(template: dict[str, Any]) -> None:
    platform = task_definition(template)["RuntimePlatform"]
    assert platform["CpuArchitecture"] == "ARM64"


# --- Network: nothing reaches the task from outside -------------------------------------


def test_no_load_balancer(template: dict[str, Any]) -> None:
    assert resources(template, "AWS::ElasticLoadBalancingV2::LoadBalancer") == []
    assert resources(template, "AWS::ElasticLoadBalancingV2::Listener") == []


def test_task_security_group_has_no_inbound_rule(template: dict[str, Any]) -> None:
    for sg in resources(template, "AWS::EC2::SecurityGroup"):
        assert sg["Properties"].get("SecurityGroupIngress", []) == []
    assert resources(template, "AWS::EC2::SecurityGroupIngress") == []


def test_task_has_no_public_ip_and_egresses_through_nat(template: dict[str, Any]) -> None:
    network = one(template, "AWS::ECS::Service")["NetworkConfiguration"]
    assert network["AwsvpcConfiguration"]["AssignPublicIp"] == "DISABLED"
    assert len(resources(template, "AWS::EC2::NatGateway")) == 1
    public = {
        key
        for key, r in template["Resources"].items()
        if r["Type"] == "AWS::EC2::Subnet" and r["Properties"].get("MapPublicIpOnLaunch")
    }
    subnets = {ref["Ref"] for ref in network["AwsvpcConfiguration"]["Subnets"]}
    assert subnets and not subnets & public


def test_service_enables_ecs_exec_for_the_tunnel(template: dict[str, Any]) -> None:
    service = one(template, "AWS::ECS::Service")
    assert service["EnableExecuteCommand"] is True
    assert "LoadBalancers" not in service
    container = task_definition(template)["ContainerDefinitions"][0]
    assert container["PortMappings"] == [{"ContainerPort": STREAMLIT_PORT, "Protocol": "tcp"}]


def test_corpus_bucket_is_private(template: dict[str, Any]) -> None:
    bucket = one(template, "AWS::S3::Bucket")
    assert bucket["PublicAccessBlockConfiguration"]["BlockPublicPolicy"] is True


def test_no_custom_resource_reads_the_client_secret(template: dict[str, Any]) -> None:
    assert resources(template, "Custom::DescribeCognitoUserPoolClient") == []
    for secret in resources(template, "AWS::SecretsManager::Secret"):
        assert secret["Properties"]["SecretString"] == SECRET_PLACEHOLDER


def test_outputs_contain_no_secret_values(template: dict[str, Any]) -> None:
    # Secrets appear only as ARNs (Ref to the secret), never as values.
    values = json.dumps(template["Outputs"])
    assert "SecretString" not in values
    secret_ids = logical_ids(template, "AWS::SecretsManager::Secret")
    for name, value in template["Outputs"].items():
        if "Secret" in name:
            assert value["Value"].get("Ref") in secret_ids, name
