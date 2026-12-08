terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.40"
    }
  }

  # Intentionally no backend: this stack creates the bucket every other stack stores its
  # state in, so it can't store its own state there before it exists. State stays local
  # (terraform.tfstate, gitignored). After the first apply against real AWS, wait ~15
  # minutes (AWS's guidance after first enabling versioning, before writing objects), then
  # move it into the bucket it created: add  backend "s3" { key = "bootstrap.tfstate" }  and run
  #   terraform init -migrate-state -backend-config=../backends/aws.s3.tfbackend
}
