# Pattern 1: Strands on AgentCore Runtime with SigV4

A Strands agent hosted on Amazon Bedrock AgentCore Runtime answers questions from an
Amazon Bedrock Managed Knowledge Base. The agent reaches the KB only through an
AgentCore Gateway, using IAM (SigV4) at every hop. No Cognito, JWT, or API keys are
involved.

```
Streamlit (local) --InvokeAgentRuntime, SigV4 (your credentials)--> AgentCore Runtime (Strands)
  --MCP over HTTPS, SigV4 (Runtime role)--> AgentCore Gateway (AWS_IAM)
  --Gateway execution role--> Managed KB connector: AgenticRetrieveStream --> Managed KB
```

See [architecture.md](architecture.md) for the identity path and IAM details.

## What gets deployed

All of these are in one CloudFormation stack (`STACK_NAME`, default
`mkb-strands-runtime`), and nothing is shared with other patterns:

- An S3 bucket for the corpus, and a **Managed Knowledge Base** with an S3 data source.
  The corpus itself is the shared [root corpus](../../corpus/README.md); this pattern
  uploads its own copy into its own bucket.
  Embedding, parsing, chunking, and reranking are all managed; no model, vector store,
  or parser is configured.
- An **AgentCore Gateway** with `AWS_IAM` inbound auth, and a Managed KB connector
  target named `managed-kb`. The target enables only `AgenticRetrieveStream`, so the
  agent sees one tool: `managed-kb___AgenticRetrieveStream`. The KB ID is bound in the
  target configuration and never appears in the tool schema.
- An **AgentCore Runtime** running the Strands agent container (ARM64), built from
  `agent/` by CDK.
- Three IAM roles: KB service role (read the bucket), Gateway execution role (retrieve
  from this KB), and Runtime execution role (invoke this Gateway and the model; no
  direct `bedrock:Retrieve`).

## Prerequisites

- Python 3.12 via [uv](https://docs.astral.sh/uv/), AWS CLI v2, Node.js (for the CDK
  CLI through `npx`), and Docker. To use Finch, set `CDK_DOCKER=finch`.
- AWS credentials in your terminal for the target account: whatever
  `aws sts get-caller-identity` returns (exported keys, `AWS_PROFILE`, SSO, or the
  default profile). `./deploy.sh` runs `cdk bootstrap` for that account and Region.
  Managed KBs with Gateway integration are available in us-east-1, us-west-2,
  eu-west-1, eu-west-2, eu-central-1, ap-northeast-1, and ap-southeast-2.
- Permission to deploy the stack, plus `bedrock-agentcore:InvokeAgentRuntime` on the
  Runtime to use the UI, and `bedrock-agentcore:InvokeGateway` on the Gateway to run
  the smoke test.

## Run it

```bash
./bootstrap.sh   # tools, venv from uv.lock, .env from .env.example
# review .env
./deploy.sh      # corpus check, cdk bootstrap + deploy, ingestion, smoke test
./run-ui.sh      # Streamlit at http://localhost:8501
./test.sh        # format, lint, types, unit and contract tests (no AWS calls)
./destroy.sh     # lists everything, asks for confirmation, deletes
```

`./deploy.sh` uses this terminal's AWS credentials. It resolves the account with
`aws sts get-caller-identity` and prints the account, identity, profile, Region, and
stack before changing anything. It is idempotent; rerun it after any failure. It runs
five phases and stops at the first failure:

1. `scripts/generate-corpus.sh`: validate the shared corpus.
2. `cdk bootstrap aws://<account>/<region>`: idempotent. It creates or updates the
   account's shared `CDKToolkit` stack.
3. `cdk deploy`, then write non-secret outputs to `build/stack-outputs.json`. CDK asks
   before applying IAM changes unless you pass `--yes`.
4. `scripts/ingest.sh`: upload the corpus and ingest. Skipped when
   `build/ingestion.json` already records this corpus version for this KB.
5. `scripts/smoke-test.sh`: layer diagnostics, described below.

Flags: `--skip-bootstrap`, `--skip-ingest` (stop after `cdk deploy`), `--skip-smoke`,
and `--yes` (CI). Run `./deploy.sh --help` for details.

`./test.sh --e2e` invokes the deployed agent for every suggested question and checks
required facts, expected sources, and tool use. It costs model and retrieval usage.

## The test console

`./run-ui.sh` opens a Streamlit console at http://localhost:8501:

- **Left sidebar:** how the pattern works, the KB and its ingestion status, and the
  corpus.
- **Middle:** suggested questions (from `corpus/suggested-questions.yaml`) or your own
  question, then the streamed answer and its sources.
