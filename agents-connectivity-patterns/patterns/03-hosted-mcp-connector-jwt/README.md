# Pattern 3: a model provider's hosted MCP connector with a JWT

A model provider's API answers questions from an Amazon Bedrock Managed Knowledge Base.
Your code never opens an MCP connection: it passes the AgentCore Gateway URL and a
short-lived JWT to the provider, and **the provider's service calls the Gateway** on your
behalf. The Gateway authenticates that third-party caller with a Cognito token, then
reaches the KB with its own IAM role.

The same Gateway serves three providers:

- **Claude** through the Messages API MCP connector (Anthropic);
- **Gemini** through remote MCP in the Interactions API (Google);
- **OpenAI** through the remote MCP tool in the Responses API.

```
Local app --provider API key--> Claude API, Gemini API, or OpenAI API
  Provider's servers --MCP over HTTPS, Bearer JWT--> AgentCore Gateway (CUSTOM_JWT)
    --Gateway execution role--> Managed KB connector: AgenticRetrieveStream --> Managed KB
```

See [architecture.md](architecture.md) for the identity path and the trust decisions.

## What this pattern shows

In Patterns 1 and 2, your own code calls the Gateway. Here the MCP caller is a service
you do not operate, on a network you do not control. That changes the identity story:

- The caller has no AWS credentials, so SigV4 is not an option. The Gateway uses
  `CUSTOM_JWT` inbound auth.
- You hand a bearer token to a third party on every request. The token is the whole
  credential, so it is scoped to one OAuth scope and lives five minutes.
- **One Cognito app client per provider.** Each provider gets tokens from its own client
  and secret. Disabling one client cuts off that provider only, and the `client_id` claim
  tells you which provider made a call.
- The Gateway must be reachable from the public internet.
- Retrieved passages leave AWS and pass through the provider; see
  [Data handling](#data-handling).

Nothing on the AWS side is specific to a provider. Any provider that can call a remote
MCP server with a bearer token can use this Gateway. Adding one is a client module in
`app/src/`, an entry in `PROVIDERS` in `scripts/pattern.py`, and one more Cognito app
client in `infra/stack.py`.

This is not the same as Pattern 2, which also uses OpenAI: there, the OpenAI Agents SDK
runs in your container and your code makes the MCP call. Here, OpenAI's servers make it.

## How the providers differ

| | Claude (Messages API) | Gemini (Interactions API) | OpenAI (Responses API) |
|---|---|---|---|
| Provider API key | `ANTHROPIC_API_KEY` | `GEMINI_API_KEY` | `OPENAI_API_KEY` |
| MCP server declaration | `mcp_servers` plus an `mcp_toolset` in `tools` | A `mcp_server` entry in `tools` | A `mcp` entry in `tools` |
| Where the JWT goes | `authorization_token`; Anthropic adds the header | `headers.Authorization` | `authorization`; OpenAI adds the header |
| Tool allowlist | `default_config` disabled, then `configs` | `allowed_tools` | `allowed_tools` |
| Approval before a call | None | None | Required by default; skipped for the retrieval tool only |
| Response | `mcp_tool_use` and `mcp_tool_result` content blocks | `mcp_server_tool_call` and `mcp_server_tool_result` steps | One `mcp_call` item with arguments and output |
| Tool name in the response | As listed by the Gateway | Prefixed `<server name>:` | As listed by the Gateway |
| Data retention | Standard; the connector is not eligible for zero data retention | The request sets `store: false`; free tier data may be used by Google | The request sets `store: false`; your organization's retention settings apply |
| Verified live | Yes | Yes | Yes |

The approval row is the one real policy difference. OpenAI holds every MCP call for your
approval unless told otherwise, so data leaves only with consent. This sample skips
approval for `managed-kb___AgenticRetrieveStream` by name, a read-only retrieval over
synthetic data; any tool added to the Gateway later would still need approval.

## What gets deployed

All of these are in one CloudFormation stack (`STACK_NAME`, default
`mkb-hosted-mcp-connector`), and nothing is shared with other patterns:

- An S3 bucket for the corpus and a **Managed Knowledge Base** with an S3 data source.
  The corpus is the shared [root corpus](../../corpus/README.md); this pattern uploads its
  own copy. Embedding, parsing, chunking, and reranking are all managed.
- A **Cognito user pool** that only issues machine-to-machine tokens: no users, no
  sign-in, one resource server scope, `northstar-kb/retrieve`, and one confidential app
  client per provider (`claude-mcp-connector`, `gemini-mcp-connector`,
  `openai-mcp-connector`) allowed the client credentials grant. Access tokens are valid
  for 5 minutes, the Cognito minimum.
- An **AgentCore Gateway** with `CUSTOM_JWT` inbound auth that accepts only tokens from
  that pool, issued to those clients, carrying that scope. It has a Managed KB connector
  target named `managed-kb` that enables only `AgenticRetrieveStream`. The KB ID is
  bound in the target configuration and never appears in the tool schema.
- Two IAM roles: the KB service role (read the bucket) and the Gateway execution role
  (retrieve from this KB only).

No agent compute is deployed. The agent loop (deciding to search, calling the tool,
writing the answer) runs in the provider's API.

## Prerequisites

- Python 3.12 via [uv](https://docs.astral.sh/uv/), AWS CLI v2, and Node.js (for the CDK
  CLI through `npx`). No container tool is needed.
- AWS credentials in your terminal for the target account, plus permission to deploy the
  stack and `cognito-idp:DescribeUserPoolClient` on the pattern's user pool (the app
  reads the client secrets with it).
