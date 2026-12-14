# Managed Knowledge Base connectivity patterns

Three independently deployable samples of agents retrieving from **Amazon Bedrock
Managed Knowledge Bases** through **Amazon Bedrock AgentCore Gateway**.

This is a Managed Knowledge Base sample first. Every pattern uses a KB with managed
embedding, managed parsing, and managed reranking, and exposes it to agents through
Gateway's Managed KB connector as a single tool: `AgenticRetrieveStream`. The agent
frameworks and hosting choices show different ways to reach that same managed
retrieval, each with a different identity and trust boundary.


## Patterns

| Pattern | Agent runs on | MCP call made by | Gateway auth | 
|---|---|---|---|
| [01-strands-runtime-sigv4](patterns/01-strands-runtime-sigv4/) | AgentCore Runtime (Strands) | The Runtime | IAM / SigV4 | 
| [02-openai-agents-sdk-ecs-jwt](patterns/02-openai-agents-sdk-ecs-jwt/) | ECS Fargate (OpenAI Agents SDK + Streamlit) | The ECS app | JWT (Cognito, M2M) | 
| [03-hosted-mcp-connector-jwt](patterns/03-hosted-mcp-connector-jwt/) | Claude, Gemini, or OpenAI APIs | The provider's hosted MCP connector | JWT (Cognito, M2M, one client per provider) | 

- **Pattern 1 (AWS-native):** a Strands agent on AgentCore Runtime signs its Gateway
  calls with the Runtime's IAM role. No Cognito, JWT, or API keys anywhere.
- **Pattern 2 (portable agent service):** the OpenAI Agents SDK runs in a container on
  ECS Fargate and calls Gateway with a JWT. The ECS task role cannot invoke Gateway,
  so the same image works locally with no AWS credentials. There is no load balancer:
  the console is reached through an SSM port forward.
- **Pattern 3 (provider-hosted MCP):** a model provider's API calls Gateway through its
  hosted MCP connector, so the provider's service makes the MCP call. The same Gateway
  serves Claude (Anthropic), Gemini (Google), and OpenAI. Your code hands the provider a
  five-minute Cognito token from that provider's own app client, scoped to the one
  retrieval tool, and retrieved passages pass through the provider.

Patterns 2 and 3 use the same identity, a Cognito machine-to-machine JWT. What differs
is who opens the MCP connection and holds the token: your container in Pattern 2, the
provider's servers in Pattern 3.

## How the patterns relate

Each pattern is self-contained: it deploys its own KB, corpus bucket, Gateway,
target, IAM roles, and identity configuration, and it keeps its deployment state in
its own `build/` directory. Deploying, testing, or destroying one pattern never
touches another. Code is deliberately duplicated rather than shared, so each pattern
reads on its own.

The one shared input is the synthetic corpus in [`corpus/`](corpus/README.md): five
policy documents for **Northstar Fleet Services**, a fictional company that runs
connected e-bike fleets, plus suggested questions and the facts each answer must
contain. Every pattern uploads its own copy of these documents into its own bucket and
KB. To use a pattern in another repository, copy its directory and `corpus/`
together.

## Repository layout

```text
.
├── corpus/                 Shared synthetic corpus and its deterministic generator
│   ├── documents/          The five Northstar policy documents
│   ├── suggested-questions.yaml
│   ├── expected-answers.yaml
│   └── generate_corpus.py
└── patterns/
    ├── 01-strands-runtime-sigv4/
    │   ├── deploy.sh       One command: corpus check, infra, ingestion, smoke test
    │   ├── destroy.sh      Lists everything, asks for confirmation, deletes
    │   ├── run-ui.sh       Local Streamlit test console
    │   ├── test.sh         Format, lint, types, unit and contract tests
    │   ├── infra/          CDK (Python) stack
    │   ├── agent/          Agent container
    │   ├── scripts/        Step scripts for layer-by-layer debugging
    │   └── tests/
    ├── 02-openai-agents-sdk-ecs-jwt/
    │   ├── deploy.sh, destroy.sh, test.sh   Same entry points as Pattern 1
    │   ├── run-ui.sh       Console of the ECS task, through an SSM port forward
    │   ├── run-local.sh    Same image on this machine, no AWS credentials inside
    │   ├── infra/          CDK (Python) stack: KB, Gateway, Cognito, ECS service
    │   ├── agent/          Agent image: OpenAI Agents SDK + Streamlit
    │   ├── scripts/        Step scripts for layer-by-layer debugging
    │   └── tests/
    └── 03-hosted-mcp-connector-jwt/
        ├── deploy.sh, destroy.sh, run-ui.sh, test.sh   Same entry points as Pattern 1
        ├── infra/          CDK (Python) stack, one Cognito app client per provider
        ├── app/src/        Claude, Gemini, and OpenAI clients (no agent container)
        ├── scripts/        Step scripts, including ask-model.sh --provider <name>
        └── tests/
```