- **Right, live trace:** each hop lights up as it happens, with its timing and the
  identity that signs it:
  1. You ask the agent (InvokeAgentRuntime, your credentials)
  2. Agent starts on AgentCore Runtime
  3. Agent connects to AgentCore Gateway (MCP `tools/list`, Runtime role)
  4. Claude decides how to answer
  5. Gateway searches the Managed KB (`AgenticRetrieveStream`, Gateway role). This
     step shows the query the model sent, the connector's live planning and retrieval
     steps with its sub-queries, then the result count, citations, and sources.
  6. Claude writes a grounded answer

The Runtime streams these steps as `trace` events next to the answer text. The
connector's retrieval steps arrive as MCP `notifications/message` while the tool call
runs. The Gateway has `enableResponseStreaming` on so it forwards them, and
`agent/src/gateway_client.py` captures them at the MCP transport, because Strands
itself drops them. If none arrive, the step says so and still shows the final results.
Trace events carry step names, timings, queries, and document names; never retrieved
passages, credentials, or headers.

## Debugging one layer at a time

Each step script also runs on its own:

| Command | Layer | If it fails, look at |
|---|---|---|
| `scripts/generate-corpus.sh` | Corpus | Generator `FACTS`, question and answer YAML |
| `scripts/ingest.sh` | Managed KB ingestion | Data source status, KB role S3 access |
| `.venv/bin/python scripts/direct_retrieve.py` | Managed KB `Retrieve` | Ingestion, KB configuration |
| `.venv/bin/python scripts/gateway_smoke.py` | Gateway MCP with SigV4 | Gateway auth, target status, Gateway role |
| `./test.sh --e2e` or `./run-ui.sh` | Agent on Runtime | Runtime role, model access, agent logs |

If direct `Retrieve` works and the Gateway call fails, the problem is Gateway auth,
the target configuration, or IAM, not the agent. `build/smoke-test.json` records the
results, including the shape of the Gateway tool result.

Agent logs are in CloudWatch under `/aws/bedrock-agentcore/runtimes/<RuntimeId>-DEFAULT`.
They contain only metadata (tool calls, sources, duration), never prompts or answers.

## Configuration

`.env` (copied from `.env.example`) holds pattern settings only. It never holds AWS
credentials, and any `AWS_PROFILE` in it is ignored: choose credentials in the
terminal, for example `export AWS_PROFILE=my-profile`.

| Variable | Default | Notes |
|---|---|---|
| `AWS_REGION` | `us-east-1` | If empty: the terminal's `AWS_REGION`, then `aws configure get region`, then us-east-1 |
| `STACK_NAME` | `mkb-strands-runtime` | |
| `KNOWLEDGE_BASE_NAME` | `northstar-strands-kb` | |
| `GATEWAY_NAME` | `northstar-strands-gateway` | Also scopes the Gateway role trust policy |
| `RUNTIME_NAME` | `northstar_strands_agent` | Letters, digits, and underscores only |
| `MODEL_ID` | `us.anthropic.claude-sonnet-5-5` | US cross-region inference profile |

## Observability

Tracing is off by default. AgentCore traces need CloudWatch Transaction Search, an
account-wide setting that this sample does not change. To opt in, enable Transaction
Search in your account and pass `tracing_enabled=True` to the `Runtime` construct in
`infra/stack.py`.

## Cleanup

`./destroy.sh` prints the stack resources and log groups, asks you to type the stack
name, then deletes the stack (bucket and objects, KB and its indexed data, Gateway,
target, Runtime, roles) and the Runtime and Lambda log groups. It reports what it
cannot delete: the agent image and CDK assets in the account's shared CDK bootstrap
ECR repository and S3 bucket.

## Known gaps to confirm on first deploy

- The `AgenticRetrieveStream` result arrives as one MCP `text` item holding JSON, with
  each result's source in `metadata._document_id` and `metadata._source_uri` (see
  [architecture.md](architecture.md#result-handling)). The parser in
  `agent/src/retrieval_result.py` also accepts structured content, and
  `build/smoke-test.json` records the shape it received.
- If the smoke test fails with AccessDenied from the Gateway, the Gateway role may also
  need `bedrock:InvokeModelWithResponseStream`. The AWS docs disagree on this.
- The live retrieval steps depend on the Gateway forwarding the connector's
  `notifications/message` events. Their exact payload layout isn't documented, so
  `agent/src/trace_events.py` accepts several shapes. `gateway_smoke.py` counts the
  trace events it receives (`trace_notifications` in `build/smoke-test.json`).
