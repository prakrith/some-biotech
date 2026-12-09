# Long-lived NGS data buckets shared across projects (BaseSpace transfer, amplicon
# annotation, ...). Project-specific IAM/compute lives in each project's own stack.

locals {
  ngs_raw_name = "${var.name_prefix}-${var.env}-ngs-raw"
  # Built from the name rather than module.ngs_raw.arn, since this feeds the module's own policy.
  ngs_raw_arn = "arn:${data.aws_partition.current.partition}:s3:::${local.ngs_raw_name}"
}

data "aws_partition" "current" {}
data "aws_caller_identity" "current" {}

module "ngs_raw" {
  source = "../../../modules/s3-bucket"

  bucket_name = local.ngs_raw_name

  extra_policy_documents = [data.aws_iam_policy_document.ngs_raw_write_once.json]

  tags = {
    data_class = "raw-sequencing"
  }

  # Raw runs can't be regenerated: lock each object *version* for 30 days.
  # Object Lock protects versions, not keys. A new PUT to the same key still becomes the
  # current version, and a plain DELETE adds a delete marker that hides the object. The
  # locked original survives as a noncurrent version (expired 90 days after it stops
  # being current). Write-once *keys* are enforced by the bucket policy below.
  # GOVERNANCE: admins with s3:BypassGovernanceRetention can still delete locked versions
  # by explicitly passing the bypass flag (accepted).
  object_lock = {
    mode = "GOVERNANCE"
    days = 30
  }

  # Runs are read heavily for the first weeks (demux, analysis), then rarely. Glacier IR is
  # ~70% cheaper to store with millisecond reads; its 90-day minimum matches this timing.
  transitions = [{ days = 90, storage_class = "GLACIER_IR" }]
}

# Write-once keys (notes/ngs-raw-layout.md). Denies apply to every principal, including
# admins; grants stay on each transfer stack's role.
data "aws_iam_policy_document" "ngs_raw_write_once" {
  # Object creation (PutObject, CompleteMultipartUpload, CopyObject) must send
  # If-None-Match: *, so an existing key is never replaced (S3 returns 412).
  # s3:ObjectCreationOperation exempts CreateMultipartUpload/UploadPart/UploadPartCopy,
  # which can't carry the header. Side effect: CopyObject into the bucket is rejected,
  # and boto3 managed transfers / `aws s3 cp` can't write here.
  statement {
    sid       = "DenyObjectCreationWithoutIfNoneMatch"
    effect    = "Deny"
    actions   = ["s3:PutObject"]
    resources = ["${local.ngs_raw_arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Null"
      variable = "s3:if-none-match"
      values   = ["true"]
    }

    condition {
      test     = "Bool"
      variable = "s3:ObjectCreationOperation"
      values   = ["true"]
    }
  }

  # Deleting (delete markers or specific versions) and bypassing Object Lock governance
  # are reserved for a break-glass role. Lifecycle expiration isn't affected.
  statement {
    sid    = "DenyDeletesExceptBreakGlass"
    effect = "Deny"
    actions = [
      "s3:DeleteObject",
      "s3:DeleteObjectVersion",
      "s3:BypassGovernanceRetention",
    ]
    resources = ["${local.ngs_raw_arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "ArnNotEquals"
      variable = "aws:PrincipalArn"
      values   = ["arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:role/${var.break_glass_role_name}"]
    }
  }
}
