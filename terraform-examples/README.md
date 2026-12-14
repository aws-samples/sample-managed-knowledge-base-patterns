# Terraform examples for Amazon Bedrock Managed Knowledge Base

These examples show how to create an [Amazon Bedrock managed knowledge base](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-build-managed.html) and its data sources with Terraform and the `hashicorp/aws` provider. A managed knowledge base (`knowledge_base_configuration.type = "MANAGED"`) is one where Amazon Bedrock picks and runs the embedding model and the vector store, so the Terraform has no vector database, no embedding model ARN, and no chunking settings in it.

Each example is a small root module that you can read top to bottom, copy, and change. They share no code. They show what is possible; they are not a reusable module.

| Example | What it creates | Prerequisites | Tested |
| --- | --- | --- | --- |
| [`s3-quickstart`](examples/s3-quickstart/) | An S3 bucket with two sample documents, the knowledge base role, a managed knowledge base, and an S3 data source | None | Applied, synced, queried, and destroyed in `us-east-1` |
| [`sharepoint-acl`](examples/sharepoint-acl/) | The knowledge base role, a managed knowledge base, and a SharePoint data source with document-level access control (ACL) | A Microsoft Entra app, a certificate in S3, and a Secrets Manager secret | `validate` and `plan` only |
| [`multi-source`](examples/multi-source/) | One managed knowledge base with an S3 data source and, optionally, a SharePoint data source | None for S3. The SharePoint prerequisites when `enable_sharepoint = true` | `validate` and `plan` only |

## How the Terraform maps to the API

The examples have the same parts in the same order. The comments in each `main.tf` explain each part; these are the points that are easy to get wrong.

- **Every data source is a connector, S3 included.** A managed knowledge base takes every data source through `data_source_configuration.type = "MANAGED_KNOWLEDGE_BASE_CONNECTOR"`, and `connector_parameters.type` picks the source (`S3`, `SHAREPOINT`, and so on). The `s3_configuration` block in the provider is for knowledge bases with your own vector store. See [Connect a data source](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-connect-ds.html).
- **`connector_parameters` is an opaque JSON string.** The provider doesn't validate it, so a wrong field name fails at apply time, not at plan time. Each connector's fields are on its page in the user guide, for example [Amazon S3](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-ds-s3.html) and [Microsoft SharePoint](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-ds-sharepoint.html).
- **Write out the fields the service fills in.** On create, the service adds defaults such as `filterConfiguration.maxFileSizeInMegaBytes = "500"` and an image extraction setting of `ENABLED`, and returns them on every read. Terraform can't tell those defaults from a change you made. With provider 6.75.0, leaving them out of an S3 data source made the first apply fail with `Provider produced inconsistent result after apply`, and the data source was left tainted. The examples set them explicitly.
- **Wait for IAM before Bedrock checks the role.** `CreateKnowledgeBase` and `CreateDataSource` check the role when you call them, and a new or changed IAM policy takes a few seconds to take effect. A `time_sleep` keyed on the role ARN and the policy document waits 20 seconds after every policy change, not only the first.
- **No chunking strategy.** A managed embedding model rejects `vector_ingestion_configuration` with a chunking strategy, so the examples leave that block out.
- **No model permissions.** The knowledge base role needs no `bedrock:InvokeModel`, because the embedding model is service-managed.

## Starting the first ingestion

Creating a data source doesn't read any documents. A sync (an ingestion job) does. The examples offer two ways to start it.

**1. Run the command from the output (default).** Each example outputs `start_ingestion_command` (`start_ingestion_commands` in `multi-source`, one per data source). Run it after `terraform apply`, and add a [sync schedule](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-sync.html) or your own scheduler for later syncs. Terraform stays in charge of configuration only, and an apply never waits for a crawl.

