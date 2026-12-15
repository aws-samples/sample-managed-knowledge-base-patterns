###############################################################################
# Amazon Bedrock managed knowledge base over an S3 bucket, with nothing to set
# up first.
#
# Creates an S3 bucket, uploads the sample files in docs/, and creates the
# knowledge base execution role, a MANAGED knowledge base, and an S3 data
# source. Optionally starts the first ingestion job during apply.
#
# Requires the hashicorp/aws provider >= 6.56.0, which is when
# managed_knowledge_base_connector_configuration was added.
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
  region = var.region
}

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  docs_dir   = "${path.module}/docs"
  docs       = fileset(local.docs_dir, "*.md")
  prefix     = "docs/"
}

###############################################################################
# Bucket and sample documents
###############################################################################

resource "aws_s3_bucket" "docs" {
  bucket_prefix = "${var.name}-docs-"

  # A sample: let terraform destroy delete the bucket with its objects in it.
  force_destroy = true
}

# New buckets already default to Object Ownership "bucket owner enforced" (ACLs
# off) and SSE-S3 encryption. Public access is blocked explicitly here.
resource "aws_s3_bucket_public_access_block" "docs" {
  bucket                  = aws_s3_bucket.docs.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

data "aws_iam_policy_document" "docs_bucket" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.docs.arn, "${aws_s3_bucket.docs.arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "docs" {
  bucket = aws_s3_bucket.docs.id
  policy = data.aws_iam_policy_document.docs_bucket.json

  depends_on = [aws_s3_bucket_public_access_block.docs]
}

resource "aws_s3_object" "docs" {
  for_each = local.docs

  bucket       = aws_s3_bucket.docs.id
  key          = "${local.prefix}${each.value}"
  source       = "${local.docs_dir}/${each.value}"
  etag         = filemd5("${local.docs_dir}/${each.value}")
  content_type = "text/markdown"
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
      values   = ["arn:aws:bedrock:${var.region}:${local.account_id}:knowledge-base/*"]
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
    sid       = "S3ListBucketStatement"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.docs.arn]
    condition {
      test     = "StringEquals"
      variable = "aws:ResourceAccount"
      values   = [local.account_id]
    }
  }

  statement {
    sid       = "S3GetObjectStatement"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.docs.arn}/*"]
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
  name                 = "AmazonBedrockExecutionRoleForKnowledgeBase_${var.name}"
  description          = "Amazon Bedrock managed knowledge base service role."
  assume_role_policy   = data.aws_iam_policy_document.kb_trust.json
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "kb" {
  name   = "kb-access"
  role   = aws_iam_role.kb.id
  policy = data.aws_iam_policy_document.kb_access.json
}

# Bedrock validates the role synchronously, and IAM needs a few seconds to
# propagate. The triggers make the wait recur whenever the policy changes, not
# only on the first create. See the sharepoint-acl example for the details.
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
  name     = "${var.name}-kb"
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
# S3 data source
###############################################################################

resource "aws_bedrockagent_data_source" "s3" {
  knowledge_base_id = aws_bedrockagent_knowledge_base.this.id
  name              = "${var.name}-s3"

  # Remove the indexed content with the data source, so destroy leaves nothing
  # behind.
  data_deletion_policy = "DELETE"

  data_source_configuration {
    # A managed knowledge base takes every source, S3 included, through
    # MANAGED_KNOWLEDGE_BASE_CONNECTOR. The s3_configuration block is for
    # knowledge bases with your own vector store.
    type = "MANAGED_KNOWLEDGE_BASE_CONNECTOR"

    managed_knowledge_base_connector_configuration {
      # connector_parameters is an opaque JSON string. The provider does not
      # validate its contents, so a typo surfaces at apply time as a service
      # validation error rather than at plan time.
      connector_parameters = jsonencode({
        type       = "S3"
        version    = "1"
        aclEnabled = false

        connectionConfiguration = {
          bucketName           = aws_s3_bucket.docs.id
          bucketOwnerAccountId = local.account_id
        }

        # The service defaults maxFileSizeInMegaBytes on create and echoes it
        # back on read. Because the field is an opaque string, Terraform cannot
        # normalize it. Omitting it fails the first apply with "Provider
        # produced inconsistent result after apply" (tested with provider
        # 6.75.0), and would leave a spurious in-place update in every plan
        # after that. The value is a string, not a number.
        filterConfiguration = {
          inclusionPrefixes      = [local.prefix]
          maxFileSizeInMegaBytes = "500"
        }
      })

      # Also defaulted on by the service, and fails the first apply the same
      # way if left out.
      media_extraction_configuration {
        image_extraction_configuration {
          image_extraction_status = "ENABLED"
        }
      }
    }
  }

  # vector_ingestion_configuration is deliberately omitted. A managed embedding
  # model rejects an explicit chunking strategy.

  # CreateDataSource checks that the role can read the bucket, so the policy
  # must have propagated first.
  depends_on = [time_sleep.iam_propagation]
}

###############################################################################
# Optional: start an ingestion job during apply
###############################################################################

# Creating the data source does not crawl anything. With
# start_ingestion_on_apply = true, this runs StartIngestionJob through the AWS
# CLI after the data source and documents exist, and again whenever the data
# source is replaced or a document changes. With wait_for_ingestion = true it
# polls GetIngestionJob and fails the apply unless the job ends COMPLETE.
#
# The command runs with /bin/sh on the machine running Terraform, using the
# same AWS credentials from the environment.
resource "terraform_data" "start_ingestion" {
  count = var.start_ingestion_on_apply ? 1 : 0

  triggers_replace = {
    data_source_id = aws_bedrockagent_data_source.s3.data_source_id
    documents      = { for k, o in aws_s3_object.docs : k => o.etag }
  }

  provisioner "local-exec" {
    environment = {
      REGION = var.region
      KB_ID  = aws_bedrockagent_knowledge_base.this.id
      DS_ID  = aws_bedrockagent_data_source.s3.data_source_id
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

  depends_on = [aws_s3_object.docs]
}

###############################################################################
# Outputs
###############################################################################

output "knowledge_base_id" {
  value = aws_bedrockagent_knowledge_base.this.id
}

output "knowledge_base_arn" {
  value = aws_bedrockagent_knowledge_base.this.arn
}

output "data_source_id" {
  value = aws_bedrockagent_data_source.s3.data_source_id
}

output "bucket_name" {
  value = aws_s3_bucket.docs.id
}

output "role_arn" {
  value = aws_iam_role.kb.arn
}

# Start a sync yourself, for example when start_ingestion_on_apply is false or
# after you add files to the bucket outside Terraform.
output "start_ingestion_command" {
  value = join(" ", [
    "aws bedrock-agent start-ingestion-job",
    "--region ${var.region}",
    "--knowledge-base-id ${aws_bedrockagent_knowledge_base.this.id}",
    "--data-source-id ${aws_bedrockagent_data_source.s3.data_source_id}",
  ])
}

output "retrieve_command" {
  value = join(" ", [
    "aws bedrock-agent-runtime retrieve",
    "--region ${var.region}",
    "--knowledge-base-id ${aws_bedrockagent_knowledge_base.this.id}",
    "--retrieval-query '{\"text\":\"What is the hotel limit in London?\"}'",
  ])
}
