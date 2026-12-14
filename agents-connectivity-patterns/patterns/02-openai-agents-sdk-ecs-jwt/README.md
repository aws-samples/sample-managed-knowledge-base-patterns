# Pattern 2: OpenAI Agents SDK on ECS Fargate with a JWT

An OpenAI Agents SDK agent answers questions from an Amazon Bedrock Managed Knowledge
Base. The agent and its Streamlit console run in one container on Amazon ECS Fargate.
**The container opens the MCP connection to AgentCore Gateway itself**, with a
short-lived Cognito JWT. OpenAI is used for the model only.

```
Browser --SSM port forward (IAM)--> ECS task: Streamlit + OpenAI Agents SDK
  ECS task --client credentials--> Cognito --5-minute JWT--> ECS task
  ECS task --MCP over HTTPS, Bearer JWT--> AgentCore Gateway (CUSTOM_JWT)
    --Gateway execution role--> Managed KB connector: AgenticRetrieveStream --> Managed KB
  ECS task --model calls--> OpenAI API
```

See [architecture.md](architecture.md) for the identity path and the trust decisions.

## What this pattern shows

A **portable agent**: its access to the KB depends only on a JWT, not on where it runs.

- The ECS task role has **no** `bedrock-agentcore:InvokeGateway` and no Bedrock
  permission. It could not reach the KB with SigV4 even if the code tried, and the image
  contains no AWS SDK.
- `./run-local.sh` runs the same image on your machine with no AWS credentials inside
  the container, and it still answers. ECS is one host among others (Kubernetes, another
  cloud, on premises).
- The Gateway accepts only tokens issued to the agent's Cognito client with the
  `northstar-kb/retrieve` scope. A valid token from the same pool but another client is
  rejected; the smoke test proves it.

How this differs from the other patterns:

| | Pattern 1 | Pattern 2 (this one) | Pattern 3 |
|---|---|---|---|
| Who calls the Gateway | AgentCore Runtime | Your container | The model provider's servers |
| Gateway auth | IAM (SigV4) | JWT | JWT |
| Where the token lives | No token | Inside your infrastructure | Handed to a third party per request |
| Who holds the Cognito secret | Nobody | The app (Secrets Manager, injected by ECS) | The operator only (read with IAM) |