**2. Start it from Terraform.** Set `start_ingestion_on_apply = true`. A `terraform_data` resource with a `local-exec` provisioner runs `aws bedrock-agent start-ingestion-job` once the data source exists. It runs again only when its triggers change: when the data source is replaced, and in `s3-quickstart` also when a sample document changes. With `wait_for_ingestion = true` it polls `get-ingestion-job` every 15 seconds for up to 30 minutes, and fails the apply unless the job ends `COMPLETE`.

| | `wait_for_ingestion` default | Why |
| --- | --- | --- |
| `s3-quickstart` | `true` | The two sample files synced in 2 to 3 minutes in testing. When apply finishes, the knowledge base answers queries, and a failed sync fails the apply. |
| `sharepoint-acl` | `false` | A SharePoint crawl can take hours. The apply returns once the job starts. |
| `multi-source` | `false` | Same as SharePoint. A managed knowledge base runs up to 50 ingestion jobs at once ([quotas](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-quotas.html)), so the S3 and SharePoint jobs start side by side. |

Option 2 needs the AWS CLI v2 and `/bin/sh` on the machine running Terraform, and uses the same AWS credentials as Terraform. It doesn't work in an environment without a shell, such as Windows without WSL. A provisioner's result isn't something Terraform can plan, so treat it as a convenience for first deploys and demos, and use a sync schedule for production syncs.

## Getting this sample

