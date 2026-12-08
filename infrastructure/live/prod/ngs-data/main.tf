# Long-lived NGS data buckets shared across projects (BaseSpace transfer, amplicon
# annotation, ...). Project-specific IAM/compute lives in each project's own stack.

module "ngs_raw" {
  source = "../../../modules/s3-bucket"

  bucket_name = "${var.name_prefix}-${var.env}-ngs-raw"

  tags = {
    data_class = "raw-sequencing"
  }

  # Raw runs can't be regenerated: lock each object *version* for 30 days.
  # Object Lock protects versions, not keys. A new PUT to the same key still becomes the
  # current version, and a plain DELETE adds a delete marker that hides the object. The
  # locked original survives as a noncurrent version (expired 90 days after it stops
  # being current). Enforcing true write-once keys (conditional-write bucket policy,
  # deletes limited to a recovery role) is deferred to the transfer stack, once the
  # upload tool is known.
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
