# Infrastructure

Terraform for AWS resources. Developed against [LocalStack](https://localstack.cloud);
structured so it could be applied to a real AWS account without restructuring.

## Layout

```
infrastructure/
├── modules/s3-bucket/     # org-standard bucket (private, encrypted, TLS-only, versioned, lifecycle)
├── bootstrap/             # Terraform state bucket; applied once per account, local state
├── backends/              # shared S3 backend settings: localstack / aws
└── live/
    └── prod/
        └── ngs-data/      # long-lived NGS buckets (ngs-raw)
```

- **Stacks** (`bootstrap/`, `live/<env>/<stack>/`) each have their own state. Group resources
  that change together; keep shared data separate from project-specific IAM/compute.
- **Modules** hold reusable building blocks and are only applied through stacks.
- Each stack sets its own state `key` in `backend "s3" {}`. Bucket, region and endpoints
  come from a file in `backends/` at `init` time.

## Running against LocalStack

```sh
localstack start -d

# 1. State bucket (local state)
cd infrastructure/bootstrap
terraform init
terraform apply

# 2. Any stack (remote state in the LocalStack bucket)
cd ../live/prod/ngs-data
terraform init -backend-config=../../../backends/localstack.s3.tfbackend
terraform plan
```

LocalStack runs without persistence, so a restart wipes everything, including the state
bucket. Repeat from step 1, and delete `bootstrap/terraform.tfstate` first.

## Moving to real AWS

1. Set `name_prefix` (and the bucket name in `backends/*.s3.tfbackend`) to a final, globally
   unique value. Bucket names can't be changed later.
2. Delete every `localstack_override.tf`.
3. Authenticate (`aws sso login` / `AWS_PROFILE`).
4. Apply `bootstrap/`. Optionally migrate its state into the bucket (see `bootstrap/versions.tf`).
5. For each stack: `terraform init -reconfigure -backend-config=../../../backends/aws.s3.tfbackend`, then plan/apply.

## Checks

CI (`.github/workflows/terraform-checks.yml`) runs on PRs touching `infrastructure/`:
`terraform fmt`, `terraform validate` (no backend or credentials), and Checkov. To run locally:

```sh
terraform fmt -check -recursive infrastructure
uvx checkov -d infrastructure --framework terraform --compact --quiet
```

Install Checkov from PyPI (`uvx`/`pipx`). The Homebrew build ships without the Terraform
graph checks and passes things it shouldn't.

Accepted Checkov findings are skipped inline with a reason (`#checkov:skip=ID:reason`).