- An API key for at least one provider, for the model questions only. Deploying and the
  smoke test never call a provider.
  - Claude: an Anthropic API key. Set a monthly spend limit on it before you test.
  - Gemini: a Google AI Studio API key. The free tier is enough for the tests.
  - OpenAI: an OpenAI API key with credits. Set a usage limit on the project first.

## Run it

```bash
./bootstrap.sh                          # tools, venv from uv.lock, .env from .env.example
./deploy.sh                             # cdk deploy, ingestion, JWT smoke test (no provider)
# add one or more provider keys to .env
scripts/ask-model.sh --provider gemini  # one question through Gemini
scripts/ask-model.sh --provider claude  # one question through Claude
scripts/ask-model.sh --provider openai  # one question through OpenAI
./run-ui.sh                             # Streamlit at http://localhost:8501
./test.sh                               # format, lint, types, unit and contract tests
./test.sh --e2e                         # Gateway checks, then two questions per provider key
./destroy.sh                            # lists everything, asks for confirmation, deletes
```

`./deploy.sh` takes the same flags as Pattern 1 (`--skip-bootstrap`, `--skip-ingest`,
`--skip-smoke`, `--yes`). `ask-model.sh` defaults to `PROVIDER` in `.env`.
`./test.sh --e2e` skips any provider whose key is not set, and runs the two smoke-test
questions by default; set `E2E_QUESTIONS=all` or a comma-separated list of ids for more.

## Debugging one layer at a time

| Command | Layer | Costs provider usage | If it fails, look at |
|---|---|---|---|
| `scripts/generate-corpus.sh` | Corpus | No | Generator `FACTS`, question and answer YAML |
| `scripts/ingest.sh` | Managed KB ingestion | No | Data source status, KB role S3 access |
| `.venv/bin/python scripts/direct_retrieve.py` | Managed KB `Retrieve` | No | Ingestion, KB configuration |
| `.venv/bin/python scripts/gateway_smoke.py` | Gateway with each provider's JWT | No | Cognito clients, scope, Gateway authorizer, target, Gateway role |
| `scripts/ask-model.sh` | Provider → Gateway | Yes | API key, model, Gateway reachability from the provider |

`gateway_smoke.py` presents exactly the tokens the app gives to each provider, and also
checks that the Gateway rejects a request with no token and one with a malformed token.
If it passes and `ask-model.sh` fails, the problem is between the provider and the
Gateway, not in AWS.

## Configuration

`.env` (copied from `.env.example`, ignored by git) holds pattern settings and the
provider API keys. It never holds AWS credentials.

