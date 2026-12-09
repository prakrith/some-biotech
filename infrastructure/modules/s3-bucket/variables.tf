variable "bucket_name" {
  description = "Globally unique bucket name, e.g. somebiotech-prod-ngs-raw."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$", var.bucket_name))
    error_message = "Bucket name must be 3-63 chars of lowercase letters, digits and hyphens, starting and ending with a letter or digit."
  }
}

variable "versioning_enabled" {
  description = "Keep prior versions of overwritten/deleted objects."
  type        = bool
  default     = true
}

variable "kms_key_arn" {
  description = "Customer-managed KMS key for SSE-KMS. Null uses SSE-S3 (AES256)."
  type        = string
  default     = null
}

variable "noncurrent_version_expiration_days" {
  description = "Days after which non-current (overwritten/deleted) object versions are permanently removed."
  type        = number
  default     = 90
}

variable "abort_incomplete_multipart_upload_days" {
  description = "Days after which incomplete multipart uploads are cleaned up (large BCL/FASTQ transfers leave these behind on failure)."
  type        = number
  default     = 7
}

variable "transitions" {
  description = "Storage-class transitions for current object versions, e.g. [{ days = 90, storage_class = \"GLACIER_IR\" }]."
  type = list(object({
    days          = number
    storage_class = string
  }))
  default = []
}

variable "object_lock" {
  description = <<-EOT
    WORM protection: object versions can't be deleted or overwritten until the default
    retention period ends. Null disables Object Lock. Once enabled on a bucket it can't be
    turned off. GOVERNANCE can be bypassed by principals with s3:BypassGovernanceRetention;
    COMPLIANCE can't be bypassed by anyone, including root.
  EOT
  type = object({
    mode = string
    days = number
  })
  default = null

  validation {
    condition     = var.object_lock == null || contains(["GOVERNANCE", "COMPLIANCE"], try(var.object_lock.mode, ""))
    error_message = "object_lock.mode must be GOVERNANCE or COMPLIANCE."
  }

  validation {
    condition     = var.object_lock == null || var.versioning_enabled
    error_message = "Object Lock requires versioning_enabled = true."
  }
}

variable "extra_policy_documents" {
  description = <<-EOT
    Policy JSON documents merged into the bucket policy alongside the TLS-only statement.
    Statement IDs must be unique. Intended for bucket-wide denies (write-once, restricted
    deletes); grant access with IAM policies on the caller's roles instead.
  EOT
  type        = list(string)
  default     = []
}

variable "tags" {
  description = "Extra tags for the bucket (merged with provider default_tags)."
  type        = map(string)
  default     = {}
}
