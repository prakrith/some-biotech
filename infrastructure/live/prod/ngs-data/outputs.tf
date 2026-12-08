output "ngs_raw_bucket" {
  description = "Name of the raw NGS data bucket."
  value       = module.ngs_raw.id
}

output "ngs_raw_bucket_arn" {
  description = "ARN of the raw NGS data bucket."
  value       = module.ngs_raw.arn
}
