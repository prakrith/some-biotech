variable "region" {
  description = "AWS region for this stack."
  type        = string
  default     = "us-east-1"
}

variable "env" {
  description = "Environment name, used in resource names and tags."
  type        = string
  default     = "prod"
}

variable "name_prefix" {
  description = "Org prefix used in bucket names (must match live/<env>/ngs-data)."
  type        = string
  default     = "somebiotech"
}

variable "image_tag" {
  description = "Tag of the transfer image in this stack's ECR repository (tags are immutable; use the git SHA)."
  type        = string
}

variable "basespace_api_server" {
  description = "BaseSpace API base URL."
  type        = string
  default     = "https://api.basespace.illumina.com"
}

variable "max_vcpus" {
  description = "Upper bound on vCPUs across all running transfer jobs (Fargate)."
  type        = number
  default     = 16
}

variable "job_vcpus" {
  description = "vCPUs per transfer job (Fargate sizes: 0.25-16)."
  type        = string
  default     = "2"
}

variable "job_memory_mib" {
  description = "Memory per transfer job in MiB (must be valid for job_vcpus on Fargate)."
  type        = number
  default     = 4096
}

variable "job_disk_gib" {
  description = "Disk per transfer job in GiB (Fargate ephemeral storage: 21-200). Each dataset is downloaded here before upload, so it must fit."
  type        = number
  default     = 200

  validation {
    condition     = var.job_disk_gib >= 21 && var.job_disk_gib <= 200
    error_message = "Fargate ephemeral storage is 21-200 GiB."
  }
}

variable "transfers_table" {
  description = "Name of the transfer status table (created in live/<env>/ngs-data)."
  type        = string
  default     = "ngs-transfers"
}

variable "job_timeout_hours" {
  description = "Kill a job attempt after this many hours (multi-TB NovaSeq X runs take hours)."
  type        = number
  default     = 48
}

variable "poller_package" {
  description = "Path to the poller Lambda zip, built by services/ngs-transfer-basespace/scripts/build-poller.sh."
  type        = string
  default     = "../../../../services/ngs-transfer-basespace/dist/poller.zip"
}

variable "poller_schedule" {
  description = "EventBridge Scheduler expression for the poller."
  type        = string
  default     = "rate(1 hour)"
}

variable "poller_lookback_days" {
  description = "Only runs created within this many days are considered."
  type        = number
  default     = 14
}

variable "poller_dry_run" {
  description = "Log the jobs the poller would submit instead of submitting them."
  type        = bool
  default     = false
}

variable "poller_overrides" {
  description = "ID override file inside the poller package (and under /app in the image), e.g. fixtures/basespace-trial.yaml. Trial data only."
  type        = string
  default     = ""
}
