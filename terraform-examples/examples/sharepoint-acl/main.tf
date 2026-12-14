###############################################################################
# Amazon Bedrock managed knowledge base with a SharePoint connector and
# document-level access control (ACL).
#
# Requires the hashicorp/aws provider >= 6.56.0, which is when
# managed_knowledge_base_connector_configuration was added.
#
# Prerequisites created outside Terraform (see PREREQUISITES at the bottom):
#   * A Microsoft Entra app registration with the ACL permission set, holding
#     the public half of a certificate.
#   * The matching PKCS#12 bundle uploaded to S3.
#   * A Secrets Manager secret holding the client id and certificate password.
#
# Set every input variable in terraform.tfvars (start from
# terraform.tfvars.example). variables.tf describes each one.
###############################################################################

terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.56.0"
    }
    time = {
      source  = "hashicorp/time"
      version = ">= 0.9"
    }
  }
}

provider "aws" {
  region = local.region
}

# Input variables (variables.tf) mapped onto the names the rest of this file
# uses.
locals {
  region = var.region
  name   = var.name

  tenant_id = var.tenant_id
  site_urls = var.site_urls

  secret_arn = var.secret_arn

  cert_bucket = var.cert_bucket
  cert_key    = var.cert_key

  acl_enabled = var.acl_enabled
}

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  bucket_arn = "arn:aws:s3:::${local.cert_bucket}"
}

###############################################################################
# Knowledge base execution role
###############################################################################

