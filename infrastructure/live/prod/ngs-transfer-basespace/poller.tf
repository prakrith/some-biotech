# Phase-2 trigger: EventBridge Scheduler → poller Lambda → batch:SubmitJob.
# The poller finds BaseSpace runs/projects ready to copy (notes/ngs-raw-layout.md) and submits
# one job per source unit. It has no write access to ngs-raw.
#
# Batch resources are referenced by constructed name/ARN rather than resource attributes, so
# this file doesn't depend on Batch (unavailable in the LocalStack license used for testing).

locals {
  poller_name   = "${local.name}-poller"
  job_queue_arn = "arn:${data.aws_partition.current.partition}:batch:${var.region}:${data.aws_caller_identity.current.account_id}:job-queue/${local.name}"
  job_def_arn   = "arn:${data.aws_partition.current.partition}:batch:${var.region}:${data.aws_caller_identity.current.account_id}:job-definition/${local.name}"
  manifest_glob = "${data.aws_s3_bucket.ngs_raw.arn}/NGSR*/bs-*/_transfer/manifest.json"
}

resource "aws_cloudwatch_log_group" "poller" {
  #checkov:skip=CKV_AWS_158:Poller logs hold run/project IDs only; default encryption is sufficient.
  name              = "/aws/lambda/${local.poller_name}"
  retention_in_days = 365
}

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_iam_role" "poller" {
  name               = local.poller_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "poller" {
  statement {
    sid       = "WriteLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.poller.arn}:*"]
  }

  statement {
    sid       = "ReadBaseSpaceToken"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.basespace.arn]
  }

  # HEAD on manifests only (HeadObject is authorized as s3:GetObject); ListBucket so a
  # missing manifest is a 404, not a 403.
  statement {
    sid       = "CheckManifests"
    actions   = ["s3:GetObject"]
    resources = [local.manifest_glob]
  }

  statement {
    sid       = "ListNgsRaw"
    actions   = ["s3:ListBucket"]
    resources = [data.aws_s3_bucket.ngs_raw.arn]
  }

  statement {
    sid       = "SubmitTransferJobs"
    actions   = ["batch:SubmitJob"]
    resources = [local.job_queue_arn, local.job_def_arn, "${local.job_def_arn}:*"]
  }

  # Active tracing (aws_lambda_function.poller) needs these; they don't support resource scoping.
  statement {
    sid       = "WriteTraces"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }

  statement {
    sid       = "ListTransferJobs"
    actions   = ["batch:ListJobs"]
    resources = ["*"] # ListJobs doesn't support resource-level permissions.
  }
}

resource "aws_iam_role_policy" "poller" {
  name   = "poll-and-submit"
  role   = aws_iam_role.poller.id
  policy = data.aws_iam_policy_document.poller.json
}

resource "aws_lambda_function" "poller" {
  #checkov:skip=CKV_AWS_116:Invoked by EventBridge Scheduler, whose retry policy applies; a missed poll is covered by the next one.
  #checkov:skip=CKV_AWS_117:Calls only the BaseSpace API and AWS APIs; no VPC resources to reach.
  #checkov:skip=CKV_AWS_173:Environment holds names and IDs only; the token is read from Secrets Manager at runtime.
  #checkov:skip=CKV_AWS_272:Code signing deferred until there's a CI build pipeline for the package.
  function_name    = local.poller_name
  description      = "Finds BaseSpace runs/projects ready to copy and submits ngs-transfer-basespace jobs."
  role             = aws_iam_role.poller.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "ngs_transfer_basespace.poller.handler"
  filename         = var.poller_package
  source_code_hash = filebase64sha256(var.poller_package)
  timeout          = 300
  memory_size      = 256

  # One poll at a time: overlapping polls could both submit the same job.
  reserved_concurrent_executions = 1

  tracing_config {
    mode = "Active"
  }

  environment {
    variables = {
      NGS_RAW_BUCKET       = data.aws_s3_bucket.ngs_raw.id
      BASESPACE_SECRET_ID  = aws_secretsmanager_secret.basespace.name
      BASESPACE_API_SERVER = var.basespace_api_server
      JOB_QUEUE            = local.name
      JOB_DEFINITION       = local.name # latest ACTIVE revision
      LOOKBACK_DAYS        = tostring(var.poller_lookback_days)
      DRY_RUN              = tostring(var.poller_dry_run)
      OVERRIDES            = var.poller_overrides
    }
  }

  depends_on = [aws_cloudwatch_log_group.poller, aws_iam_role_policy.poller]
}

# --- Schedule ------------------------------------------------------------------------------

# Own schedule group: the scheduler role's trust is scoped to a group (AWS: "Do not scope the
# aws:SourceArn statement to a specific schedule"), so no other schedule can use the role.
resource "aws_scheduler_schedule_group" "poller" {
  name = local.name
}

data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_scheduler_schedule_group.poller.arn]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${local.poller_name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
}

data "aws_iam_policy_document" "scheduler" {
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.poller.arn]
  }
}

resource "aws_iam_role_policy" "scheduler" {
  name   = "invoke-poller"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler.json
}

resource "aws_scheduler_schedule" "poller" {
  #checkov:skip=CKV_AWS_297:Schedule payload is empty (the poller takes no input); AWS-owned key is sufficient.
  name                = local.poller_name
  group_name          = aws_scheduler_schedule_group.poller.name
  description         = "Poll BaseSpace for runs/projects ready to transfer."
  schedule_expression = var.poller_schedule

  # Off until the poller is reworked for the status table: this poller submits jobs with the
  # old inputs (unit, source_id, run_id), which the reworked transfer job doesn't take.
  state = "DISABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.poller.arn
    role_arn = aws_iam_role.scheduler.arn

    # The next scheduled poll is the retry.
    retry_policy {
      maximum_retry_attempts = 0
    }
  }
}
