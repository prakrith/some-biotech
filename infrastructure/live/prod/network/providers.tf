provider "aws" {
  region = var.region

  default_tags {
    tags = {
      env        = var.env
      domain     = "shared"
      stack      = "network"
      managed_by = "terraform"
      repo       = "some-biotech"
    }
  }
}