data "aws_iam_policy_document" "kb_trust" {
  statement {
    sid     = "TrustPolicyStatement"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["bedrock.amazonaws.com"]
    }

    # Confused-deputy protection: only your account, only knowledge bases.
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:bedrock:${local.region}:${local.account_id}:knowledge-base/*"]
    }
  }
}

data "aws_iam_policy_document" "kb_access" {
  statement {
    sid       = "CloudWatchWritePermissionStatement"
    effect    = "Allow"
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["AWS/Bedrock/KnowledgeBases"]
    }
  }

  statement {
    sid    = "SecretsManagerGetStatement"
    effect = "Allow"
    actions = [
      "secretsmanager:GetSecretValue",
      "secretsmanager:PutSecretValue",
    ]
    resources = [local.secret_arn]
  }

  statement {
    sid       = "S3ListBucketStatement"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.bucket_arn]
    condition {
      test     = "StringEquals"
      variable = "aws:ResourceAccount"
      values   = [local.account_id]
    }
  }

  statement {
    sid     = "S3GetObjectStatement"
    effect  = "Allow"
    actions = ["s3:GetObject"]
    # The connector also probes for a sibling "<key>.metadata.json". Granting
    # only the .p12 itself is a common cause of a data source that creates and
    # then fails.
    resources = [
      local.bucket_arn,
      "${local.bucket_arn}/${local.cert_key}",
      "${local.bucket_arn}/${local.cert_key}.metadata.json",
    ]
    condition {
      test     = "StringEquals"
      variable = "aws:ResourceAccount"
      values   = [local.account_id]
    }
  }

  # Note: no bedrock:InvokeModel. A MANAGED knowledge base embeds with a
  # service-managed model, so the role needs no model permissions.
}

resource "aws_iam_role" "kb" {
  name                 = "AmazonBedrockExecutionRoleForKnowledgeBase_${local.name}"
  description          = "Amazon Bedrock managed knowledge base service role."
  assume_role_policy   = data.aws_iam_policy_document.kb_trust.json
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "kb" {
  name   = "kb-access"
  role   = aws_iam_role.kb.id
  policy = data.aws_iam_policy_document.kb_access.json
}

# Bedrock validates this role synchronously, and IAM needs a few seconds to
# propagate. Without a wait you get intermittent failures that look like
# misconfiguration but are pure timing:
#   CreateKnowledgeBase -> "unable to assume role"
#   CreateDataSource    -> "The connector secret could not be read using the
#                          knowledge base role"
#
# The triggers are the important part. depends_on alone only delays the first
# create, so later pointing the stack at a different secret reintroduces the
# race. Keying on the policy document makes the wait recur whenever the policy
# changes.
resource "time_sleep" "iam_propagation" {
  depends_on      = [aws_iam_role_policy.kb]
  create_duration = "20s"

  triggers = {
    role_arn = aws_iam_role.kb.arn
    policy   = data.aws_iam_policy_document.kb_access.json
  }
}

###############################################################################
# Knowledge base
###############################################################################

resource "aws_bedrockagent_knowledge_base" "this" {
  name     = "${local.name}-kb"
  role_arn = aws_iam_role.kb.arn

  knowledge_base_configuration {
    type = "MANAGED"

    managed_knowledge_base_configuration {
      # MANAGED means Bedrock selects and operates the embedding model and the
      # vector store. Do not set embedding_model_arn, and do not add a
      # storage_configuration block.
      embedding_model_type = "MANAGED"
    }
  }

  depends_on = [time_sleep.iam_propagation]
}

###############################################################################
# SharePoint data source
###############################################################################

resource "aws_bedrockagent_data_source" "sharepoint" {
  knowledge_base_id = aws_bedrockagent_knowledge_base.this.id
  name              = "${local.name}-ds"

  data_source_configuration {
    type = "MANAGED_KNOWLEDGE_BASE_CONNECTOR"

    managed_knowledge_base_connector_configuration {
      # connector_parameters is an opaque JSON string. The provider does not
      # validate its contents, so a typo surfaces at apply time as a service
      # validation error rather than at plan time.
      connector_parameters = jsonencode({
        type       = "SHAREPOINT"
        version    = "1"
        aclEnabled = local.acl_enabled

        # The service defaults these two on create and echoes them back on
        # read. Because the field is an opaque string, Terraform cannot
        # normalize them, so omitting them leaves a spurious in-place update in
        # every plan. crawlIdentities mirrors aclEnabled, and
        # maxFileSizeInMegaBytes is a string, not a number.
        crawlIdentities     = local.acl_enabled
        filterConfiguration = { maxFileSizeInMegaBytes = "500" }

        connectionConfiguration = {
          tenantId = local.tenant_id
          # ENTRA_ID_APP_ONLY is app-only auth. With certificateS3Path present
          # the connector uses the certificate. To use a client secret instead,
          # drop certificateS3Path and add "entraIdAppOnlyWithClientSecret":
          # true to the secret body - but note client-secret auth cannot do ACL.
          authType  = "ENTRA_ID_APP_ONLY"
          secretArn = local.secret_arn
          certificateS3Path = {
            s3BucketName = local.cert_bucket
            s3KeyName    = local.cert_key
          }
        }

        dataEntityConfiguration = {
          crawlFiles = true
          crawlPages = true
          siteUrls   = local.site_urls
        }
      })

      # Also defaulted on by the service, and likewise a spurious diff if
      # left out.
      media_extraction_configuration {
        image_extraction_configuration {
          image_extraction_status = "ENABLED"
        }
      }
    }
  }

  # vector_ingestion_configuration is deliberately omitted. A managed embedding
  # model rejects an explicit chunking strategy with "A chunking strategy cannot
  # be specified with a managed embedding model."

  # CreateDataSource validates credentials synchronously: it reads the secret
  # using the role above, then authenticates to Microsoft. Depend on the wait,
  # not on the policy.
  depends_on = [time_sleep.iam_propagation]
}

###############################################################################
# Optional: start the first ingestion job during apply
###############################################################################

# With start_ingestion_on_apply = true, this runs StartIngestionJob through the
# AWS CLI once the data source exists, and again if the data source is
# replaced. It does not wait for the crawl by default: a SharePoint crawl can
# run for hours. Set wait_for_ingestion = true to poll GetIngestionJob and fail
# the apply unless the job ends COMPLETE.
#
# The command runs with /bin/sh on the machine running Terraform, using the
# same AWS credentials from the environment.
resource "terraform_data" "start_ingestion" {
  count = var.start_ingestion_on_apply ? 1 : 0

  triggers_replace = {
    data_source_id = aws_bedrockagent_data_source.sharepoint.data_source_id
  }

  provisioner "local-exec" {
    environment = {
      REGION = local.region
      KB_ID  = aws_bedrockagent_knowledge_base.this.id
      DS_ID  = aws_bedrockagent_data_source.sharepoint.data_source_id
      WAIT   = tostring(var.wait_for_ingestion)
    }

    command = <<-EOT
      set -e
      job_id=$(aws bedrock-agent start-ingestion-job --region "$REGION" \
        --knowledge-base-id "$KB_ID" --data-source-id "$DS_ID" \
        --query ingestionJob.ingestionJobId --output text)
      echo "Started ingestion job $job_id"
      [ "$WAIT" = "true" ] || exit 0
      # Up to 30 minutes.
      for _ in $(seq 1 120); do
        status=$(aws bedrock-agent get-ingestion-job --region "$REGION" \
          --knowledge-base-id "$KB_ID" --data-source-id "$DS_ID" \
          --ingestion-job-id "$job_id" --query ingestionJob.status --output text)
        echo "Ingestion job $job_id: $status"
        case "$status" in
          COMPLETE) exit 0 ;;
          FAILED | STOPPED) exit 1 ;;
        esac
        sleep 15
      done
      echo "Ingestion job $job_id is still running; check it with get-ingestion-job."
      exit 1
    EOT
  }
}

###############################################################################
# Outputs
###############################################################################

output "knowledge_base_id" {
  value = aws_bedrockagent_knowledge_base.this.id
}

output "data_source_id" {
  value = aws_bedrockagent_data_source.sharepoint.data_source_id
}

# Creating the data source does not crawl anything. Start the first sync
# explicitly (or set start_ingestion_on_apply), then schedule it however you
# normally would.
output "start_ingestion_command" {
  value = join(" ", [
    "aws bedrock-agent start-ingestion-job",
    "--region ${local.region}",
    "--knowledge-base-id ${aws_bedrockagent_knowledge_base.this.id}",
    "--data-source-id ${aws_bedrockagent_data_source.sharepoint.data_source_id}",
  ])
}

###############################################################################
# PREREQUISITES (outside Terraform)
###############################################################################
#
# 1. Entra app registration, with admin consent granted for:
#      SharePoint Online: Sites.FullControl.All
#        (or Sites.Selected plus a per-site fullcontrol grant, for least
#        privilege)
#      Microsoft Graph:   Sites.Read.All, User.Read.All, GroupMember.Read.All
#
#    User.Read.All and GroupMember.Read.All are what let the connector resolve
#    SharePoint principals into users and groups. Without ACL you only need
#    Sites.Read.All on both resources.
#
# 2. A certificate registered on that app. Upload the public certificate to the
#    app's keyCredentials and put the matching PKCS#12 bundle in S3.
#
#    The thumbprint of the .p12 in S3 must match the certificate currently on
#    the app. Rotating the app's key without replacing the S3 object produces:
#      "Microsoft rejected the certificate-signed authentication request."
#
# 3. A Secrets Manager secret in the same account and region as the knowledge
#    base, with the JSON body shown on the secret_arn variable in
#    variables.tf.
#
###############################################################################
# QUERYING WITH ACL
###############################################################################
#
# With aclEnabled, Retrieve filters results to what the caller may see. Pass the
# end user's identity in userContext:
#
#   aws bedrock-agent-runtime retrieve \
#     --region us-east-1 \
#     --knowledge-base-id <kb-id> \
#     --retrieval-query '{"text":"quarterly revenue"}' \
#     --user-context '{"userId":"alice@contoso.com"}'
#
# The userId is the SharePoint principal, normally the user principal name.
#
# Enforcement fails closed: omit userContext on an ACL-enabled knowledge base
# and you get zero results rather than everything. An empty result set is
# therefore ambiguous - it can mean "no matches" or "identity not authorized" -
# so verify with an identity you know has access before concluding the crawl
# failed.
###############################################################################
