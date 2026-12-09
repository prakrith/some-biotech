terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.40"
    }
  }

  # Partial backend config: the state key is fixed here; bucket, region and endpoints
  # come from a shared file chosen at init time:
  #   terraform init -backend-config=../../../backends/localstack.s3.tfbackend
  #   terraform init -backend-config=../../../backends/aws.s3.tfbackend
  backend "s3" {
    key = "prod/ngs-transfer-basespace.tfstate"
  }
}
