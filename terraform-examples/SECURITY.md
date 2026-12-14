# Security Policy

## Reporting a vulnerability

If you discover a potential security issue in this sample, we ask that you notify AWS/Amazon Security via our [vulnerability reporting page](https://aws.amazon.com/security/vulnerability-reporting/) or directly via email to aws-security@amazon.com.

Please do not create a public GitHub issue for a security vulnerability.

Remove identifiers from anything you share. Terraform output, plans, and state files for these examples include AWS account IDs, knowledge base and data source IDs, bucket names, role ARNs, Secrets Manager secret ARNs, and Microsoft Entra tenant IDs.

## What the examples grant

Read this before changing the IAM policy documents in any example's `main.tf`.

- **The knowledge base role trusts only Amazon Bedrock knowledge bases in your account.** The trust policy allows `bedrock.amazonaws.com` with an `aws:SourceAccount` condition on your account and an `aws:SourceArn` condition of `arn:aws:bedrock:<region>:<account>:knowledge-base/*`.
- **The role reads only what its data sources need.**
  - All examples: `cloudwatch:PutMetricData`, limited to the `AWS/Bedrock/KnowledgeBases` namespace.
  - S3 data source (`s3-quickstart`, `multi-source`): `s3:ListBucket` on the example's bucket and `s3:GetObject` on its objects, with an `aws:ResourceAccount` condition.
  - SharePoint data source (`sharepoint-acl`, and `multi-source` with `enable_sharepoint = true`): `secretsmanager:GetSecretValue` and `secretsmanager:PutSecretValue` on the one connector secret, `s3:ListBucket` on the certificate bucket, and `s3:GetObject` on the `.p12` key and its `.metadata.json` sibling, with an `aws:ResourceAccount` condition.
  - No `bedrock:InvokeModel`. A MANAGED knowledge base embeds with a service-managed model.
- **The example buckets are private.** Block Public Access is on, ACLs are off (the default for new buckets), objects use SSE-S3 (also the default), and the bucket policy denies requests that don't use TLS. `force_destroy = true` lets `terraform destroy` delete the bucket and every object in it. Remove it before you put documents you care about in the bucket.
- **The sample documents are fictitious.** The S3 data sources have document-level access control turned off (`aclEnabled = false`), so every identity that can call `Retrieve` on the knowledge base can read them.

## Document-level access control (SharePoint)

With `aclEnabled`, `Retrieve` filters results to what the identity in `userContext.userId` may see in SharePoint. Bedrock trusts the `userId` it is given. Your application must take it from a verified sign-in, never from the end user's input. Anyone who can call `bedrock:Retrieve` directly can pass any `userId`, so limit that permission to the application.

Enforcement fails closed: a `Retrieve` call without `userContext` returns nothing from an ACL-enabled data source. These examples did not test how a knowledge base with one ACL-enabled data source and one without (the `multi-source` example with SharePoint on) answers a call without `userContext`. Test that with your own identities before you rely on it.

## The optional ingestion trigger

With `start_ingestion_on_apply = true`, Terraform runs the AWS CLI on the machine running Terraform, with the same credentials Terraform uses. The command calls only `bedrock:StartIngestionJob` and `bedrock:GetIngestionJob`. Its inputs are the Region and the knowledge base and data source IDs, passed as environment variables and quoted in the shell command.

## Terraform state

The state file holds the IDs and ARNs above and the sample documents' keys and ETags. It does not hold the SharePoint secret's value: Terraform only receives the secret's ARN. Keep state in a backend with access control and encryption, such as an S3 backend, before you use these examples beyond a test account. The `.gitignore` in this directory keeps state files, plans, and `terraform.tfvars` out of Git.

## Reporting scope

This sample is for learning and adaptation. Report security issues through the process above, so that everyone who builds on it gets the fixes.
