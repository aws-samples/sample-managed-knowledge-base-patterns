###############################################################################
# One Amazon Bedrock managed knowledge base with two data sources: an S3 bucket
# that this example creates, and an optional SharePoint site.
#
# A retrieve call searches every data source in the knowledge base at once.
#
# The S3 data source needs nothing set up first. The SharePoint data source is
# off until you set enable_sharepoint = true, because it needs an Entra app, a
# certificate in S3, and a Secrets Manager secret created outside Terraform.
# The sharepoint-acl example explains each of those, and why the SharePoint
# fields below look the way they do.
#
# Requires the hashicorp/aws provider >= 6.56.0, which is when
# managed_knowledge_base_connector_configuration was added.
###############################################################################

terraform {
  # 1.9 for the enable_sharepoint validation, which checks other variables.
  required_version = ">= 1.9"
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

# One role serves every data source in the knowledge base, so it holds the
# permissions of each. The SharePoint statements are added only when the
# SharePoint data source is.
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

  # S3 data source: list the docs bucket and read its objects.
  statement {
    sid       = "DocsListBucketStatement"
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
    sid       = "DocsGetObjectStatement"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.docs.arn}/*"]
    condition {
      test     = "StringEquals"
      variable = "aws:ResourceAccount"
      values   = [local.account_id]
    }
  }

  # SharePoint data source: read (and refresh) the connector secret, and read
  # the certificate bundle.
  dynamic "statement" {
    for_each = var.enable_sharepoint ? [1] : []
    content {
      sid    = "SecretsManagerGetStatement"
      effect = "Allow"
      actions = [
        "secretsmanager:GetSecretValue",
        "secretsmanager:PutSecretValue",
      ]
      resources = [var.sharepoint_secret_arn]
    }
  }

  dynamic "statement" {
    for_each = var.enable_sharepoint ? [1] : []
    content {
      sid       = "CertListBucketStatement"
      effect    = "Allow"
      actions   = ["s3:ListBucket"]
      resources = ["arn:aws:s3:::${var.sharepoint_cert_bucket}"]
      condition {
        test     = "StringEquals"
        variable = "aws:ResourceAccount"
        values   = [local.account_id]
      }
    }
  }

  dynamic "statement" {
    for_each = var.enable_sharepoint ? [1] : []
    content {
      sid     = "CertGetObjectStatement"
      effect  = "Allow"
      actions = ["s3:GetObject"]
      # The connector also probes for a sibling "<key>.metadata.json".
      resources = [
        "arn:aws:s3:::${var.sharepoint_cert_bucket}",
        "arn:aws:s3:::${var.sharepoint_cert_bucket}/${var.sharepoint_cert_key}",
        "arn:aws:s3:::${var.sharepoint_cert_bucket}/${var.sharepoint_cert_key}.metadata.json",
      ]
      condition {
        test     = "StringEquals"
        variable = "aws:ResourceAccount"
        values   = [local.account_id]
      }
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
# propagate. Keyed on the policy, so turning on SharePoint later (which adds
# the secret and certificate statements) waits again before the SharePoint
# data source is created.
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
# Data source 1: S3
###############################################################################

resource "aws_bedrockagent_data_source" "s3" {
  knowledge_base_id    = aws_bedrockagent_knowledge_base.this.id
  name                 = "${var.name}-s3"
  data_deletion_policy = "DELETE"

  data_source_configuration {
    type = "MANAGED_KNOWLEDGE_BASE_CONNECTOR"

    managed_knowledge_base_connector_configuration {
      connector_parameters = jsonencode({
        type       = "S3"
        version    = "1"
        aclEnabled = false

        connectionConfiguration = {
          bucketName           = aws_s3_bucket.docs.id
          bucketOwnerAccountId = local.account_id
        }

        # maxFileSizeInMegaBytes and the media_extraction_configuration block
        # are service defaults, written out so the first apply does not fail
        # with "Provider produced inconsistent result". See s3-quickstart.
        filterConfiguration = {
          inclusionPrefixes      = [local.prefix]
          maxFileSizeInMegaBytes = "500"
        }
      })

      media_extraction_configuration {
        image_extraction_configuration {
          image_extraction_status = "ENABLED"
        }
      }
    }
  }

  depends_on = [time_sleep.iam_propagation]
}

###############################################################################
# Data source 2: SharePoint (enable_sharepoint = true)
###############################################################################

resource "aws_bedrockagent_data_source" "sharepoint" {
  count = var.enable_sharepoint ? 1 : 0

  knowledge_base_id = aws_bedrockagent_knowledge_base.this.id
  name              = "${var.name}-sharepoint"

  data_source_configuration {
    type = "MANAGED_KNOWLEDGE_BASE_CONNECTOR"

    managed_knowledge_base_connector_configuration {
      # Same parameters as the sharepoint-acl example, which explains each
      # field, including why crawlIdentities and maxFileSizeInMegaBytes are
      # written out.
      connector_parameters = jsonencode({
        type       = "SHAREPOINT"
        version    = "1"
        aclEnabled = var.sharepoint_acl_enabled

        crawlIdentities     = var.sharepoint_acl_enabled
        filterConfiguration = { maxFileSizeInMegaBytes = "500" }

        connectionConfiguration = {
          tenantId  = var.sharepoint_tenant_id
          authType  = "ENTRA_ID_APP_ONLY"
          secretArn = var.sharepoint_secret_arn
          certificateS3Path = {
            s3BucketName = var.sharepoint_cert_bucket
            s3KeyName    = var.sharepoint_cert_key
          }
        }

        dataEntityConfiguration = {
          crawlFiles = true
          crawlPages = true
          siteUrls   = var.sharepoint_site_urls
        }
      })

      media_extraction_configuration {
        image_extraction_configuration {
          image_extraction_status = "ENABLED"
        }
      }
    }
  }

  # CreateDataSource reads the secret with the role and signs in to Microsoft,
  # so the SharePoint statements must have propagated first.
  depends_on = [time_sleep.iam_propagation]
}

###############################################################################
# Optional: start an ingestion job per data source during apply
###############################################################################

# Each data source syncs on its own ingestion job. A managed knowledge base
# runs up to 50 jobs at once, so the jobs start side by side. Each job starts
# again only if its data source is replaced.
locals {
  data_source_ids = merge(
    { s3 = aws_bedrockagent_data_source.s3.data_source_id },
    var.enable_sharepoint ? { sharepoint = aws_bedrockagent_data_source.sharepoint[0].data_source_id } : {},
  )
}

resource "terraform_data" "start_ingestion" {
  for_each = var.start_ingestion_on_apply ? local.data_source_ids : {}

  triggers_replace = {
    data_source_id = each.value
  }

  provisioner "local-exec" {
    environment = {
      REGION = var.region
      KB_ID  = aws_bedrockagent_knowledge_base.this.id
      DS_ID  = each.value
      WAIT   = tostring(var.wait_for_ingestion)
    }

    command = <<-EOT
      set -e
      job_id=$(aws bedrock-agent start-ingestion-job --region "$REGION" \
        --knowledge-base-id "$KB_ID" --data-source-id "$DS_ID" \
        --query ingestionJob.ingestionJobId --output text)
      echo "Started ingestion job $job_id on data source $DS_ID"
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

output "data_source_ids" {
  value = local.data_source_ids
}

output "bucket_name" {
  value = aws_s3_bucket.docs.id
}

# One command per data source. Creating a data source does not crawl anything.
output "start_ingestion_commands" {
  value = {
    for k, id in local.data_source_ids : k => join(" ", [
      "aws bedrock-agent start-ingestion-job",
      "--region ${var.region}",
      "--knowledge-base-id ${aws_bedrockagent_knowledge_base.this.id}",
      "--data-source-id ${id}",
    ])
  }
}
