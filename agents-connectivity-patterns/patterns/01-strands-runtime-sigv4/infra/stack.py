"""Pattern 1 stack: Managed KB, AWS_IAM Gateway with a Managed KB connector target, and a
Strands agent on AgentCore Runtime that calls the Gateway with SigV4."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aws_cdk import CfnOutput, IgnoreMode, RemovalPolicy, Stack
from aws_cdk import aws_bedrock as bedrock
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_s3 as s3
from constructs import Construct

PATTERN_DIR = Path(__file__).resolve().parent.parent
TARGET_CONFIG_PATH = Path(__file__).resolve().parent / "gateway-target.json"
CORPUS_PREFIX = "documents/"
TOOL_NAME_SEPARATOR = "___"


@dataclass(frozen=True)
class PatternConfig:
    knowledge_base_name: str
    gateway_name: str
    runtime_name: str
    model_id: str


def base_model_id(model_id: str) -> str:
    """Strip a cross-region inference profile prefix, e.g. us.anthropic.x -> anthropic.x."""
    prefix, _, rest = model_id.partition(".")
    return rest if prefix in {"us", "eu", "apac", "global", "us-gov", "jp", "au"} else model_id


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


class StrandsRuntimeSigV4Stack(Stack):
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
            description="Pattern 1 Managed KB service role: read the corpus bucket.",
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

        # Managed embedding and managed parsing: no embedding model ARN, vector store, or
        # custom parser is configured anywhere.
        knowledge_base = bedrock.CfnKnowledgeBase(
            self,
            "KnowledgeBase",
            name=config.knowledge_base_name,
            description="Northstar Fleet Services synthetic corpus (Pattern 1)",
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

        # --- Gateway --------------------------------------------------------------------
        # The Gateway ID is generated as <name>-<suffix>, so the trust policy is scoped to
        # this Gateway's name prefix (the exact ARN does not exist until it is created).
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
            description="Pattern 1 Gateway execution role: retrieve from this pattern's KB only.",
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

        gateway = agentcore.CfnGateway(
            self,
            "Gateway",
            name=config.gateway_name,
            description="Pattern 1 Gateway (AWS_IAM inbound) for the Managed KB",
            role_arn=gateway_role.role_arn,
            authorizer_type="AWS_IAM",
            protocol_type="MCP",
            # Stream MCP notifications (the connector's retrieval trace) to the agent as
            # they happen instead of buffering them until the tool call completes.
            protocol_configuration=agentcore.CfnGateway.GatewayProtocolConfigurationProperty(
                mcp=agentcore.CfnGateway.MCPGatewayConfigurationProperty(
                    streaming_configuration=agentcore.CfnGateway.StreamingConfigurationProperty(
                        enable_response_streaming=True,
                    ),
                ),
            ),
        )
        gateway.node.add_dependency(gateway_role)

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

        # --- Agent on AgentCore Runtime -------------------------------------------------
        artifact = agentcore.AgentRuntimeArtifact.from_asset(
            str(PATTERN_DIR),
            file="agent/Dockerfile",
            platform=ecr_assets.Platform.LINUX_ARM64,
            ignore_mode=IgnoreMode.DOCKER,
            exclude=["*", "!pyproject.toml", "!uv.lock", "!agent/", "agent/**/__pycache__"],
        )
        agent_tool_name = tool_name(target_config)
        runtime = agentcore.Runtime(
            self,
            "AgentRuntime",
            runtime_name=config.runtime_name,
            description="Pattern 1 Strands agent; calls the Gateway with SigV4",
            agent_runtime_artifact=artifact,
            protocol_configuration=agentcore.ProtocolType.HTTP,
            network_configuration=agentcore.RuntimeNetworkConfiguration.using_public_network(),
            # No authorizer configuration: inbound auth stays at the IAM (SigV4) default.
            environment_variables={
                "GATEWAY_URL": gateway.attr_gateway_url,
                "GATEWAY_REGION": self.region,
                "MODEL_ID": config.model_id,
                "TOOL_NAME": agent_tool_name,
            },
        )

        # The Runtime role reaches knowledge only through this Gateway: no bedrock:Retrieve.
        runtime.add_to_role_policy(
            iam.PolicyStatement(
                actions=["bedrock-agentcore:InvokeGateway"],
                resources=[gateway.attr_gateway_arn],
            )
        )
        profile_arn = (
            f"arn:aws:bedrock:{self.region}:{self.account}:inference-profile/{config.model_id}"
        )
        model_actions = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
        runtime.add_to_role_policy(
            iam.PolicyStatement(actions=model_actions, resources=[profile_arn])
        )
        runtime.add_to_role_policy(
            iam.PolicyStatement(
                actions=model_actions,
                resources=[f"arn:aws:bedrock:*::foundation-model/{base_model_id(config.model_id)}"],
                conditions={"StringEquals": {"bedrock:InferenceProfileArn": profile_arn}},
            )
        )

        # --- Outputs (non-secret; written to build/stack-outputs.json by deploy.sh) ------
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
            "ToolName": agent_tool_name,
            "RuntimeArn": runtime.agent_runtime_arn,
            "RuntimeId": runtime.agent_runtime_id,
            "RuntimeRoleArn": runtime.role.role_arn,
            "ModelId": config.model_id,
        }
        for key, value in outputs.items():
            CfnOutput(self, key, value=value)
