variable "region" {
  description = "AWS region for the state bucket. Stacks' backend configs must use the same region."
  type        = string
  default     = "us-east-1"
}

variable "name_prefix" {
  description = "Org prefix that keeps bucket names globally unique."
  type        = string
  default     = "somebiotech"
}
