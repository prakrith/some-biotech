terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.40"
    }
  }

  # No backend block yet: state is local (terraform.tfstate, gitignored).
  # Once bootstrap/ exists, switch to:
  #
  # backend "s3" {
  #   bucket       = "somebiotech-tfstate"
  #   key          = "prod/ngs-data.tfstate"
  #   region       = "us-east-1"
  #   use_lockfile = true
  # }
}
