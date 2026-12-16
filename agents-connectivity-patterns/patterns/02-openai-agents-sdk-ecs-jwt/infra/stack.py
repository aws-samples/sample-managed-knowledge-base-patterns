"""Pattern 2 stack: Managed KB, CUSTOM_JWT Gateway with a Managed KB connector target, a
Cognito user pool for machine-to-machine tokens, and an ECS Fargate service running the
OpenAI Agents SDK and Streamlit with no inbound network access."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aws_cdk import CfnOutput, Duration, IgnoreMode, RemovalPolicy, SecretValue, Stack
from aws_cdk import aws_bedrock as bedrock
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_iam as iam
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_secretsmanager as secretsmanager
from constructs import Construct

PATTERN_DIR = Path(__file__).resolve().parent.parent
TARGET_CONFIG_PATH = Path(__file__).resolve().parent / "gateway-target.json"
CORPUS_PREFIX = "documents/"
TOOL_NAME_SEPARATOR = "___"

RESOURCE_SERVER_ID = "northstar-kb"
SCOPE_NAME = "retrieve"
OAUTH_SCOPE = f"{RESOURCE_SERVER_ID}/{SCOPE_NAME}"
# A scope the Gateway never accepts, issued only to the rejection-probe client.
PROBE_SCOPE_NAME = "probe"

# Cognito minimum; the agent fetches a fresh token per question.
ACCESS_TOKEN_VALIDITY = Duration.minutes(5)
CONTAINER_NAME = "agent"
STREAMLIT_PORT = 8501
# Initial value of both secrets; deploy.sh replaces it with the real values.
SECRET_PLACEHOLDER = "replace-me"  # noqa: S105


@dataclass(frozen=True)
class PatternConfig:
    knowledge_base_name: str
    gateway_name: str
    cognito_domain_prefix: str
    openai_model: str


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


class OpenAiAgentsEcsJwtStack(Stack):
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
            description="Pattern 2 Managed KB service role: read the corpus bucket.",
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
            description="Northstar Fleet Services synthetic corpus (Pattern 2)",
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
        probe_scope = cognito.ResourceServerScope(
            scope_name=PROBE_SCOPE_NAME,
            scope_description="Test only: a token the Gateway must reject",
        )
        resource_server = user_pool.add_resource_server(
            "KbResourceServer",
            identifier=RESOURCE_SERVER_ID,
            user_pool_resource_server_name="Northstar Managed KB",
            scopes=[retrieve_scope, probe_scope],
        )
        domain = user_pool.add_domain(
            "TokenDomain",
            cognito_domain=cognito.CognitoDomainOptions(
                domain_prefix=f"{config.cognito_domain_prefix}-{self.account}"
            ),
        )

        def m2m_client(construct_id: str, name: str, scope: cognito.ResourceServerScope) -> Any:
            return user_pool.add_client(
                construct_id,
                user_pool_client_name=name,
                generate_secret=True,
                access_token_validity=ACCESS_TOKEN_VALIDITY,
                enable_token_revocation=True,
                auth_flows=cognito.AuthFlow(),
                o_auth=cognito.OAuthSettings(
                    flows=cognito.OAuthFlows(client_credentials=True),
                    scopes=[cognito.OAuthScope.resource_server(resource_server, scope)],
                ),
                prevent_user_existence_errors=True,
            )

        agent_client = m2m_client("AgentClient", "openai-agents-app", retrieve_scope)
        # Same pool, not in allowedClients, wrong scope: the smoke test proves the Gateway
        # rejects a valid Cognito token that was not issued for it.
        probe_client = m2m_client("RejectionProbeClient", "rejection-probe", probe_scope)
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
            description="Pattern 2 Gateway execution role: retrieve from this pattern's KB only.",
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
            description="Pattern 2 Gateway (CUSTOM_JWT inbound) for the Managed KB",
            role_arn=gateway_role.role_arn,
            authorizer_type="CUSTOM_JWT",
            authorizer_configuration=agentcore.CfnGateway.AuthorizerConfigurationProperty(
                custom_jwt_authorizer=agentcore.CfnGateway.CustomJWTAuthorizerConfigurationProperty(
                    discovery_url=discovery_url,
                    allowed_clients=[agent_client.user_pool_client_id],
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
        agent_tool_name = tool_name(target_config)

        # --- Secrets the container receives -------------------------------------------
        # Both are created empty; deploy.sh writes the values, so neither ever appears in
        # CloudFormation (no custom resource reads the Cognito client secret).
        cognito_secret = secretsmanager.Secret(
            self,
            "CognitoClientSecret",
            description="Pattern 2 agent app client secret; deploy.sh copies it from Cognito",
            secret_string_value=SecretValue.unsafe_plain_text(SECRET_PLACEHOLDER),
            removal_policy=RemovalPolicy.DESTROY,
        )
        openai_secret = secretsmanager.Secret(
            self,
            "OpenAiApiKey",
            description="Pattern 2 OpenAI API key; deploy.sh writes it from .env",
            secret_string_value=SecretValue.unsafe_plain_text(SECRET_PLACEHOLDER),
            removal_policy=RemovalPolicy.DESTROY,
        )

        # --- ECS Fargate service: no load balancer, no public IP, no inbound rule ------
        # Private subnets behind a NAT gateway: accounts with VPC Block Public Access in
        # block-ingress mode drop internet traffic from public IPs, NAT traffic still works.
        vpc = ec2.Vpc(
            self,
            "Vpc",
            max_azs=2,
            nat_gateways=1,
            subnet_configuration=[
                ec2.SubnetConfiguration(name="public", subnet_type=ec2.SubnetType.PUBLIC),
                ec2.SubnetConfiguration(
                    name="private", subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS
                ),
            ],
        )
        task_sg = ec2.SecurityGroup(
            self,
            "TaskSecurityGroup",
            vpc=vpc,
            description="Pattern 2 agent task: outbound only, no inbound rules",
            allow_all_outbound=True,
        )
        cluster = ecs.Cluster(
            self, "Cluster", vpc=vpc, container_insights_v2=ecs.ContainerInsights.DISABLED
        )
        task_definition = ecs.FargateTaskDefinition(
            self,
            "AgentTask",
            cpu=512,
            memory_limit_mib=1024,
            runtime_platform=ecs.RuntimePlatform(
                cpu_architecture=ecs.CpuArchitecture.ARM64,
                operating_system_family=ecs.OperatingSystemFamily.LINUX,
            ),
        )
        image = ecr_assets.DockerImageAsset(
            self,
            "AgentImage",
            directory=str(PATTERN_DIR),
            file="agent/Dockerfile",
            platform=ecr_assets.Platform.LINUX_ARM64,
            ignore_mode=IgnoreMode.DOCKER,
            exclude=["*", "!pyproject.toml", "!uv.lock", "!agent/", "agent/**/__pycache__"],
        )
        log_group = logs.LogGroup(
            self,
            "AgentLogs",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=RemovalPolicy.DESTROY,
        )
        task_definition.add_container(
            CONTAINER_NAME,
            image=ecs.ContainerImage.from_docker_image_asset(image),
            port_mappings=[ecs.PortMapping(container_port=STREAMLIT_PORT)],
            logging=ecs.LogDrivers.aws_logs(stream_prefix="agent", log_group=log_group),
            environment={
                "GATEWAY_URL": gateway.attr_gateway_url,
                "TOOL_NAME": agent_tool_name,
                "COGNITO_DOMAIN_URL": domain.base_url(),
                "COGNITO_CLIENT_ID": agent_client.user_pool_client_id,
                "OAUTH_SCOPE": OAUTH_SCOPE,
                "OPENAI_MODEL": config.openai_model,
                "OPENAI_AGENTS_DISABLE_TRACING": "1",
                "HOST_LABEL": "ECS Fargate",
            },
            # Read by the task *execution* role at start-up, not by the app.
            secrets={
                "COGNITO_CLIENT_SECRET": ecs.Secret.from_secrets_manager(cognito_secret),
                "OPENAI_API_KEY": ecs.Secret.from_secrets_manager(openai_secret),
            },
        )
        service = ecs.FargateService(
            self,
            "AgentService",
            cluster=cluster,
            task_definition=task_definition,
            desired_count=1,
            assign_public_ip=False,
            security_groups=[task_sg],
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS),
            enable_execute_command=True,
            min_healthy_percent=0,
            circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=False),
        )

        # --- Outputs (non-secret; secrets are referenced by ARN only) ------------------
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
            "UserPoolId": user_pool.user_pool_id,
            "AgentClientId": agent_client.user_pool_client_id,
            "ProbeClientId": probe_client.user_pool_client_id,
            "ProbeScope": f"{RESOURCE_SERVER_ID}/{PROBE_SCOPE_NAME}",
            "CognitoDomainUrl": domain.base_url(),
            "OAuthScope": OAUTH_SCOPE,
            "ClusterName": cluster.cluster_name,
            "ServiceName": service.service_name,
            "ContainerName": CONTAINER_NAME,
            "StreamlitPort": str(STREAMLIT_PORT),
            "OpenAiKeySecretArn": openai_secret.secret_arn,
            "CognitoSecretArn": cognito_secret.secret_arn,
            "TaskRoleArn": task_definition.task_role.role_arn,
        }
        for key, value in outputs.items():
            CfnOutput(self, key, value=value)
