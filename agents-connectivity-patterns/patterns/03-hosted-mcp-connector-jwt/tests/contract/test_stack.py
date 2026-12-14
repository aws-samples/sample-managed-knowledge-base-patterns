"""Contract tests on the synthesized Pattern 3 template: the security and managed-KB rules."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra"))

from stack import OAUTH_SCOPE, PROVIDERS, HostedMcpConnectorJwtStack, PatternConfig  # noqa: E402

CONFIG = PatternConfig(
    knowledge_base_name="northstar-claude-kb",
    gateway_name="northstar-claude-gateway",
    cognito_domain_prefix="northstar-claude-tokens",
)


@pytest.fixture(scope="module")
def template() -> dict[str, Any]:
    app = cdk.App()
    stack = HostedMcpConnectorJwtStack(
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


def logical_id(template: dict[str, Any], type_name: str) -> str:
    ids = [str(k) for k, r in template["Resources"].items() if r["Type"] == type_name]
    assert len(ids) == 1
    return ids[0]


def role_statements(template: dict[str, Any], role_logical_prefix: str) -> list[dict[str, Any]]:
    statements: list[dict[str, Any]] = []
    for resource in template["Resources"].values():
        if resource["Type"] != "AWS::IAM::Policy":
            continue
        if role_logical_prefix in json.dumps(resource["Properties"]["Roles"]):
            statements += resource["Properties"]["PolicyDocument"]["Statement"]
    return statements


def actions(statement: dict[str, Any]) -> list[str]:
    value = statement["Action"]
    return value if isinstance(value, list) else [value]


def test_knowledge_base_uses_managed_embedding_only(template: dict[str, Any]) -> None:
    kb = one(template, "AWS::Bedrock::KnowledgeBase")
    config = kb["KnowledgeBaseConfiguration"]
    assert config["Type"] == "MANAGED"
    assert config["ManagedKnowledgeBaseConfiguration"] == {"EmbeddingModelType": "MANAGED"}
    assert "StorageConfiguration" not in kb


def test_data_source_uses_managed_connector(template: dict[str, Any]) -> None:
    ds = one(template, "AWS::Bedrock::DataSource")
    assert ds["DataSourceConfiguration"]["Type"] == "MANAGED_KNOWLEDGE_BASE_CONNECTOR"
    assert "VectorIngestionConfiguration" not in ds
    assert ds["DataDeletionPolicy"] == "DELETE"


def test_gateway_requires_a_cognito_jwt_for_this_client_and_scope(
    template: dict[str, Any],
) -> None:
    gateway = one(template, "AWS::BedrockAgentCore::Gateway")
    assert gateway["AuthorizerType"] == "CUSTOM_JWT"
    jwt = gateway["AuthorizerConfiguration"]["CustomJWTAuthorizer"]
    pool = logical_id(template, "AWS::Cognito::UserPool")
    clients = sorted(
        str(k)
        for k, r in template["Resources"].items()
        if r["Type"] == "AWS::Cognito::UserPoolClient"
    )
    discovery = json.dumps(jwt["DiscoveryUrl"])
    assert pool in discovery
    assert discovery.endswith('/.well-known/openid-configuration"]]}')
    assert sorted(ref["Ref"] for ref in jwt["AllowedClients"]) == clients
    assert jwt["AllowedScopes"] == [OAUTH_SCOPE]


def test_one_app_client_per_provider(template: dict[str, Any]) -> None:
    clients = resources(template, "AWS::Cognito::UserPoolClient")
    names = sorted(c["Properties"]["ClientName"] for c in clients)
    assert names == sorted(f"{p.lower()}-mcp-connector" for p in PROVIDERS)
    for provider in PROVIDERS:
        assert f"{provider}ClientId" in template["Outputs"]


@pytest.mark.parametrize("index", range(len(PROVIDERS)))
def test_app_clients_are_machine_to_machine_with_short_tokens(
    template: dict[str, Any], index: int
) -> None:
    client = resources(template, "AWS::Cognito::UserPoolClient")[index]["Properties"]
    assert client["GenerateSecret"] is True
    assert client["AllowedOAuthFlows"] == ["client_credentials"]
    assert client["AllowedOAuthFlowsUserPoolClient"] is True
    assert json.dumps(client["AllowedOAuthScopes"]).count("/retrieve") == 1
    assert client["AccessTokenValidity"] == 5
    assert client["TokenValidityUnits"]["AccessToken"] == "minutes"
    # No user sign-in flows: only the client credentials grant can produce a token.
    assert client.get("ExplicitAuthFlows", []) == []
    assert "CallbackURLs" not in client


def test_user_pool_has_no_self_sign_up(template: dict[str, Any]) -> None:
    pool = one(template, "AWS::Cognito::UserPool")
    assert pool["AdminCreateUserConfig"]["AllowAdminCreateUserOnly"] is True


def test_resource_server_defines_the_retrieve_scope(template: dict[str, Any]) -> None:
    server = one(template, "AWS::Cognito::UserPoolResourceServer")
    identifier, scope = OAUTH_SCOPE.split("/")
    assert server["Identifier"] == identifier
    assert [s["ScopeName"] for s in server["Scopes"]] == [scope]


def test_target_exposes_only_agentic_retrieve_stream(template: dict[str, Any]) -> None:
    target = one(template, "AWS::BedrockAgentCore::GatewayTarget")
    connector = target["TargetConfiguration"]["Mcp"]["Connector"]
    assert connector["Source"]["ConnectorId"] == "bedrock-knowledge-bases"
    assert connector["Enabled"] == ["AgenticRetrieveStream"]
    assert target["Name"] == "managed-kb"
    assert target["CredentialProviderConfigurations"] == [
        {"CredentialProviderType": "GATEWAY_IAM_ROLE"}
    ]


def test_target_binds_kb_id_and_never_overrides_it(template: dict[str, Any]) -> None:
    config = one(template, "AWS::BedrockAgentCore::GatewayTarget")["TargetConfiguration"]
    entry = config["Mcp"]["Connector"]["Configurations"][0]
    assert "ParameterOverrides" not in entry
    kb_ref = entry["ParameterValues"]["retrievers"][0]["configuration"]["knowledgeBase"]
    assert kb_ref["knowledgeBaseId"]["Fn::GetAtt"][1] == "KnowledgeBaseId"


def test_gateway_role_trust_is_scoped(template: dict[str, Any]) -> None:
    roles = [
        r["Properties"]
        for r in resources(template, "AWS::IAM::Role")
        if "gateway/" in json.dumps(r["Properties"]["AssumeRolePolicyDocument"])
    ]
    assert len(roles) == 1
    condition = roles[0]["AssumeRolePolicyDocument"]["Statement"][0]["Condition"]
    assert condition["StringEquals"]["aws:SourceAccount"] == "123456789012"
    assert condition["ArnLike"]["aws:SourceArn"].endswith(":gateway/northstar-claude-gateway-*")


def test_gateway_role_permissions(template: dict[str, Any]) -> None:
    by_action = {a: s for s in role_statements(template, "GatewayRole") for a in actions(s)}
    assert set(by_action) == {
        "bedrock:GetKnowledgeBase",
        "bedrock:Retrieve",
        "bedrock:GetDocumentContent",
        "bedrock:AgenticRetrieveStream",
    }
    assert by_action["bedrock:Retrieve"]["Resource"]["Fn::GetAtt"][1] == "KnowledgeBaseArn"


def test_no_agent_compute_is_deployed(template: dict[str, Any]) -> None:
    assert resources(template, "AWS::BedrockAgentCore::Runtime") == []
    assert resources(template, "AWS::ECS::Service") == []


def test_corpus_bucket_is_private(template: dict[str, Any]) -> None:
    bucket = one(template, "AWS::S3::Bucket")
    assert bucket["PublicAccessBlockConfiguration"]["BlockPublicPolicy"] is True


def test_outputs_contain_no_secrets(template: dict[str, Any]) -> None:
    names = {name.lower() for name in template["Outputs"]}
    assert not any(word in n for n in names for word in ("secret", "token", "password", "key"))
    values = json.dumps(template["Outputs"])
    assert "ClientSecret" not in values
