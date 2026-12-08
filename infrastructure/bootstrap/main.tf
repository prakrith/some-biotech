# Terraform state bucket, applied once per AWS account before any stack under live/.
# One bucket holds every stack's state, separated by key (e.g. prod/ngs-data.tfstate).
#
# Reuses the org-standard bucket module: private, encrypted, TLS-only, versioned (so a
# corrupted or bad state file can be rolled back), and protected by prevent_destroy.
# No Object Lock: Terraform overwrites state files constantly, and old versions are
# already kept by versioning.

module "tfstate" {
  source = "../modules/s3-bucket"

  bucket_name = "${var.name_prefix}-tfstate"

  tags = {
    data_class = "terraform-state"
  }

  # Keep prior state versions longer than the module default, for recovery and auditing.
  noncurrent_version_expiration_days = 365
}
