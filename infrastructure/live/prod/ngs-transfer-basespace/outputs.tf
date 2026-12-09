output "ecr_repository_url" {
  description = "Push the transfer image here."
  value       = aws_ecr_repository.transfer.repository_url
}

output "job_queue" {
  description = "Batch job queue for submit-job."
  value       = aws_batch_job_queue.transfer.name
}

output "job_definition" {
  description = "Batch job definition (name:revision) for submit-job."
  value       = "${aws_batch_job_definition.transfer.name}:${aws_batch_job_definition.transfer.revision}"
}

output "basespace_secret_id" {
  description = "Secrets Manager secret to load the BaseSpace access token into (out of band)."
  value       = aws_secretsmanager_secret.basespace.name
}

output "job_role_arn" {
  description = "IAM role the transfer runs as."
  value       = aws_iam_role.job.arn
}

output "poller_function" {
  description = "Poller Lambda (invoke manually with aws lambda invoke)."
  value       = aws_lambda_function.poller.function_name
}
