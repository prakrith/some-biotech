output "vpc_id" {
  description = "Shared VPC ID. Other stacks look it up by tag Name."
  value       = aws_vpc.main.id
}

output "public_subnet_ids" {
  description = "Public subnet IDs (tag tier = public)."
  value       = aws_subnet.public[*].id
}
