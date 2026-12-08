output "id" {
  description = "Bucket name."
  value       = aws_s3_bucket.this.id
}

output "arn" {
  description = "Bucket ARN."
  value       = aws_s3_bucket.this.arn
}

output "object_lock_enabled" {
  description = "Whether Object Lock is enabled on the bucket."
  value       = aws_s3_bucket.this.object_lock_enabled
}

output "regional_domain_name" {
  description = "Region-specific bucket domain name."
  value       = aws_s3_bucket.this.bucket_regional_domain_name
}
