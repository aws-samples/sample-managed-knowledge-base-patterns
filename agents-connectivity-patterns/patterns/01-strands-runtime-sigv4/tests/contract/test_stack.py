"""Contract tests on the synthesized Pattern 1 template: the security and managed-KB rules."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra"))

from stack import PatternConfig, StrandsRuntimeSigV4Stack, base_model_id  # noqa: E402

CONFIG = PatternConfig(
    knowledge_base_name="northstar-strands-kb",
    gateway_name="northstar-strands-gateway",
    runtime_name="northstar_strands_agent",
    model_id="us.anthropic.claude-sonnet-5-5",
)


@pytest.fixture(scope="module")
def template() -> dict[str, Any]:
    app = cdk.App()
    stack = StrandsRuntimeSigV4Stack(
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


def role_statements(template: dict[str, Any], role_logical_prefix: str) -> list[dict[str, Any]]:
    statements: list[dict[str, Any]] = []
    for resource in template["Resources"].values():
        if resource["Type"] != "AWS::IAM::Policy":
            continue
        roles = json.dumps(resource["Properties"]["Roles"])
        if role_logical_prefix in roles:
            statements += resource["Properties"]["PolicyDocument"]["Statement"]
    return statements


def actions(statement: dict[str, Any]) -> list[str]:
    value = statement["Action"]
    return value if isinstance(value, list) else [value]


def test_knowledge_base_uses_managed_embedding_only(template: dict[str, Any]) -> None:
    kb = one(template, "AWS::Bedrock::KnowledgeBase")
    config = kb["KnowledgeBaseConfiguration"]
    assert config["Type"] == "MANAGED"
    managed = config["ManagedKnowledgeBaseConfiguration"]
    assert managed == {"EmbeddingModelType": "MANAGED"}
    assert "StorageConfiguration" not in kb


def test_data_source_uses_managed_connector_and_default_parsing(template: dict[str, Any]) -> None:
    ds = one(template, "AWS::Bedrock::DataSource")
    assert ds["DataSourceConfiguration"]["Type"] == "MANAGED_KNOWLEDGE_BASE_CONNECTOR"
    # No custom parser or chunking: managed defaults apply.
    assert "VectorIngestionConfiguration" not in ds
    assert ds["DataDeletionPolicy"] == "DELETE"


def test_gateway_uses_aws_iam_inbound_auth(template: dict[str, Any]) -> None:
    gateway = one(template, "AWS::BedrockAgentCore::Gateway")
    assert gateway["AuthorizerType"] == "AWS_IAM"
    assert "AuthorizerConfiguration" not in gateway


def test_gateway_streams_tool_notifications(template: dict[str, Any]) -> None:
    gateway = one(template, "AWS::BedrockAgentCore::Gateway")
    streaming = gateway["ProtocolConfiguration"]["Mcp"]["StreamingConfiguration"]
    assert streaming == {"EnableResponseStreaming": True}


def test_target_exposes_only_agentic_retrieve_stream(template: dict[str, Any]) -> None:
    target = one(template, "AWS::BedrockAgentCore::GatewayTarget")
    connector = target["TargetConfiguration"]["Mcp"]["Connector"]
    assert connector["Source"]["ConnectorId"] == "bedrock-knowledge-bases"
    assert connector["Enabled"] == ["AgenticRetrieveStream"]
    assert [c["Name"] for c in connector["Configurations"]] == ["AgenticRetrieveStream"]
    assert target["Name"] == "managed-kb"
    assert target["CredentialProviderConfigurations"] == [
        {"CredentialProviderType": "GATEWAY_IAM_ROLE"}
    ]


def test_target_binds_kb_id_and_never_overrides_it(template: dict[str, Any]) -> None:
    config = one(template, "AWS::BedrockAgentCore::GatewayTarget")["TargetConfiguration"]
    entry = config["Mcp"]["Connector"]["Configurations"][0]
    assert "ParameterOverrides" not in entry
    values = entry["ParameterValues"]
    kb_ref = values["retrievers"][0]["configuration"]["knowledgeBase"]["knowledgeBaseId"]
    assert kb_ref["Fn::GetAtt"][1] == "KnowledgeBaseId"
    assert values["agenticRetrieveConfiguration"] == {
        "foundationModelType": "MANAGED",
        "rerankingModelType": "MANAGED",
    }


def test_gateway_role_trust_is_scoped(template: dict[str, Any]) -> None:
    roles = [
        r["Properties"]
        for r in resources(template, "AWS::IAM::Role")
        if "bedrock-agentcore.amazonaws.com"
        in json.dumps(r["Properties"]["AssumeRolePolicyDocument"])
        and "gateway/" in json.dumps(r["Properties"]["AssumeRolePolicyDocument"])
    ]
    assert len(roles) == 1
    condition = roles[0]["AssumeRolePolicyDocument"]["Statement"][0]["Condition"]
    assert condition["StringEquals"]["aws:SourceAccount"] == "123456789012"
    assert condition["ArnLike"]["aws:SourceArn"].endswith(":gateway/northstar-strands-gateway-*")


def test_gateway_role_permissions(template: dict[str, Any]) -> None:
    statements = role_statements(template, "GatewayRole")
    by_action = {a: s for s in statements for a in actions(s)}
    assert set(by_action) == {
        "bedrock:GetKnowledgeBase",
        "bedrock:Retrieve",
        "bedrock:GetDocumentContent",
        "bedrock:AgenticRetrieveStream",
    }
    assert by_action["bedrock:Retrieve"]["Resource"]["Fn::GetAtt"][1] == "KnowledgeBaseArn"
    assert by_action["bedrock:AgenticRetrieveStream"]["Resource"] == "*"
    assert "bedrock-agentcore:InvokeGateway" not in by_action


def test_runtime_role_invokes_only_its_gateway(template: dict[str, Any]) -> None:
    statements = role_statements(template, "AgentRuntime")
    all_actions = {a for s in statements for a in actions(s)}
    assert "bedrock:Retrieve" not in all_actions
    assert "bedrock:AgenticRetrieveStream" not in all_actions
    invoke = [s for s in statements if "bedrock-agentcore:InvokeGateway" in actions(s)]
    assert len(invoke) == 1
    assert invoke[0]["Resource"]["Fn::GetAtt"][1] == "GatewayArn"


def test_runtime_model_access_is_scoped_to_the_profile(template: dict[str, Any]) -> None:
    statements = role_statements(template, "AgentRuntime")
    model = [s for s in statements if "bedrock:InvokeModel" in actions(s)]
    resources_json = json.dumps([s["Resource"] for s in model])
    assert "inference-profile/us.anthropic.claude-sonnet-5-5" in resources_json
    assert "foundation-model/anthropic.claude-sonnet-5-5" in resources_json
    assert all("Condition" in s for s in model if "foundation-model" in json.dumps(s["Resource"]))


def test_runtime_has_no_jwt_authorizer(template: dict[str, Any]) -> None:
    runtime = one(template, "AWS::BedrockAgentCore::Runtime")
    assert "AuthorizerConfiguration" not in runtime
    assert runtime["AgentRuntimeName"] == "northstar_strands_agent"
    env = runtime["EnvironmentVariables"]
    assert env["TOOL_NAME"] == "managed-kb___AgenticRetrieveStream"
    assert "KNOWLEDGE_BASE_ID" not in env


def test_corpus_bucket_is_private_and_removable(template: dict[str, Any]) -> None:
    bucket = one(template, "AWS::S3::Bucket")
    assert bucket["PublicAccessBlockConfiguration"]["BlockPublicPolicy"] is True
    deletion = [r for r in resources(template, "AWS::S3::Bucket")][0]
    assert deletion["DeletionPolicy"] == "Delete"


def test_outputs_contain_no_secrets(template: dict[str, Any]) -> None:
    names = {name.lower() for name in template["Outputs"]}
    assert not any(word in n for n in names for word in ("secret", "token", "password", "key"))


@pytest.mark.parametrize(
    ("model_id", "expected"),
    [
        ("us.anthropic.claude-sonnet-5-5", "anthropic.claude-sonnet-5-5"),
        ("global.anthropic.claude-sonnet-5-5", "anthropic.claude-sonnet-5-5"),
        ("anthropic.claude-sonnet-5-5", "anthropic.claude-sonnet-5-5"),
    ],
)
def test_base_model_id(model_id: str, expected: str) -> None:
    assert base_model_id(model_id) == expected
