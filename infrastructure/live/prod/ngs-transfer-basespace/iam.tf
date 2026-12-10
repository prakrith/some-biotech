# Two roles, both owned by this stack. Grants live here, not in ngs-raw's bucket policy
# (which only denies non-TLS requests).

data "aws_iam_policy_document" "ecs_tasks_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }

    # Confused-deputy guard: only tasks in this account.
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

# --- Job role: what the transfer code can do --------------------------------------------

resource "aws_iam_role" "job" {
  name               = "${local.name}-job"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

data "aws_iam_policy_document" "job" {
  # Write objects under NGSR*/bs-* only (aws s3 sync, the _transfer/ files). No delete.
  statement {
    sid = "WriteOwnProjects"
    actions = [
      "s3:PutObject",
      "s3:GetObject",
      "s3:AbortMultipartUpload",
      "s3:ListMultipartUploadParts",
    ]
    resources = [local.writable_objects_arn]
  }

  # aws s3 sync lists the destination to skip files already there (--size-only).
  # Exposes key names only, within our own bucket.
  statement {
    sid       = "ListNgsRaw"
    actions   = ["s3:ListBucket"]
    resources = [data.aws_s3_bucket.ngs_raw.arn]
  }

  # Claim and finish its project's row (conditional updates). BaseSpace rows only.
  statement {
    sid       = "UpdateOwnRows"
    actions   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
    resources = [data.aws_dynamodb_table.transfers.arn]

    condition {
      test     = "ForAllValues:StringEquals"
      variable = "dynamodb:LeadingKeys"
      values   = ["basespace"]
    }
  }
}

resource "aws_iam_role_policy" "job" {
  name   = "transfer"
  role   = aws_iam_role.job.id
  policy = data.aws_iam_policy_document.job.json
}

# --- Execution role: what ECS needs to start the container -------------------------------

resource "aws_iam_role" "execution" {
  name               = "${local.name}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

data "aws_iam_policy_document" "execution" {
  statement {
    sid       = "EcrAuth"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # Account-level API; can't be scoped to a repository.
  }

  statement {
    sid = "PullImage"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:GetDownloadUrlForLayer",
    ]
    resources = [aws_ecr_repository.transfer.arn]
  }

  statement {
    sid       = "WriteLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.transfer.arn}:*"]
  }

  # Hands the BaseSpace token to the container as BASESPACE_ACCESS_TOKEN (batch.tf secrets).
  statement {
    sid       = "ReadBaseSpaceToken"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.basespace.arn]
  }
}

resource "aws_iam_role_policy" "execution" {
  name   = "start-task"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution.json
}
