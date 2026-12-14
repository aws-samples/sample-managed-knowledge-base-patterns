variable "region" {
  description = "AWS Region for every resource. The secret and the certificate bucket must be in this Region too."
  type        = string
  default     = "us-east-1"
}

variable "name" {
  description = "Prefix for every resource name. Lowercase letters, digits and hyphens, 3 to 22 characters."
  type        = string
  default     = "example-sharepoint"

  validation {
    # The IAM role name is AmazonBedrockExecutionRoleForKnowledgeBase_<name>,
    # and IAM role names stop at 64 characters.
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,20}[a-z0-9]$", var.name))
    error_message = "name must be 3 to 22 lowercase letters, digits or hyphens, and start and end with a letter or digit."
  }
}

# Microsoft Entra tenant id (GUID) and the SharePoint site collections to crawl.
variable "tenant_id" {
  description = "Microsoft Entra tenant id (GUID)."
  type        = string
}

variable "site_urls" {
  description = "SharePoint site collections to crawl, for example https://contoso.sharepoint.com/sites/example-site."
  type        = list(string)
}

# Existing Secrets Manager secret. For SharePoint app-only certificate auth
# the JSON body is:
#   {
#     "clientId":            "<entra application (client) id>",
#     "certificatePassword": "<password protecting the .p12>",
#     "privateKey":          "<base64 PKCS#8 private key, no PEM header>",
#     "clientSecret":        "<entra client secret>"
#   }
# clientId and certificatePassword are the load-bearing pair.
variable "secret_arn" {
  description = "ARN of the existing Secrets Manager secret holding the SharePoint app credentials."
  type        = string
}

# Existing S3 object holding the PKCS#12 bundle whose public certificate is
# registered on the Entra app.
variable "cert_bucket" {
  description = "Name of the existing S3 bucket holding the PKCS#12 bundle."
  type        = string
}

variable "cert_key" {
  description = "S3 key of the PKCS#12 bundle, for example certs/sharepoint.p12."
  type        = string
}

# Document-level access control. Requires the Entra app to hold SharePoint
# Online Sites.FullControl.All (or Sites.Selected with a per-site grant) plus
# Microsoft Graph Sites.Read.All, User.Read.All and GroupMember.Read.All.
variable "acl_enabled" {
  description = "Turn on document-level access control for the SharePoint data source."
  type        = bool
  default     = true
}

variable "start_ingestion_on_apply" {
  description = "Start an ingestion job from Terraform after the data source is created. Runs the AWS CLI on the machine running Terraform."
  type        = bool
  default     = false
}

variable "wait_for_ingestion" {
  description = "When start_ingestion_on_apply is true, keep apply running until the ingestion job finishes (up to 30 minutes), and fail the apply if the job fails."
  type        = bool
  default     = false
}