This sample is in the [sample-managed-knowledge-base-patterns](https://github.com/aws-samples/sample-managed-knowledge-base-patterns) repository, along with other patterns that share no code with it. To get only this one, have Git fetch only this directory. With `--filter=blob:none`, the file contents of the other patterns are never downloaded.

```bash
# Clone the repository structure without any file contents
git clone --filter=blob:none --sparse \
  https://github.com/aws-samples/sample-managed-knowledge-base-patterns.git
cd sample-managed-knowledge-base-patterns

# Fetch only this sample
git sparse-checkout set terraform-examples
cd terraform-examples
```

Commands below run from the example's directory, for example `examples/s3-quickstart`.

## Prerequisites

- An AWS account in a Region where Amazon Bedrock managed knowledge bases are available. See [Supported AWS Regions](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-regions.html). The examples were tested in US East (N. Virginia) (`us-east-1`).
- Terraform 1.5 or later (1.9 or later for `multi-source`). Tested with Terraform 1.17.2.
- The `hashicorp/aws` provider 6.56.0 or later, which added `managed_knowledge_base_connector_configuration`. Tested with 6.75.0. `terraform init` downloads it.
- The AWS CLI v2, for `start_ingestion_on_apply` and for the commands in each example's outputs.
- AWS credentials for an identity that can create and delete IAM roles and role policies, S3 buckets, bucket policies, and objects, and Amazon Bedrock knowledge bases and data sources. To sync and query, it also needs `bedrock:StartIngestionJob`, `bedrock:GetIngestionJob`, and `bedrock:Retrieve`.

## Cost

Nothing in the examples runs all the time. These charges apply until you destroy the example; check each pricing page for your Region:

- [Amazon Bedrock](https://aws.amazon.com/bedrock/pricing/) managed knowledge base charges for the indexed content and for each sync. The sample documents are three Markdown files of under 1 KB each.
- [Amazon S3](https://aws.amazon.com/s3/pricing/) storage and requests for the sample documents.
- For SharePoint: the Secrets Manager secret and the certificate object, which you create outside these examples.

## Deploy `s3-quickstart`

```bash
cd examples/s3-quickstart
cp terraform.tfvars.example terraform.tfvars   # set name to something that identifies you
terraform init
terraform apply
```

With the example `terraform.tfvars`, the apply starts a sync and waits for it. Without `start_ingestion_on_apply = true`, run the `start_ingestion_command` output and wait for the job:

```bash
$(terraform output -raw start_ingestion_command)
```

Then query the knowledge base. The `retrieve_command` output runs this query:

```bash
aws bedrock-agent-runtime retrieve \
  --region us-east-1 \
  --knowledge-base-id "$(terraform output -raw knowledge_base_id)" \
  --retrieval-query '{"text":"What is the hotel limit in London?"}'
```

The top result is from `docs/travel-policy.md`, which says the nightly limit is 350 USD in London.

To see that the configuration matches what the service returns, run `terraform plan` again. It reports `No changes`.

## Deploy `sharepoint-acl`

This example is the reference for the SharePoint connector. Its `main.tf` explains each prerequisite, the IAM statements the connector needs, and how to query with ACLs, and the bottom of the file lists the prerequisites in order.

1. Create the prerequisites outside Terraform: an Entra app registration with admin consent for the ACL permission set, a certificate whose public half is on the app and whose PKCS#12 bundle is in S3, and a Secrets Manager secret holding the client ID and certificate password. The `PREREQUISITES` section of `main.tf` lists the exact permissions.
2. Copy `terraform.tfvars.example` to `terraform.tfvars` and replace every value.
3. Run `terraform init` and `terraform apply`. `CreateDataSource` reads the secret and signs in to Microsoft, so a wrong secret, certificate, or permission fails here.
4. Start the first crawl with the `start_ingestion_command` output, or set `start_ingestion_on_apply = true`.

With ACLs on, pass the end user's identity in `userContext` on every `Retrieve` call. Without it, the call returns nothing, which can look like a failed crawl:

```bash
aws bedrock-agent-runtime retrieve \
  --region us-east-1 \
  --knowledge-base-id <kb-id> \
  --retrieval-query '{"text":"quarterly revenue"}' \
  --user-context '{"userId":"alice@contoso.com"}'
```

## Deploy `multi-source`

One knowledge base, one role, and one data source per source. A `Retrieve` call searches all of them.

The S3 data source works without anything set up first, so you can deploy the example with `enable_sharepoint = false` (the default) and add SharePoint later. Setting `enable_sharepoint = true` adds the SharePoint data source and adds the secret and certificate statements to the shared role. Because the IAM wait is keyed on the policy, the apply waits for the new statements before it creates the SharePoint data source. A variable validation stops the plan if SharePoint is on and any `sharepoint_*` value is missing.

```bash
cd examples/multi-source
cp terraform.tfvars.example terraform.tfvars
terraform init
terraform apply
```

## What was tested

- `terraform fmt -check -recursive`, and `terraform init -backend=false` and `terraform validate` in every example. `make check` runs the same commands, and so does the [workflow](../.github/workflows/terraform-examples.yml) on every pull request that changes this directory.
- `terraform plan` of `sharepoint-acl` and `multi-source` (with and without SharePoint) against a real account, using the placeholder values in `terraform.tfvars.example`. A plan doesn't call Microsoft or check the secret.
- `s3-quickstart`, live in `us-east-1`: `terraform apply` with `start_ingestion_on_apply = true`, a second `terraform plan` with no changes, the ingestion job reaching `COMPLETE`, a `Retrieve` call returning the sample documents, and `terraform destroy`.

Not tested: the SharePoint data source against a real Microsoft Entra tenant, and how a knowledge base with one ACL-enabled data source and one without answers a `Retrieve` call without `userContext`.

## Clean up

From the example's directory:

```bash
terraform destroy
```

Deleting a data source with `data_deletion_policy = "DELETE"` removes its indexed content first, which took 9 to 11 minutes for the two sample documents in testing. Terraform shows `Still destroying...` for the data source during that time. The knowledge base took another 4 minutes, so a full destroy took about 14 minutes. `force_destroy = true` on the example buckets lets Terraform delete them with their objects. Resources you created outside Terraform, such as the SharePoint secret and certificate, stay.

## Security

See [SECURITY.md](SECURITY.md) for what each role can do, how document-level access control behaves, and what the optional ingestion trigger runs.

## License

MIT-0. See [LICENSE](../LICENSE).
