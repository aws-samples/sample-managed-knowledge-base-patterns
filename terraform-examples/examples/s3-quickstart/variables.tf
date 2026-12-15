variable "region" {
  description = "AWS Region for every resource. Must be a Region where Amazon Bedrock managed knowledge bases are available."
  type        = string
  default     = "us-east-1"
}

variable "name" {
  description = "Prefix for every resource name. Lowercase letters, digits and hyphens, 3 to 22 characters."
  type        = string
  default     = "tfex-quickstart"

  validation {
    # The IAM role name is AmazonBedrockExecutionRoleForKnowledgeBase_<name>,
    # and IAM role names stop at 64 characters. S3 bucket names must be
    # lowercase.
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,20}[a-z0-9]$", var.name))
    error_message = "name must be 3 to 22 lowercase letters, digits or hyphens, and start and end with a letter or digit."
  }
}

variable "start_ingestion_on_apply" {
  description = "Start an ingestion job from Terraform after the data source is created, and again whenever a sample document changes. Runs the AWS CLI on the machine running Terraform."
  type        = bool
  default     = false
}

variable "wait_for_ingestion" {
  description = "When start_ingestion_on_apply is true, keep apply running until the ingestion job finishes, and fail the apply if the job fails."
  type        = bool
  default     = true
}
