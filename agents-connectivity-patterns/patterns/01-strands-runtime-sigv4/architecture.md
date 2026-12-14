# Pattern 1 architecture

```mermaid
flowchart LR
    BROWSER["Browser"] --> UI["Local Streamlit test app"]
    UI -->|"InvokeAgentRuntime\nSigV4, caller credentials"| RT

    subgraph AWS["Pattern 1 stack"]
        RT["AgentCore Runtime\nStrands agent"]
        RROLE["Runtime execution role"]
        GW["AgentCore Gateway\nAWS_IAM inbound"]
        TGT["Target managed-kb\nAgenticRetrieveStream only"]
        GROLE["Gateway execution role"]
        KB["Managed Knowledge Base"]
        S3["Corpus bucket"]
        KBROLE["KB service role"]

        RROLE -. "credentials" .-> RT
        RT -->|"MCP over HTTPS\nSigV4"| GW
        GW --> TGT
        TGT -->|"assumes"| GROLE
        GROLE -->|"bedrock:AgenticRetrieveStream"| KB
        KBROLE -. "s3:GetObject" .-> S3
        S3 -->|"managed ingestion"| KB
    end
```

## Identity path

| Hop | Signed by | Authorized by |
|---|---|---|
| Streamlit → Runtime | Your local AWS credentials | `bedrock-agentcore:InvokeAgentRuntime` on the Runtime; Runtime inbound auth is the IAM default |
| Runtime → Gateway | Runtime execution role | `bedrock-agentcore:InvokeGateway` on this Gateway ARN only |
| Gateway → Managed KB | Gateway execution role | KB-scoped `GetKnowledgeBase`, `Retrieve`, `GetDocumentContent`; `AgenticRetrieveStream` on `*` |
| KB → corpus bucket | KB service role | `s3:ListBucket` and `s3:GetObject` on this bucket |

The SigV4 service name for the Gateway is `bedrock-agentcore`. The agent signs with
`mcp_proxy_for_aws.client.aws_iam_streamablehttp_client`, which resolves the Runtime
execution role through the default boto3 credential chain. AgentCore workload identity
is not used.

## Trust policies

- **Gateway role:** trusts `bedrock-agentcore.amazonaws.com` with `aws:SourceAccount`
  and `aws:SourceArn` like `gateway/<GATEWAY_NAME>-*`. The Gateway ID (name plus a
  generated suffix) does not exist when the role is created, so the name prefix is the
  tightest scope available in one stack.
- **Runtime role:** created by the CDK `Runtime` construct. It trusts
  `bedrock-agentcore.amazonaws.com` scoped to this account and Runtime name.
- **KB role:** trusts `bedrock.amazonaws.com` with `aws:SourceAccount` and
  `knowledge-base/*` in this account and Region.

## What the model sees

`tools/list` returns one tool, `managed-kb___AgenticRetrieveStream`, whose input is
only `messages`. The KB ID is set in the target's
`parameterValues.retrievers[].configuration.knowledgeBase.knowledgeBaseId` and is not
exposed through `parameterOverrides`. The agent also refuses to start if the Gateway
does not list exactly that tool name.

## Result handling

The connector returns one MCP `text` content item holding JSON: `results[]` and a
`generatedResponse` with the answer and citations. Each result identifies its source
document in `metadata._document_id` (an `s3://` URI) and `metadata._source_uri` (the
HTTPS object URL); classic KBs use `metadata["x-amz-bedrock-kb-source-uri"]` instead,
and the parser accepts all three. The agent turns source URIs into document names, and the final event's `grounded` flag is
true only if at least one tool call succeeded and returned sources. The UI and the
end-to-end tests treat an ungrounded answer as a failure.
