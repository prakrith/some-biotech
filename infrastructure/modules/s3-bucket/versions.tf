terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source = "hashicorp/aws"
      # 6.22 added blocked_encryption_types; 6.40 fixed spurious diffs on it.
      version = ">= 6.40"
    }
  }
}
