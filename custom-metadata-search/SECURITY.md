# Security Policy

## Reporting a vulnerability

If you discover a potential security issue in this sample, we ask that you notify AWS/Amazon Security via our [vulnerability reporting page](https://aws.amazon.com/security/vulnerability-reporting/) or directly via email to aws-security@amazon.com.

Please do not create a public GitHub issue for a security vulnerability.

Remove identifiers from anything you share: AWS account IDs, knowledge base IDs, bucket names, user pool IDs, endpoint domain names, and request IDs appear in this sample's output.

## The security properties this sample depends on

Read this before changing the files named in each property.

### 1. Searchable metadata fields rank results. They don't restrict them.

A searchable field makes matching documents rank higher. Documents that don't match stay in the results. Never use a searchable field where a condition must hold: use a metadata filter, or document-level access control.

The data source has document-level access control turned off (`aclEnabled: false` in `infra/lib/constructs/knowledge-base.ts`), so the knowledge base returns the same reports to every caller. IAM decides who can read them: any identity that can call `bedrock:Retrieve` or `bedrock:AgenticRetrieveStream` on the knowledge base can read every report, whatever its department.

### 2. Only the CloudFront distribution can call the web function.

The endpoint of the web function uses IAM authorization (`WebFunctionAuthType.IAM_AUTH` in `infra/lib/constructs/backend.ts`). The web function's resource-based policy has one statement, which allows `cloudfront.amazonaws.com` to call the endpoint only on behalf of the distribution of this stack (`aws:SourceArn`). CloudFront signs every origin request with origin access control.

Don't change the endpoint to `APPLICATION_MANAGED`. That makes it public, and then the token check of property 3 is the only thing between the internet and the knowledge base.

### 3. The server verifies the user. Lambda doesn't.

IAM authorization proves that a request came through the distribution. It says nothing about which user sent it. Every route of the API is behind `requireUser` in `backend/src/auth.ts`, which verifies the Amazon Cognito ID token of the request: the signature against the keys of the user pool, the issuer, the audience (the app client of this stack), the expiry, and that the token is an ID token.

The audience check needs the ID of the app client. The server reads it from an AWS Systems Manager parameter when it starts, because the ID can't be an environment variable without a circular dependency between the app client, the distribution, and the web function. The parameter isn't a secret.

One execution environment serves many requests at the same time. The verified user lives in the context of each request. Don't move it, or anything derived from it, into a module-level variable: a concurrent request of another user would read it.

### 4. The department filter comes from the verified token, never from the request.

Only members of the `admins` group can search across departments. For other users, `filterFor` in `backend/src/filters.ts` returns a filter on their verified `custom:department`. Both search and ask return `403` before calling Amazon Bedrock if the attribute is missing or empty. Nothing in the request body or in the question can add, change, or remove the filter. `backend/src/app.test.ts` has a test that tries.

Two settings of the user pool keep the attribute trustworthy (`infra/lib/constructs/identity.ts`): users can't sign themselves up, and the app client can't write `custom:department`, so a user can't change their own department.

This filter is how the web app limits what its users see. It is not a permission of the knowledge base: the execution role of the web function can retrieve every report. An application that needs per-document permissions should use document-level access control instead.

### 5. Only administrators change the searchable fields, and that rule is in the application.

`PUT /api/searchable-fields` is behind `requireAdmin`, which requires the `admins` group in the verified token. The server accepts only the six attributes of the sample, each with a fixed type (`FIELDS` in `backend/src/knowledge-base.ts`).

The web function has one execution role for every route, and that role is allowed to call `bedrock:UpdateKnowledgeBase` and to pass the knowledge base role to Amazon Bedrock. So IAM doesn't separate an administrator from another user. The check in the application does. If you need IAM to enforce the difference, run the route that changes the fields as a separate function with its own role.

## What each role can do

| Role                                   | Permissions                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| -------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Knowledge base role                    | `s3:ListBucket` on the documents bucket and `s3:GetObject` on `reports/*`. Trusts only `bedrock.amazonaws.com`, with `aws:SourceAccount` and `aws:SourceArn` conditions that limit it to knowledge bases in your account.                                                                                                                                                                                                                                                           |
| Web function execution role            | On this knowledge base: `bedrock:GetKnowledgeBase`, `bedrock:ListIngestionJobs`, `bedrock:Retrieve`, `bedrock:GetDocumentContent`, and `bedrock:UpdateKnowledgeBase`. `iam:PassRole` on the knowledge base role, only to Amazon Bedrock. `bedrock:AgenticRetrieveStream` and `bedrock:InvokeModelWithResponseStream` on every resource, because they don't support resource-level permissions. `ssm:GetParameter` on the app client ID parameter, and writing to its own two log groups. |
| Roles of the AWS CDK handler functions | What each handler needs during `cdk deploy` and `cdk destroy`: copying the sample files and the code bundle, starting the ingestion job, setting the demo users' password, and emptying the buckets.                                                                                                                                                                                                                                                                                |

## Failure behavior worth knowing

Access fails closed. A request without a valid ID token gets `401` before any route runs. A request sent directly to the endpoint gets `403` from Lambda. A user who isn't an administrator gets `403` when changing the fields. If the server can't load the app client ID, every request fails with `500` instead of skipping the audience check.

Error responses carry a short message that the server writes, and never the details of an AWS error, which can include ARNs. A `ValidationException`, `ConflictException`, or `ThrottlingException` from Amazon Bedrock keeps its status code (`400`, `409`, or `429`) with a fixed message, and any other error is a `500` (`AWS_ERRORS` in `backend/src/app.ts`). The details go to the log group of the web function. A rejected token is logged with the kind of error, such as an expired token, and never with the token or any part of it.

API responses carry `Cache-Control: no-store`. The CloudFront cache policy of `/api/*` includes the `Authorization` header in the cache key, which CloudFront requires in order to forward the header, and caches for at most one second. Together, a response is never served to another user.

The demo users share one generated password, stored in AWS Secrets Manager. A custom resource sets it without putting it into the template, the stack events, or the logs. Anyone who can read the secret can sign in as either demo user. Delete the stack when you finish.

`cdk synth` fails on any cdk-nag AwsSolutions finding that is not acknowledged in `infra/lib/nag-suppressions.ts`. Wildcard permissions are acknowledged by exact finding, so synth reports any wildcard added later. Before production use, work through the acknowledgements: S3 server access logging, AWS WAF and access logs for the distribution, a custom domain with a current TLS policy, and multi-factor authentication for the user pool.

## Reporting scope

This sample is for learning and adaptation. Report security issues through the process above, so that fixes reach everyone who builds on it.
