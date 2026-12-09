# Two roles, both owned by this stack. Grants live here, not in ngs-raw's bucket policy
# (which only holds denies: TLS, write-once, deletes).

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
  # Write new objects under NGSR*/bs-* only, and read them back to verify/resume.
  # No delete, retention, legal-hold or governance-bypass permissions.
  statement {
    sid = "WriteOwnSourceUnits"
    actions = [
      "s3:PutObject",
      "s3:GetObject",
      "s3:AbortMultipartUpload",
      "s3:ListMultipartUploadParts",
    ]
    resources = [local.writable_objects_arn]
  }

  # Lets HEAD on a missing key return 404 instead of 403 (how the job tells "not yet
  # transferred" from "forbidden"). Exposes key names only, within our own bucket.
  statement {
    sid       = "ListNgsRaw"
    actions   = ["s3:ListBucket"]
    resources = [data.aws_s3_bucket.ngs_raw.arn]
  }

  statement {
    sid       = "ReadBaseSpaceToken"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.basespace.arn]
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
}

resource "aws_iam_role_policy" "execution" {
  name   = "start-task"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution.json
}
