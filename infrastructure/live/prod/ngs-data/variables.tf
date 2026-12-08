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
  description = "Org prefix that keeps bucket names globally unique."
  type        = string
  default     = "somebiotech"
}
