# Fargate compute: no instances to manage, nothing running (or billed) between jobs.

resource "aws_security_group" "transfer" {
  name        = local.name
  description = "Transfer jobs: no inbound; HTTPS out to BaseSpace and S3"
  vpc_id      = data.aws_vpc.main.id

  egress {
    description = "HTTPS to BaseSpace API, Illumina S3 (presigned URLs), AWS APIs"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# No service_role: Batch uses its service-linked role (AWSServiceRoleForBatch).
resource "aws_batch_compute_environment" "transfer" {
  name = local.name
  type = "MANAGED"

  compute_resources {
    type               = "FARGATE"
    max_vcpus          = var.max_vcpus
    subnets            = data.aws_subnets.public.ids
    security_group_ids = [aws_security_group.transfer.id]
  }
}

resource "aws_batch_job_queue" "transfer" {
  name     = local.name
  state    = "ENABLED"
  priority = 1

  compute_environment_order {
    order               = 1
    compute_environment = aws_batch_compute_environment.transfer.arn
  }
}

# Submit with:
#   aws batch submit-job --job-queue ngs-transfer-basespace --job-definition ngs-transfer-basespace \
#     --job-name NGSR001-bs-run-250990772 \
#     --parameters unit=run,source_id=250990772,run_id=NGSR001
resource "aws_batch_job_definition" "transfer" {
  name                  = local.name
  type                  = "container"
  platform_capabilities = ["FARGATE"]
  propagate_tags        = true

  # Defaults for Ref::<name> in the command; overridden per job by --parameters.
  parameters = {
    unit        = ""      # run | project
    source_id   = ""      # BaseSpace run or project ID
    run_id      = ""      # LIMS Sequencing Run ID (NGSR###)
    include_bcl = "false" # run units only: also copy Data/ (BCL/CBCL)
    overrides   = ""      # path to an ID override file in the image (trial data only)
  }

  # The app exits 2 on permanent failures (bad IDs, checksum mismatch with an existing
  # object); retrying those can't help. Anything else (network, Fargate capacity) retries,
  # which is safe because uploads are write-once and verified on resume.
  retry_strategy {
    attempts = 3

    evaluate_on_exit {
      on_exit_code = "2"
      action       = "EXIT"
    }

    evaluate_on_exit {
      on_reason = "*"
      action    = "RETRY"
    }
  }

  timeout {
    attempt_duration_seconds = var.job_timeout_hours * 3600
  }

  container_properties = jsonencode({
    image = "${aws_ecr_repository.transfer.repository_url}:${var.image_tag}"
    command = [
      "--unit", "Ref::unit",
      "--source-id", "Ref::source_id",
      "--run-id", "Ref::run_id",
      "--include-bcl", "Ref::include_bcl",
      "--overrides", "Ref::overrides",
    ]

    jobRoleArn       = aws_iam_role.job.arn
    executionRoleArn = aws_iam_role.execution.arn

    resourceRequirements = [
      { type = "VCPU", value = var.job_vcpus },
      { type = "MEMORY", value = tostring(var.job_memory_mib) },
    ]

    # Graviton: cheaper per vCPU-hour; the image is built for arm64.
    runtimePlatform = {
      operatingSystemFamily = "LINUX"
      cpuArchitecture       = "ARM64"
    }

    fargatePlatformConfiguration = { platformVersion = "LATEST" }

    # Public IP for outbound calls (no NAT in the shared VPC); the security group allows no inbound.
    networkConfiguration = { assignPublicIp = "ENABLED" }

    environment = [
      { name = "NGS_RAW_BUCKET", value = data.aws_s3_bucket.ngs_raw.id },
      { name = "BASESPACE_SECRET_ID", value = aws_secretsmanager_secret.basespace.name },
      { name = "BASESPACE_API_SERVER", value = var.basespace_api_server },
      { name = "AWS_REGION", value = var.region },
      { name = "AWS_DEFAULT_REGION", value = var.region },
    ]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.transfer.name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = local.name
      }
    }
  })
}
