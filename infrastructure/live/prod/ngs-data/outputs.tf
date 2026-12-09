output "ngs_raw_bucket" {
  description = "Name of the raw NGS data bucket."
  value       = module.ngs_raw.id
}

output "ngs_raw_bucket_arn" {
  description = "ARN of the raw NGS data bucket."
  value       = module.ngs_raw.arn
}

output "ngs_transfers_table" {
  description = "Name of the transfer status table."
  value       = aws_dynamodb_table.ngs_transfers.name
}

output "ngs_transfers_table_arn" {
  description = "ARN of the transfer status table."
  value       = aws_dynamodb_table.ngs_transfers.arn
}
