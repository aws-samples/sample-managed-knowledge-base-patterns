# Pattern 2 architecture

```mermaid
flowchart LR
    BROWSER["Browser"] -->|"SSM port forward\n(ssm:StartSession)"| APP

    subgraph AWS["Pattern 2 stack"]
        subgraph VPC["VPC, private subnets"]
            APP["ECS Fargate task\nStreamlit + OpenAI Agents SDK"]
        end
        NAT["NAT gateway"]
        SECRETS["Secrets Manager\nCognito secret, OpenAI key"]
        COG["Cognito user pool\nM2M only"]
        GW["AgentCore Gateway\nCUSTOM_JWT inbound"]
        TGT["Target managed-kb\nAgenticRetrieveStream only"]
        GROLE["Gateway execution role"]
        KB["Managed Knowledge Base"]
        S3["Corpus bucket"]

        SECRETS -. "injected at start-up\n(task execution role)" .-> APP
        APP -->|"1. client credentials"| COG
        COG -->|"JWT, valid five minutes"| APP
        APP -->|"3. MCP tools/call over HTTPS\nBearer JWT"| GW
        GW -. "validates against\nOIDC discovery" .-> COG
        GW --> TGT
        TGT -->|"assumes"| GROLE
        GROLE -->|"bedrock:AgenticRetrieveStream"| KB
        S3 -->|"managed ingestion"| KB
        APP -->|"via"| NAT
    end

    NAT -->|"2. question: model asks for the tool\n4. tool result: model writes the answer"| OPENAI["OpenAI API"]
    LOCAL["Same image on any host\n(run-local.sh, no AWS credentials)"] -->|"same JWT path"| GW
```

Steps for one question: (1) get a token from Cognito, (2) send the question to OpenAI,
which asks for the retrieval tool, (3) call the Gateway with the token, (4) send the
tool result back to OpenAI, which writes the grounded answer.

## Identity path

| Hop | Presented credential | Checked by |
|---|---|---|
| Operator → task UI | IAM credentials (SSM port forward) | IAM: `ssm:StartSession` on the task |
| Task → Cognito | Agent client ID and secret (HTTP Basic) | Cognito: client credentials grant and scope allowed |
| Task → OpenAI | OpenAI API key | OpenAI |
| Task → Gateway | Bearer JWT from Cognito | Gateway `CUSTOM_JWT`: signature and issuer, `client_id` in `allowedClients`, `scope` in `allowedScopes` |
| Gateway → Managed KB | Gateway execution role | KB-scoped `GetKnowledgeBase`, `Retrieve`, `GetDocumentContent`; `AgenticRetrieveStream` on `*` |
| ECS → Secrets Manager | Task execution role | Read access to the two secrets only |
| Operator (`deploy.sh`, `run-local.sh`) → Cognito, Secrets Manager | Your IAM credentials | IAM: `cognito-idp:DescribeUserPoolClient`, `secretsmanager:GetSecretValue` and `PutSecretValue` |

The task role grants only what ECS Exec needs (SSM messages and session logs). It has no
Bedrock or AgentCore permission.

## Trust decisions

- **Why a JWT and not the task role.** The point of the pattern is that the agent's
  access does not depend on the host. A SigV4 call would tie it to AWS credentials; a
  JWT works the same on ECS, locally, or elsewhere. Contract tests check that the task
  role cannot invoke the Gateway and that the image has no AWS SDK.
- **Why no load balancer.** A public page would let anyone who finds the URL spend the
  deployer's OpenAI credits and query the KB, and adding a login on an ALB needs HTTPS,
  so a domain and certificate. The SSM tunnel needs neither and is authorized by IAM.
  An ALB with a Cognito login is a possible variant for a shareable URL.
- **Why private subnets and a NAT gateway.** The task needs outbound access to Cognito,
  OpenAI, and the Gateway. A public IP is simpler but fails in accounts with VPC Block
  Public Access in `block-ingress` mode; NAT traffic is still allowed there.
- **Why the secrets are written by `deploy.sh`.** Copying the Cognito client secret in
  CDK uses a custom resource that puts the value through CloudFormation. Writing both
  secrets from the operator's machine keeps them out of templates and stack events.
- **Why a rejection-probe client.** Rejecting a malformed token only proves the Gateway
  checks signatures. A valid token from the same pool, for another client and scope,
  proves the `allowedClients` and `allowedScopes` checks.
- **Why a fresh token and MCP connection per question.** The token lives five minutes;
  reconnecting per question means no refresh logic and no token outliving its use.

## What the model sees

The SDK's `tool_filter` exposes only `managed-kb___AgenticRetrieveStream`, and the
Gateway target enables only that tool. Its input is only `messages`; the KB ID is fixed
in the target configuration. The bearer token is in the MCP connection headers, never in
the model's context.

## Result handling

`kb_agent.parse_items` reads the run's items: `ToolCallItem` (what the model asked the
tool), `ToolCallOutputItem` (what the Gateway returned) and the last
`MessageOutputItem` (the answer). Tool results hold the same JSON as Pattern 1, with
sources in `metadata._document_id` and `metadata._source_uri`. A failed MCP call is
returned to the model as text starting with `KB_TOOL_CALL_FAILED` (a custom
`failure_error_function`), so the app can tell it apart from a result. An answer is
grounded only if at least one tool call succeeded and returned sources.
