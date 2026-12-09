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

variable "job_timeout_hours" {
  description = "Kill a job attempt after this many hours (multi-TB NovaSeq X runs take hours)."
  type        = number
  default     = 48
}