| Variable | Default | Notes |
|---|---|---|
| `AWS_REGION` | `us-east-1` | Same resolution as Pattern 1 |
| `STACK_NAME` | `mkb-hosted-mcp-connector` | |
| `KNOWLEDGE_BASE_NAME` | `northstar-hosted-mcp-kb` | |
| `GATEWAY_NAME` | `northstar-hosted-mcp-gateway` | Also scopes the Gateway role trust policy |
| `COGNITO_DOMAIN_PREFIX` | `northstar-mcp-tokens` | The account ID is appended; no `aws`, `amazon`, or `cognito` |
| `PROVIDER` | `claude` | Default for `ask-model.sh` and the UI: `claude`, `gemini`, or `openai` |
| `ANTHROPIC_API_KEY` | empty | Only for Claude calls. Never commit or paste it |
| `CLAUDE_MODEL` | `claude-haiku-4-5-20251001` | Any model that supports the MCP connector |
| `GEMINI_API_KEY` | empty | Only for Gemini calls. Never commit or paste it |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Any model that supports remote MCP |
| `OPENAI_API_KEY` | empty | Only for OpenAI calls. Never commit or paste it |
| `OPENAI_MODEL` | `gpt-6-luna` | Any model that supports the remote MCP tool |

## Data handling

- Retrieved passages and tool definitions are sent to the provider you call.
  - **Anthropic**: per Anthropic's documentation, the MCP connector is not covered by
    zero data retention, and data is retained under Anthropic's standard policy.
  - **Google**: the request sets `store: false`, so the interaction is not kept for
    follow-up turns. On the free tier, Google may use requests and responses to improve
    its products. Use a paid tier for anything other than synthetic data.
  - **OpenAI**: the request sets `store: false`. Per OpenAI's documentation, the MCP tool
    is compatible with zero data retention and data residency for organizations that
    have them, up to the point data is sent to the MCP server.

  Do not point this pattern at a KB whose content may not leave AWS.
- The JWT is sent to the provider in every request. It is useless after five minutes,
  works only for this Gateway's single retrieval tool, and the app fetches a new one per
  question.
- The Cognito client secrets are read from Cognito at run time and held in memory only.
  They are never stack outputs, never written to disk, and never logged. Token values are
  never displayed; the console shows only their scope and lifetime.

## Hardening options

- **Restrict the Gateway to the providers' networks.** Anthropic publishes the
  [stable IP ranges](https://platform.claude.com/docs/en/api/ip-addresses) it uses for
  outbound MCP calls. The Gateway resource has a WAF configuration property; associating
  an AWS WAF web ACL that allows only those ranges would stop a leaked token from working
  anywhere else. This sample does not do it yet. Confirm Gateway WAF support in your
  Region, and whether your other providers publish their ranges, first.
- **Revoke one provider.** Token revocation is enabled on each app client. Rotating or
  deleting one provider's client stops new tokens for that provider only.

## Cleanup

`./destroy.sh` prints the stack resources and log groups, asks you to type the stack
name, then deletes the stack (bucket and objects, KB and its indexed data, Gateway,
target, user pool and app clients, roles) and the auto-delete Lambda log groups. Your
provider API keys and their usage history are not touched.

## What the first runs showed

- **Gemini (verified).** Google's servers called the Gateway with the JWT and got the
  expected sources, in about 10 seconds per question. Gemini names the tool
  `<server name>:<tool>` (`northstar_kb:managed-kb___AgenticRetrieveStream`) and returns
  the MCP result as a JSON string; the client handles both. Model availability changes
  often on the free tier: `gemini-2.5-flash` is closed to new users, and the larger Flash
  models returned 503 (high demand) or timed out, so the default is
  `gemini-3.5-flash-lite`.
- **Claude (verified).** Anthropic's servers called the Gateway with the JWT and got the
  expected sources, in about 9 seconds per question with `claude-haiku-4-5`. The tool
  name comes back unchanged. On the first run, Haiku sent the tool's `content` as a
  plain string instead of an object; the Gateway rejected it with a validation error and
  Claude retried with the right shape. The system prompt now gives the expected
  argument shape, and later runs made one call per question. The client keeps only the
  text written after the last tool result, so the narration around a retry ("Let me
  correct that format") is not part of the answer.
- **OpenAI (verified).** OpenAI's servers called the Gateway with the JWT and got the
  expected sources on the first run, in about 12 seconds per question with
  `gpt-6-luna`. The tool name comes back unchanged, the call ran without an approval
  step, and the documented `mcp_call` shape matched.
- The connectors support only MCP tool calls, so the KB's live retrieval trace
  (`notifications/message`) is not visible through the provider. The smoke test still
  shows it.