The OpenAI Agents SDK can do both styles: `MCPServerStreamableHttp` (this pattern, your
code calls the Gateway) and `HostedMCPTool` (OpenAI's servers call it, as in Pattern 3).

## What gets deployed

All of these are in one CloudFormation stack (`STACK_NAME`, default
`mkb-openai-agents-ecs`), and nothing is shared with other patterns:

- An S3 bucket for the corpus and a **Managed Knowledge Base** with an S3 data source,
  loaded from the shared [root corpus](../../corpus/README.md).
- A **Cognito user pool** for machine-to-machine tokens only: no users, no sign-in, two
  confidential clients allowed the client credentials grant. `openai-agents-app` gets
  the `northstar-kb/retrieve` scope and is the only client the Gateway accepts.
  `rejection-probe` exists only so the smoke test can show that another client's token
  is refused. Access tokens last 5 minutes, the Cognito minimum.
- An **AgentCore Gateway** with `CUSTOM_JWT` inbound auth and a Managed KB connector
  target exposing only `AgenticRetrieveStream`. The KB ID is fixed in the target and
  never appears in the tool schema.
- An **ECS Fargate service** (ARM64, one task) in private subnets of a new VPC, with one
  NAT gateway for outbound traffic. No load balancer, no public IP, and a security group
  with no inbound rule. ECS Exec is enabled for the SSM port forward.
- Two **Secrets Manager** secrets, the Cognito client secret and the OpenAI key, created
  with a placeholder. `./deploy.sh` writes the real values, so they never appear in
  CloudFormation. ECS injects them into the container at start-up with the task
  execution role.
- IAM roles: KB service role, Gateway execution role, task execution role (pull the
  image, read the two secrets, write logs), and the task role (ECS Exec only).

## Cost

While the stack exists, it costs roughly USD 1.50 a day in us-east-1, mostly the NAT
gateway (about USD 1.10) and the Fargate task (about USD 0.40). Model usage is billed
by OpenAI. Run `./destroy.sh` when you are done.

## Prerequisites

- Python 3.12 via [uv](https://docs.astral.sh/uv/), AWS CLI v2, Node.js (for the CDK
  CLI through `npx`), and Docker, Finch, or Colima to build the image.
- The [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html)
  for the AWS CLI, used by `./run-ui.sh` and `scripts/ask-agent.sh`.
- AWS credentials in your terminal for the target account, with permission to deploy
  the stack, `cognito-idp:DescribeUserPoolClient` on its user pool,
  `secretsmanager:GetSecretValue` and `secretsmanager:PutSecretValue` on its two
  secrets, and `ssm:StartSession` / `ecs:ExecuteCommand` on its task.
- An OpenAI API key with credits. Set a usage limit on the project first.

## Run it

```bash
./bootstrap.sh            # tools, venv from uv.lock, .env from .env.example
# add OPENAI_API_KEY to .env
./deploy.sh               # cdk deploy, secrets, ingestion, JWT smoke test (no OpenAI)
./run-ui.sh               # UI of the ECS task at http://localhost:8501 through SSM
./run-local.sh            # same image on this machine, no AWS credentials inside
./test.sh                 # format, lint, types, unit and contract tests (no AWS calls)
./test.sh --e2e           # Gateway check, then two questions on ECS and locally
./destroy.sh              # lists everything, asks for confirmation, deletes
```

`./deploy.sh` takes the same flags as Pattern 1 (`--skip-bootstrap`, `--skip-ingest`,
`--skip-smoke`, `--yes`). After changing `OPENAI_API_KEY`, rerun `./deploy.sh`: it
updates the secret and restarts the task.

`./run-ui.sh` and `./run-local.sh` both open the same Streamlit console. The first
reaches the agent running in ECS through an SSM tunnel that only IAM can open. The
second runs the agent in a local container: your credentials are used once, before the
container starts, to read the Cognito client secret, and no `AWS_*` variable or `~/.aws`
directory reaches the container. Its port is published on `127.0.0.1` only.

## Debugging one layer at a time

| Command | Layer | Costs OpenAI usage | If it fails, look at |
|---|---|---|---|
| `scripts/generate-corpus.sh` | Corpus | No | Generator `FACTS`, question and answer YAML |
| `scripts/ingest.sh` | Managed KB ingestion | No | Data source status, KB role S3 access |
| `.venv/bin/python scripts/direct_retrieve.py` | Managed KB `Retrieve` | No | Ingestion, KB configuration |
| `.venv/bin/python scripts/gateway_smoke.py` | Gateway with the agent's JWT | No | Cognito clients and scope, Gateway authorizer, target, Gateway role |
| `scripts/ask-agent.sh "<question>"` | Agent in the ECS task | Yes | Task logs, secrets, OpenAI key, NAT egress |
| `./run-local.sh --ask "<question>"` | Agent in a local container | Yes | OpenAI key, local network |

If `gateway_smoke.py` passes and the agent fails, the problem is in the container
(secrets, model, egress), not in the Gateway or the KB.

## Configuration

`.env` (copied from `.env.example`, ignored by git) holds pattern settings and the
OpenAI key. It never holds AWS credentials.

| Variable | Default | Notes |
|---|---|---|
| `AWS_REGION` | `us-east-1` | Same resolution as Pattern 1 |
| `STACK_NAME` | `mkb-openai-agents-ecs` | |
| `KNOWLEDGE_BASE_NAME` | `northstar-openai-ecs-kb` | |
| `GATEWAY_NAME` | `northstar-openai-ecs-gateway` | Also scopes the Gateway role trust policy |
| `COGNITO_DOMAIN_PREFIX` | `northstar-agent-tokens` | The account ID is appended; no `aws`, `amazon`, or `cognito` |
| `OPENAI_API_KEY` | empty | Written to Secrets Manager by `./deploy.sh`. Never commit or paste it |
| `OPENAI_MODEL` | `gpt-6-luna` | Any model that supports tool calls |

## Data handling

- The agent sends the question and the retrieved passages to OpenAI as model input, so
  OpenAI's data policies for your organization apply. Do not point this pattern at a KB
  whose content may not leave AWS.
- The JWT and both secrets stay inside the container. Neither the token nor the secrets
  are shown in the UI or written to logs; the console shows only the token's scope and
  lifetime. Agents SDK tracing to OpenAI is disabled (`OPENAI_AGENTS_DISABLE_TRACING=1`).

## Troubleshooting

- **The task stops with "unable to retrieve secret from asm".** The task cannot reach
  Secrets Manager. This pattern uses private subnets and a NAT gateway for that reason:
  accounts with VPC Block Public Access in `block-ingress` mode drop traffic from public
  IPs, but not NAT traffic.
- **The agent returns "API key has expired" or another 401 from OpenAI.** Update
  `OPENAI_API_KEY` in `.env` and rerun `./deploy.sh`.

## Cleanup

`./destroy.sh` prints the stack resources and log groups, asks you to type the stack
name, then deletes the stack (bucket and objects, KB and its indexed data, Gateway,
target, user pool and clients, ECS service and cluster, VPC and NAT gateway, both
secrets, the agent log group, roles) and the auto-delete Lambda log groups. Your OpenAI
key itself is not touched.

## Status

Verified end to end on AWS: deployment, ingestion, the Gateway smoke test including the
rejection of another client's token, the SSM tunnel and local container serving the
console, and `./test.sh --e2e`. The agent answers the suggested questions with the
required facts and sources both in the ECS task and in a local container with no AWS
credentials.
