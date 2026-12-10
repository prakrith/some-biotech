# BaseSpace → ngs-raw transfer: one AWS Batch (Fargate) job per BaseSpace project.
# Layout, rules and IAM pattern: notes/ngs-raw-layout.md. App: services/ngs-transfer-basespace.
#
# Shared resources are looked up by name/tag, never via terraform_remote_state:
#   ngs-raw bucket, ngs-transfers table  ← live/<env>/ngs-data
#   VPC + subnets   ← live/<env>/network

locals {
  name = "ngs-transfer-basespace"

  # Keys this transfer may write: <NGSR id>/bs-project-<id>/...
  # (`*` in S3 ARNs also matches `/`; the app validates IDs before writing.)
  writable_objects_arn = "${data.aws_s3_bucket.ngs_raw.arn}/NGSR*/bs-*"
}

data "aws_partition" "current" {}
data "aws_caller_identity" "current" {}

data "aws_s3_bucket" "ngs_raw" {
  bucket = "${var.name_prefix}-${var.env}-ngs-raw"
}

data "aws_dynamodb_table" "transfers" {
  name = var.transfers_table
}

data "aws_vpc" "main" {
  tags = { Name = "${var.env}-main" }
}

data "aws_subnets" "public" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.main.id]
  }

  tags = { tier = "public" }
}

resource "aws_ecr_repository" "transfer" {
  #checkov:skip=CKV_AWS_136:Image holds no secrets or data; AES256 at rest is sufficient.
  name                 = local.name
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }
}

resource "aws_ecr_lifecycle_policy" "transfer" {
  repository = aws_ecr_repository.transfer.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the 30 most recent images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 30
      }
      action = { type = "expire" }
    }]
  })
}

# Holds a dedicated, read-only BaseSpace access token (scopes READ GLOBAL, BROWSE GLOBAL)
# as a plain string. Terraform creates the secret but never its value, so the token is
# not in state; load it out of band (services/ngs-transfer-basespace/README.md).
resource "aws_secretsmanager_secret" "basespace" {
  #checkov:skip=CKV_AWS_149:Default aws/secretsmanager key is sufficient for one token; revisit with a shared CMK.
  #checkov:skip=CKV2_AWS_57:BaseSpace access tokens can't be rotated through an API; rotate manually (bs auth) and put a new version.
  name        = "ngs-transfer/basespace"
  description = "BaseSpace API access token (read-only) for the ngs-transfer-basespace job and poller."
}

resource "aws_cloudwatch_log_group" "transfer" {
  #checkov:skip=CKV_AWS_158:Job logs hold no sequence data or secrets; default encryption is sufficient.
  name              = "/aws/batch/${local.name}"
  retention_in_days = 365
}
