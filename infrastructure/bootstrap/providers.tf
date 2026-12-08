provider "aws" {
  region = var.region

  default_tags {
    tags = {
      stack      = "bootstrap"
      managed_by = "terraform"
      repo       = "some-biotech"
    }
  }
}
