"""Pattern 3 stack: Managed KB, CUSTOM_JWT Gateway with a Managed KB connector target, and
a Cognito user pool that issues short-lived client-credentials tokens to the hosted MCP
connectors of model providers (Claude, Gemini, OpenAI)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_bedrock as bedrock
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_iam as iam
from aws_cdk import aws_s3 as s3
from constructs import Construct

TARGET_CONFIG_PATH = Path(__file__).resolve().parent / "gateway-target.json"
CORPUS_PREFIX = "documents/"
TOOL_NAME_SEPARATOR = "___"

RESOURCE_SERVER_ID = "northstar-kb"
SCOPE_NAME = "retrieve"
OAUTH_SCOPE = f"{RESOURCE_SERVER_ID}/{SCOPE_NAME}"

# The token goes to a third party, so use the Cognito minimum.
ACCESS_TOKEN_VALIDITY = Duration.minutes(5)

# Model providers whose hosted MCP connector may call the Gateway.
PROVIDERS = ("Claude", "Gemini", "OpenAI")


@dataclass(frozen=True)
class PatternConfig:
    knowledge_base_name: str
    gateway_name: str
    cognito_domain_prefix: str


def load_target_config(knowledge_base_id: str) -> dict[str, Any]:
    raw = TARGET_CONFIG_PATH.read_text(encoding="utf-8")
    config: dict[str, Any] = json.loads(raw)
    config.pop("_comment", None)
    for entry in config["configurations"]:
        for retriever in entry["parameterValues"].get("retrievers", []):
            retriever["configuration"]["knowledgeBase"]["knowledgeBaseId"] = knowledge_base_id
    return config


def tool_name(target_config: dict[str, Any]) -> str:
    return f"{target_config['name']}{TOOL_NAME_SEPARATOR}{target_config['enabledTools'][0]}"


class HostedMcpConnectorJwtStack(Stack):
    def __init__(
        self, scope: Construct, construct_id: str, *, config: PatternConfig, **kwargs: Any
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # --- Corpus storage -------------------------------------------------------------
        corpus_bucket = s3.Bucket(
            self,
            "CorpusBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )

        # --- Managed Knowledge Base -----------------------------------------------------
        kb_role = iam.Role(
            self,
            "KnowledgeBaseRole",
            assumed_by=iam.ServicePrincipal(
                "bedrock.amazonaws.com",
                conditions={
                    "StringEquals": {"aws:SourceAccount": self.account},
                    "ArnLike": {
                        "aws:SourceArn": (
                            f"arn:aws:bedrock:{self.region}:{self.account}:knowledge-base/*"
                        )
                    },
                },
            ),
            description="Pattern 3 Managed KB service role: read the corpus bucket.",
        )
        kb_role.add_to_policy(
            iam.PolicyStatement(
                actions=["s3:ListBucket"],
                resources=[corpus_bucket.bucket_arn],
                conditions={"StringEquals": {"aws:ResourceAccount": self.account}},
            )
        )
        kb_role.add_to_policy(
            iam.PolicyStatement(
                actions=["s3:GetObject"],
                resources=[corpus_bucket.arn_for_objects("*")],
                conditions={"StringEquals": {"aws:ResourceAccount": self.account}},
            )
        )

        knowledge_base = bedrock.CfnKnowledgeBase(
            self,
            "KnowledgeBase",
            name=config.knowledge_base_name,
            description="Northstar Fleet Services synthetic corpus (Pattern 3)",
            role_arn=kb_role.role_arn,
            knowledge_base_configuration=bedrock.CfnKnowledgeBase.KnowledgeBaseConfigurationProperty(
                type="MANAGED",
                managed_knowledge_base_configuration=bedrock.CfnKnowledgeBase.ManagedKnowledgeBaseConfigurationProperty(
                    embedding_model_type="MANAGED",
                ),
            ),
        )
        knowledge_base.node.add_dependency(kb_role)

        data_source = bedrock.CfnDataSource(
            self,
            "DataSource",
            knowledge_base_id=knowledge_base.attr_knowledge_base_id,
            name=f"{config.knowledge_base_name}-s3",
            data_deletion_policy="DELETE",
            data_source_configuration=bedrock.CfnDataSource.DataSourceConfigurationProperty(
                type="MANAGED_KNOWLEDGE_BASE_CONNECTOR",
                managed_knowledge_base_connector_configuration=bedrock.CfnDataSource.ManagedKnowledgeBaseConnectorConfigurationProperty(
                    connector_parameters={
                        "type": "S3",
                        "version": "1",
                        "connectionConfiguration": {
                            "bucketName": corpus_bucket.bucket_name,
                            "bucketOwnerAccountId": self.account,
                        },
                        "filterConfiguration": {"inclusionPrefixes": [CORPUS_PREFIX]},
                    },
                ),
            ),
        )

        knowledge_base_arn = knowledge_base.attr_knowledge_base_arn

        # --- Token issuer: Cognito, machine to machine, no users ------------------------
        user_pool = cognito.UserPool(
            self,
            "TokenIssuer",
            self_sign_up_enabled=False,
            removal_policy=RemovalPolicy.DESTROY,
        )
        retrieve_scope = cognito.ResourceServerScope(
            scope_name=SCOPE_NAME,
            scope_description="Retrieve from the Northstar Managed KB through Gateway",
        )
        resource_server = user_pool.add_resource_server(
            "KbResourceServer",
            identifier=RESOURCE_SERVER_ID,
            user_pool_resource_server_name="Northstar Managed KB",
            scopes=[retrieve_scope],
        )
        domain = user_pool.add_domain(
            "TokenDomain",
            cognito_domain=cognito.CognitoDomainOptions(
                domain_prefix=f"{config.cognito_domain_prefix}-{self.account}"
            ),
        )
        # One app client (and secret) per provider: revoking one leaves the other working,
        # and the token's client_id shows which provider called.
        app_clients = {
            provider: user_pool.add_client(
                f"{provider}ConnectorClient",
                user_pool_client_name=f"{provider.lower()}-mcp-connector",
                generate_secret=True,
                access_token_validity=ACCESS_TOKEN_VALIDITY,
                enable_token_revocation=True,
                auth_flows=cognito.AuthFlow(),
                o_auth=cognito.OAuthSettings(
                    flows=cognito.OAuthFlows(client_credentials=True),
                    scopes=[cognito.OAuthScope.resource_server(resource_server, retrieve_scope)],
                ),
                prevent_user_existence_errors=True,
            )
            for provider in PROVIDERS
        }
        discovery_url = (
            f"https://cognito-idp.{self.region}.amazonaws.com/{user_pool.user_pool_id}"
            "/.well-known/openid-configuration"
        )

        # --- Gateway --------------------------------------------------------------------
        gateway_role = iam.Role(
            self,
            "GatewayRole",
            assumed_by=iam.ServicePrincipal(
                "bedrock-agentcore.amazonaws.com",
                conditions={
                    "StringEquals": {"aws:SourceAccount": self.account},
                    "ArnLike": {
                        "aws:SourceArn": (
                            f"arn:aws:bedrock-agentcore:{self.region}:{self.account}"
                            f":gateway/{config.gateway_name}-*"
                        )
                    },
                },
            ),
            description="Pattern 3 Gateway execution role: retrieve from this pattern's KB only.",
        )
        gateway_role.add_to_policy(
            iam.PolicyStatement(
                actions=[
                    "bedrock:GetKnowledgeBase",
                    "bedrock:Retrieve",
                    "bedrock:GetDocumentContent",
                ],
                resources=[knowledge_base_arn],
            )
        )
        # AgenticRetrieveStream does not support resource-level scoping today (recheck).
        gateway_role.add_to_policy(
            iam.PolicyStatement(actions=["bedrock:AgenticRetrieveStream"], resources=["*"])
        )

        # Cognito client-credentials tokens have no `aud` claim: client and scope checks
        # are what bind the token to this Gateway.
        gateway = agentcore.CfnGateway(
            self,
            "Gateway",
            name=config.gateway_name,
            description="Pattern 3 Gateway (CUSTOM_JWT inbound) for the Managed KB",
            role_arn=gateway_role.role_arn,
            authorizer_type="CUSTOM_JWT",
            authorizer_configuration=agentcore.CfnGateway.AuthorizerConfigurationProperty(
                custom_jwt_authorizer=agentcore.CfnGateway.CustomJWTAuthorizerConfigurationProperty(
                    discovery_url=discovery_url,
                    allowed_clients=[c.user_pool_client_id for c in app_clients.values()],
                    allowed_scopes=[OAUTH_SCOPE],
                ),
            ),
            protocol_type="MCP",
            protocol_configuration=agentcore.CfnGateway.GatewayProtocolConfigurationProperty(
                mcp=agentcore.CfnGateway.MCPGatewayConfigurationProperty(
                    streaming_configuration=agentcore.CfnGateway.StreamingConfigurationProperty(
                        enable_response_streaming=True,
                    ),
                ),
            ),
        )
        gateway.node.add_dependency(gateway_role)
        # The discovery document must resolve before the Gateway validates it.
        gateway.node.add_dependency(domain)

        target_config = load_target_config(knowledge_base.attr_knowledge_base_id)
        target = agentcore.CfnGatewayTarget(
            self,
            "ManagedKbTarget",
            gateway_identifier=gateway.attr_gateway_identifier,
            name=target_config["name"],
            description="Managed KB connector exposing AgenticRetrieveStream only",
            target_configuration=agentcore.CfnGatewayTarget.TargetConfigurationProperty(
                mcp=agentcore.CfnGatewayTarget.McpTargetConfigurationProperty(
                    connector=agentcore.CfnGatewayTarget.ConnectorTargetConfigurationProperty(
                        source=agentcore.CfnGatewayTarget.ConnectorSourceProperty(
                            connector_id=target_config["connectorId"],
                        ),
                        configurations=[
                            agentcore.CfnGatewayTarget.ConnectorConfigurationProperty(
                                name=entry["name"],
                                parameter_values=entry["parameterValues"],
                            )
                            for entry in target_config["configurations"]
                        ],
                        enabled=target_config["enabledTools"],
                    ),
                ),
            ),
            credential_provider_configurations=[
                agentcore.CfnGatewayTarget.CredentialProviderConfigurationProperty(
                    credential_provider_type="GATEWAY_IAM_ROLE",
                )
            ],
        )
        target.node.add_dependency(data_source)

        # --- Outputs (non-secret; the client secret is read from Cognito at run time) ---
        outputs = {
            "Region": self.region,
            "CorpusBucketName": corpus_bucket.bucket_name,
            "CorpusPrefix": CORPUS_PREFIX,
            "KnowledgeBaseId": knowledge_base.attr_knowledge_base_id,
            "KnowledgeBaseArn": knowledge_base_arn,
            "DataSourceId": data_source.attr_data_source_id,
            "GatewayId": gateway.attr_gateway_identifier,
            "GatewayArn": gateway.attr_gateway_arn,
            "GatewayUrl": gateway.attr_gateway_url,
            "GatewayTargetId": target.attr_target_id,
            "ToolName": tool_name(target_config),
            "UserPoolId": user_pool.user_pool_id,
            **{f"{p}ClientId": c.user_pool_client_id for p, c in app_clients.items()},
            "CognitoDomainUrl": domain.base_url(),
            "OAuthScope": OAUTH_SCOPE,
        }
        for key, value in outputs.items():
            CfnOutput(self, key, value=value)