## Getting this sample

This sample lives in the
[sample-managed-knowledge-base-patterns](https://github.com/aws-samples/sample-managed-knowledge-base-patterns)
repository alongside other patterns that share no code with it. To get only this one,
have Git fetch only this directory. With `--filter=blob:none`, the file contents of the
other patterns are never downloaded.

```bash
# Clone the repository structure without any file contents
git clone --filter=blob:none --sparse \
  https://github.com/aws-samples/sample-managed-knowledge-base-patterns.git
cd sample-managed-knowledge-base-patterns

# Fetch only this sample
git sparse-checkout set agents-connectivity-patterns
cd agents-connectivity-patterns
```

This fetches all three patterns and the shared `corpus/` they deploy from.

## Getting started

Each pattern deploys from its own directory with the same commands. For Pattern 1:

```bash
cd patterns/01-strands-runtime-sigv4
./bootstrap.sh   # check tools, create the venv from uv.lock, create .env
./deploy.sh      # deploy and verify this pattern only
./run-ui.sh      # ask the suggested questions in Streamlit
./destroy.sh     # remove everything this pattern created
```

`./deploy.sh` uses the AWS credentials in your terminal, the same ones that
`aws sts get-caller-identity` returns. Before it changes anything, it prints the
account, identity, Region, and stack. Each pattern's README covers its prerequisites,
configuration, and troubleshooting: [Pattern 1](patterns/01-strands-runtime-sigv4/README.md),
[Pattern 2](patterns/02-openai-agents-sdk-ecs-jwt/README.md),
[Pattern 3](patterns/03-hosted-mcp-connector-jwt/README.md).

### Prerequisites

- Python 3.12 via [uv](https://docs.astral.sh/uv/), AWS CLI v2, and Node.js (for the AWS
  CDK CLI through `npx`). Patterns 1 and 2 also need Docker or Finch to build their
  agent image.
- Pattern 2 also needs the AWS Session Manager plugin and an OpenAI API key. Pattern 3
  needs an API key for at least one model provider.
- An AWS account with CDK bootstrapped in a Region that supports Managed Knowledge
  Bases with the Gateway integration (us-east-1 by default).

## Verifying a pattern

Every pattern is built to be debugged one layer at a time:

1. Corpus: the committed documents match the generator.
2. Managed KB: ingestion completes and direct `Retrieve` returns the expected sources.
3. Gateway: `tools/list` shows only the `AgenticRetrieveStream` tool, and `tools/call`
   returns the required facts and sources.
4. Agent: every suggested question gets an answer that contains its required facts,
   cites the expected documents, and comes from the retrieval tool.

If direct retrieval works but the Gateway call fails, look at Gateway auth, the
target configuration, or IAM, not the agent. Tests check facts, sources, and tool use,
never exact wording. An answer with no retrieved sources counts as a failure.

## Security principles

- The KB ID is fixed in the Gateway target configuration. No model or user can choose
  it, and it never appears in the tool schema.
- Each pattern has its own least-privilege Gateway execution role, scoped to its own
  KB.
- Gateway auth never defaults to `NONE` or `AUTHENTICATE_ONLY`.
- Tokens, API keys, and authorization headers are never displayed or logged, and
  AWS credentials are never sent to a model provider (Anthropic, Google, or OpenAI).
- Secrets live in an ignored `.env` locally and in a secret store when deployed.
