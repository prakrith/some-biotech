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

# One job per BaseSpace project. The project's row in ngs-transfers must be SUBMITTED, with its
# ngsr_id (the poller does this; by hand, see the service README). Submit with:
#   aws batch submit-job --job-queue ngs-transfer-basespace --job-definition ngs-transfer-basespace \
#     --job-name basespace-401234567 --parameters project_id=401234567
resource "aws_batch_job_definition" "transfer" {
  name                  = local.name
  type                  = "container"
  platform_capabilities = ["FARGATE"]
  propagate_tags        = true

  # Defaults for Ref::<name> in the command; overridden per job by --parameters.
  parameters = {
    system     = "basespace"
    project_id = "" # BaseSpace project ID
  }

  # Batch retries only when the container never ran properly (image pull, task start). Once
  # the job runs, it records its own outcome in the status table (COMPLETE / UNMATCHED /
  # FAILED); anything that kills it mid-way leaves the row RUNNING for the poller's stuck-row
  # cleanup. The reason strings are AWS's documented examples; confirm on real AWS.
  retry_strategy {
    attempts = 2

    evaluate_on_exit {
      on_reason = "CannotPullContainerError*"
      action    = "RETRY"
    }

    evaluate_on_exit {
      on_reason = "ResourceInitializationError*"
      action    = "RETRY"
    }

    evaluate_on_exit {
      on_status_reason = "Task failed to start*"
      action           = "RETRY"
    }

    evaluate_on_exit {
      on_exit_code = "*"
      action       = "EXIT"
    }
  }

  timeout {
    attempt_duration_seconds = var.job_timeout_hours * 3600
  }

  container_properties = jsonencode({
    image   = "${aws_ecr_repository.transfer.repository_url}:${var.image_tag}"
    command = ["--system", "Ref::system", "--project-id", "Ref::project_id"]

    jobRoleArn       = aws_iam_role.job.arn
    executionRoleArn = aws_iam_role.execution.arn

    resourceRequirements = [
      { type = "VCPU", value = var.job_vcpus },
      { type = "MEMORY", value = tostring(var.job_memory_mib) },
    ]

    # Each dataset is downloaded to /scratch before upload (one at a time).
    ephemeralStorage = { sizeInGiB = var.job_disk_gib }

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
      { name = "TRANSFERS_TABLE", value = data.aws_dynamodb_table.transfers.name },
      { name = "BASESPACE_API_SERVER", value = var.basespace_api_server },
      # Largest dataset the job accepts: the disk minus room for the image and OS.
      { name = "MAX_DATASET_GIB", value = tostring(var.job_disk_gib - 10) },
      { name = "AWS_REGION", value = var.region },
      { name = "AWS_DEFAULT_REGION", value = var.region },
    ]

    # The token reaches the container as the variable bs reads (fetched by the execution role).
    secrets = [
      { name = "BASESPACE_ACCESS_TOKEN", valueFrom = aws_secretsmanager_secret.basespace.arn },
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
