# Long-lived NGS data buckets shared across projects (BaseSpace transfer, amplicon
# annotation, ...). Project-specific IAM/compute lives in each project's own stack.

module "ngs_raw" {
  source = "../../../modules/s3-bucket"

  bucket_name = "${var.name_prefix}-${var.env}-ngs-raw"

  tags = {
    data_class = "raw-sequencing"
  }

  # Raw runs are write-once and can't be regenerated: lock each version for 30 days.
  # GOVERNANCE leaves an escape hatch for principals with s3:BypassGovernanceRetention.
  object_lock = {
    mode = "GOVERNANCE"
    days = 30
  }

  # TODO: decide on archival. Example: move run data to Glacier Instant Retrieval after 90 days.
  # transitions = [{ days = 90, storage_class = "GLACIER_IR" }]
}
