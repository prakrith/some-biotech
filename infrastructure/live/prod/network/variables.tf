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

variable "vpc_cidr" {
  description = "CIDR block for the shared VPC."
  type        = string
  default     = "10.20.0.0/16"
}

# Pinned rather than looked up, so subnets never move when AWS adds or reorders zones.
variable "availability_zones" {
  description = "Availability zones for public subnets (one subnet each)."
  type        = list(string)
  default     = ["us-east-1a", "us-east-1b"]
}
