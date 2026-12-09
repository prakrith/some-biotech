# Long-lived NGS data shared across projects (BaseSpace transfer, amplicon annotation, ...):
# the ngs-raw bucket here, the transfer status table in transfers.tf. Project-specific
# IAM/compute lives in each project's own stack.

module "ngs_raw" {
  source = "../../../modules/s3-bucket"

  bucket_name = "${var.name_prefix}-${var.env}-ngs-raw"

  tags = {
    data_class = "raw-sequencing"
  }

  # Raw runs can't be regenerated. Protection is the standard raw-layer setup
  # (notes/ngs-raw-layout.md): versioning makes overwrites and deletes undoable, transfer
  # roles have no delete permissions, and replaced/deleted versions are kept for a year so a
  # mistake can be noticed and reverted. No Object Lock: in GOVERNANCE mode it adds little on
  # top of this, and COMPLIANCE mode would make mistakes undeletable.
  noncurrent_version_expiration_days = 365

  # Runs are read heavily for the first weeks (demux, analysis), then rarely. Glacier IR is
  # ~70% cheaper to store with millisecond reads; its 90-day minimum matches this timing.
  transitions = [{ days = 90, storage_class = "GLACIER_IR" }]
}
