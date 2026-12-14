# Pattern 3 architecture

```mermaid
flowchart LR
    APP["Local app\n(script or Streamlit)"] -->|"1. client credentials, provider's client\n(secret read with your IAM creds)"| COG["Cognito user pool\nM2M only, one client per provider"]
    COG -->|"5-minute access token\nscope northstar-kb/retrieve"| APP
    APP -->|"2. API key + Gateway URL + token"| PROV["Model provider API\nClaude (Anthropic)\nGemini (Google)\nResponses (OpenAI)"]

    subgraph AWS["Pattern 3 stack"]
        GW["AgentCore Gateway\nCUSTOM_JWT inbound"]
        TGT["Target managed-kb\nAgenticRetrieveStream only"]
        GROLE["Gateway execution role"]
        KB["Managed Knowledge Base"]
        S3["Corpus bucket"]
        KBROLE["KB service role"]
        COG
        GW --> TGT
        TGT -->|"assumes"| GROLE
        GROLE -->|"bedrock:AgenticRetrieveStream"| KB
        KBROLE -. "s3:GetObject" .-> S3
        S3 -->|"managed ingestion"| KB
    end

    PROV -->|"3. MCP over HTTPS\nBearer token"| GW
    GW -. "validates against\nOIDC discovery" .-> COG
```

## Identity path

| Hop | Presented credential | Checked by |
|---|---|---|
| App → Cognito | The provider's app client ID and secret (HTTP Basic) | Cognito: client credentials grant allowed, scope allowed |
| App → provider API | Anthropic, Google, or OpenAI API key | The provider |
| Provider → Gateway | Bearer JWT from Cognito | Gateway `CUSTOM_JWT`: signature and issuer (from the pool's OIDC discovery URL), `client_id` in `allowedClients`, `scope` in `allowedScopes` |
| Gateway → Managed KB | Gateway execution role | KB-scoped `GetKnowledgeBase`, `Retrieve`, `GetDocumentContent`; `AgenticRetrieveStream` on `*` |
| KB → corpus bucket | KB service role | `s3:ListBucket` and `s3:GetObject` on this bucket |

Cognito client-credentials tokens carry `client_id` and `scope` but no `aud` claim, so
`allowedClients` and `allowedScopes`, not `allowedAudience`, bind the token to this
Gateway.

## Trust decisions

- **Why a JWT and not SigV4.** The Gateway's caller is the provider's service, which has
  no AWS identity. A bearer token is the only credential these APIs can forward:
  `authorization_token` for Claude, an `Authorization` header for Gemini, and
  `authorization` for OpenAI.
- **Why one app client per provider.** Each third party holds its own credential. If a
  provider leaks or misuses tokens, you disable its client and the other provider keeps
  working. The `client_id` claim also records which provider called. All clients share
  one scope because all get exactly the same access.
- **Why machine-to-machine and not a user token.** This pattern isolates the third-party
  caller. Per-user access (a user's token forwarded so the KB filters by ACL) is a
  different concern; it is covered by the `agentcore-access-control` pattern in the
  public sample repository.
- **Why five minutes.** The token is the whole credential and it leaves your control, so
  it should expire before it is useful to anyone who might see it. The app fetches a
  fresh token per question, so nothing needs to outlive one request.
- **Why the secrets are read from Cognito at run time.** Storing them in Secrets Manager
  or `.env` would add a second copy to protect. Reading them with
  `cognito-idp:DescribeUserPoolClient` keeps one source of truth and makes access to them
  an IAM decision.
- **Why allowlist the tool in the request.** Every request enables only
  `managed-kb___AgenticRetrieveStream`, so adding a target to the Gateway later does not
  silently widen what the model can call.
- **Why skip OpenAI's approval for one tool only.** OpenAI requires approval before each
  MCP call by default. The request skips it for the retrieval tool by name, which is
  read-only over synthetic data. Approval stays on for anything else, so a tool added to
  the Gateway later would not run without consent.

## What the model sees

`tools/list` returns one tool, `managed-kb___AgenticRetrieveStream`, whose input is only
`messages`. The KB ID is set in the target's
`parameterValues.retrievers[].configuration.knowledgeBase.knowledgeBaseId` and is not
exposed through `parameterOverrides`.

## Result handling

Each provider client turns its response into the same `AskResult` (answer, tool calls,
sources, token usage):

- Claude returns `mcp_tool_use` blocks (what Claude asked the tool), `mcp_tool_result`
  blocks (what the Gateway returned), and `text` blocks (the answer).
- Gemini returns `mcp_server_tool_call` and `mcp_server_tool_result` steps, and
  `model_output` steps with the answer. Tool names come back as `<server name>:<tool>`,
  and the client strips the prefix.
- OpenAI returns one `mcp_call` item per call, holding both the arguments (a JSON
  string) and the Gateway's output, and a `message` item with the answer.

Tool results hold the same JSON as Pattern 1: `results[]` with each source in
`metadata._document_id` and `metadata._source_uri`, plus a `generatedResponse`. The app
reads sources from the tool results, not from the answer text, and treats an answer as
grounded only if at least one tool call succeeded and returned sources.
