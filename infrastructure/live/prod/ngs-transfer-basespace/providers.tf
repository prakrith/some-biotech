provider "aws" {
  region = var.region

  default_tags {
    tags = {
      env        = var.env
      domain     = "ngs"
      stack      = "ngs-transfer-basespace"
      managed_by = "terraform"
      repo       = "some-biotech"
    }
  }
}
