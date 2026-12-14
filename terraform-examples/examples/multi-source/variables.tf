variable "region" {
  description = "AWS Region for every resource. The SharePoint secret and certificate bucket must be in this Region too."
  type        = string
  default     = "us-east-1"
}

variable "name" {
  description = "Prefix for every resource name. Lowercase letters, digits and hyphens, 3 to 22 characters."
  type        = string
  default     = "tfex-multi"

  validation {
    # The IAM role name is AmazonBedrockExecutionRoleForKnowledgeBase_<name>,
    # and IAM role names stop at 64 characters. S3 bucket names must be
    # lowercase.
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,20}[a-z0-9]$", var.name))
    error_message = "name must be 3 to 22 lowercase letters, digits or hyphens, and start and end with a letter or digit."
  }
}

###############################################################################
# SharePoint data source (off by default)
###############################################################################

# With enable_sharepoint = false, the example deploys the knowledge base with
# the S3 data source only, and the variables below are ignored. Turn it on once
# the SharePoint prerequisites exist (see the sharepoint-acl example).
variable "enable_sharepoint" {
  description = "Add the SharePoint data source. Needs every sharepoint_* variable set."
  type        = bool
  default     = false

  # Checking other variables here needs Terraform 1.9 or later.
  validation {
    condition = !var.enable_sharepoint || alltrue([
      var.sharepoint_tenant_id != null,
      length(var.sharepoint_site_urls) > 0,
      var.sharepoint_secret_arn != null,
      var.sharepoint_cert_bucket != null,
      var.sharepoint_cert_key != null,
    ])
    error_message = "enable_sharepoint = true needs sharepoint_tenant_id, sharepoint_site_urls, sharepoint_secret_arn, sharepoint_cert_bucket and sharepoint_cert_key."
  }
}

variable "sharepoint_tenant_id" {
  description = "Microsoft Entra tenant id (GUID)."
  type        = string
  default     = null
}

variable "sharepoint_site_urls" {
  description = "SharePoint site collections to crawl."
  type        = list(string)
  default     = []
}

# Same JSON body as in the sharepoint-acl example: clientId and
# certificatePassword are the load-bearing pair.
variable "sharepoint_secret_arn" {
  description = "ARN of the existing Secrets Manager secret holding the SharePoint app credentials."
  type        = string
  default     = null
}

variable "sharepoint_cert_bucket" {
  description = "Name of the existing S3 bucket holding the PKCS#12 bundle registered on the Entra app."
  type        = string
  default     = null
}

variable "sharepoint_cert_key" {
  description = "S3 key of the PKCS#12 bundle."
  type        = string
  default     = null
}

variable "sharepoint_acl_enabled" {
  description = "Turn on document-level access control for the SharePoint data source."
  type        = bool
  default     = true
}

###############################################################################
# Optional ingestion on apply
###############################################################################

variable "start_ingestion_on_apply" {
  description = "Start an ingestion job for each data source after it is created. Runs the AWS CLI on the machine running Terraform."
  type        = bool
  default     = false
}

variable "wait_for_ingestion" {
  description = "When start_ingestion_on_apply is true, keep apply running until each ingestion job finishes (up to 30 minutes), and fail the apply if a job fails."
  type        = bool
  default     = false
}
