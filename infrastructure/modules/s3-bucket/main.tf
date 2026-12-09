# Org-standard S3 bucket: private, encrypted, TLS-only, versioned, with lifecycle hygiene.

resource "aws_s3_bucket" "this" {
  #checkov:skip=CKV_AWS_144:Single-region by design; replication doubles storage cost for TB-scale data. Deletion risk is covered by versioning (and Object Lock if adopted).
  #checkov:skip=CKV_AWS_18:TODO - add live/prod/logging stack (central access-log bucket, SSE-S3, bucket-policy grant) and an access_log_bucket module input.
  #checkov:skip=CKV2_AWS_62:No consumers yet. When needed, enable EventBridge on the bucket and let each project stack own its rules (S3 allows only one notification config per bucket).
  bucket = var.bucket_name
  tags   = var.tags

  # Must be true for an Object Lock configuration to be attached. Enabling it on an
  # existing bucket is an in-place update but irreversible in AWS; switching it back to
  # false forces Terraform to replace the bucket (blocked by prevent_destroy below).
  object_lock_enabled = var.object_lock != null

  # Every bucket created through this module is protected from `terraform destroy`.
  # lifecycle meta-arguments can't be driven by variables, so this applies to all callers.
  lifecycle {
    prevent_destroy = true
  }
}

# Disable ACLs entirely; access is controlled only by IAM and bucket policies.
resource "aws_s3_bucket_ownership_controls" "this" {
  bucket = aws_s3_bucket.this.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "this" {
  bucket = aws_s3_bucket.this.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "this" {
  bucket = aws_s3_bucket.this.id

  versioning_configuration {
    status = var.versioning_enabled ? "Enabled" : "Suspended"
  }
}

# Default retention applied to every new object version written to the bucket.
resource "aws_s3_bucket_object_lock_configuration" "this" {
  count = var.object_lock == null ? 0 : 1

  bucket = aws_s3_bucket.this.id

  rule {
    default_retention {
      mode = var.object_lock.mode
      days = var.object_lock.days
    }
  }

  depends_on = [aws_s3_bucket_versioning.this]
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  bucket = aws_s3_bucket.this.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = var.kms_key_arn == null ? "AES256" : "aws:kms"
      kms_master_key_id = var.kms_key_arn
    }
    bucket_key_enabled = var.kms_key_arn != null

    # Reject uploads encrypted with customer-provided keys (SSE-C). Attackers with stolen
    # credentials have used SSE-C to re-encrypt victims' objects with a key only they hold.
    # AWS blocks it on new buckets by default since March 2026; set explicitly so it's
    # visible and drift is caught.
    blocked_encryption_types = ["SSE-C"]
  }
}

# Bucket policy: deny any request that isn't over TLS, plus caller-supplied statements
# (e.g. write-once rules). Grants belong on IAM roles, not here.
data "aws_iam_policy_document" "this" {
  source_policy_documents = var.extra_policy_documents

  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.this.arn,
      "${aws_s3_bucket.this.arn}/*",
    ]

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

resource "aws_s3_bucket_policy" "this" {
  bucket = aws_s3_bucket.this.id
  policy = data.aws_iam_policy_document.this.json

  depends_on = [aws_s3_bucket_public_access_block.this]
}

resource "aws_s3_bucket_lifecycle_configuration" "this" {
  bucket = aws_s3_bucket.this.id

  # Don't transition objects under 128 KB (run folders hold many small files, where
  # per-object transition fees and minimum billable sizes outweigh savings). This is the
  # AWS default; set explicitly so it's visible.
  transition_default_minimum_object_size = "all_storage_classes_128K"

  rule {
    id     = "default"
    status = "Enabled"

    filter {}

    abort_incomplete_multipart_upload {
      days_after_initiation = var.abort_incomplete_multipart_upload_days
    }

    noncurrent_version_expiration {
      noncurrent_days = var.noncurrent_version_expiration_days
    }

    dynamic "transition" {
      for_each = var.transitions
      content {
        days          = transition.value.days
        storage_class = transition.value.storage_class
      }
    }
  }

  # Lifecycle rules referencing noncurrent versions need versioning configured first.
  depends_on = [aws_s3_bucket_versioning.this]
}
