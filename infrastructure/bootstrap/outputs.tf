output "state_bucket" {
  description = "Bucket name to put in backends/*.s3.tfbackend."
  value       = module.tfstate.id
}

output "state_bucket_arn" {
  description = "State bucket ARN (for CI role policies later)."
  value       = module.tfstate.arn
}
