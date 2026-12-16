# Managed Knowledge Base Patterns

Reference implementations for [Amazon Bedrock Managed Knowledge Base](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-build-managed.html).

Each pattern in this repository is a separate, self-contained solution. A pattern
deploys on its own, is read on its own, and carries its own architecture notes,
tests, and infrastructure. Nothing is shared between patterns except the license
and the secret scanning that runs across the whole repository, so you can take
one pattern and ignore the rest.

The patterns are written to be read as much as run. Each one records why it is
built the way it is, including the alternatives considered, because the
reasoning is usually the part worth reusing.

## Patterns

| Pattern | What it demonstrates |
| --- | --- |
| [agentcore-access-control](agentcore-access-control/) | A managed knowledge base exposed as MCP tools through Amazon Bedrock AgentCore Gateway, where an AI agent searches on behalf of the signed-in user and layered defenses at the tool and resource layers stop the LLM from retrieving another user's documents. React, Python (Strands Agents), CDK. |
| [agentcore-memory-multiuser](agentcore-memory-multiuser/) | A multi-user assistant where many signed-in users share one managed knowledge base and one Amazon Bedrock AgentCore Memory resource through `AgenticRetrieveStream`. Document ACLs filter each user's sources, conversations and long-term memory stay private to each user, and memory access is scoped by an IAM session tag on a role that only the backend can assume. Python (FastAPI), boto3. |
| [agents-connectivity-patterns](agents-connectivity-patterns/) | Three ways for an agent to reach a managed knowledge base through the Amazon Bedrock AgentCore Gateway Managed KB connector, each with a different identity and trust boundary: a Strands agent on AgentCore Runtime signing with IAM (SigV4), an OpenAI Agents SDK agent on ECS Fargate with a Cognito JWT, and the hosted MCP connectors of Claude, Gemini, and OpenAI with a Cognito JWT for each provider. Each pattern deploys separately and uses the same synthetic corpus. Python (Strands Agents, OpenAI Agents SDK, Streamlit), CDK. |
| [aws-quick-acl](aws-quick-acl/) | AWS Quick connected to a Bedrock Managed Knowledge Base and embedded in your own application, where document-level ACLs give two signed-in users different answers to the same question. React, Node, CDK. |
| [custom-metadata-search](custom-metadata-search/) | Searchable metadata fields in a managed knowledge base, where questions that name an author, a product model, a project, or a status find the right documents even though those words appear only in the documents' metadata. A labeled set of questions measures `Retrieve` before and after `UpdateKnowledgeBase` makes the fields searchable, and a metadata filter built on the server covers the conditions that must always hold. Includes a serverless web app on an AWS Lambda Web Function behind Amazon CloudFront. Python (Boto3), React, TypeScript (Hono), CDK. |
| [ingestion-events](ingestion-events/) | EventBridge events when a sync on a managed knowledge base starts and finishes, built from the vended ingestion logs (subscription filter → Lambda) and a Step Functions poller on GetIngestionJob, with a rate-limited reconciliation sweep for missed starts. Reads only knowledge-base-level logs and job APIs, so it doesn't depend on the data source connector; run with S3 and SharePoint data sources. Python, CDK. |
| [retrieval-instructions](retrieval-instructions/) | Per-tenant retrieval instructions on a shared managed knowledge base, where each tenant gets its own voice, answer format, and pinned instruction version, a metadata filter built on the server keeps each tenant to its own documents, and IAM tag conditions limit which instruction a tenant role can apply. Python, TypeScript, CDK. |
| [tabular-search](tabular-search/) | Tabular search in a managed knowledge base, where `AgenticRetrieveStream` runs model-written code in an isolated sandbox over Excel and CSV files and combines the result with facts from PDF, Word, and Markdown documents. The trace shows which table the code read. Python (Boto3), CDK. |
| [terraform-examples](terraform-examples/) | Small Terraform root modules for a managed knowledge base: a self-contained S3 quickstart, a SharePoint data source with document-level access control, and one knowledge base with several data sources. Shows the connector JSON, the service defaults to write out so plans stay clean, the IAM propagation wait, and an optional first sync during apply. Terraform, hashicorp/aws provider. |
| [unified-search](unified-search/) | Enterprise search and chat over a managed knowledge base with document-level access control, where two authenticated users issuing the same query receive different documents and a third receives nothing. React, NestJS, CDK. |

## Getting one pattern

You almost certainly want a single pattern rather than the whole repository. Git
can fetch just one directory, and with `--filter=blob:none` it does not download
the file contents of the patterns you skipped.

```bash
# Clone the repository structure without any file contents
git clone --filter=blob:none --sparse \
  https://github.com/aws-samples/sample-managed-knowledge-base-patterns.git
cd sample-managed-knowledge-base-patterns

# Fetch only the pattern you want
git sparse-checkout set unified-search

cd unified-search
```

To add a second pattern later, run `git sparse-checkout add <pattern>`. To see
what you currently have, run `git sparse-checkout list`.

## Getting everything

```bash
git clone https://github.com/aws-samples/sample-managed-knowledge-base-patterns.git
cd sample-managed-knowledge-base-patterns
```

## Conventions

Every pattern directory contains a `README.md` that stands alone: prerequisites,
what gets deployed, what it costs, and how to tear it down. Start there rather
than here.

Patterns do not share a build system or a language. Each one declares its own
prerequisites and its own commands, so the pattern's README is the authority on
how to build and test it.

Deploying any pattern creates real AWS resources and incurs charges. Each README
states the standing cost before you start.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Individual patterns may add their own
standards, in which case the pattern directory carries its own
`CONTRIBUTING.md`.

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md). Do not open a public
issue for a security problem.

These are samples intended to be read and adapted, not supported products.
Please still report security issues, because a defect copied out of a sample
propagates.

## License

MIT-0. See [LICENSE](LICENSE).
