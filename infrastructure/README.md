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
        ├── ngs-data/                 # long-lived NGS data: ngs-raw bucket, ngs-transfers status table
        ├── network/                  # shared VPC: public subnets, S3 gateway endpoint, no NAT
        └── ngs-transfer-basespace/   # BaseSpace → ngs-raw: Batch job, poller Lambda, IAM
```

Data layout and the transfer pattern: [notes/ngs-raw-layout.md](../notes/ngs-raw-layout.md).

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

`ngs-transfer-basespace` needs the poller package built first
(`services/ngs-transfer-basespace/scripts/build-poller.sh`) and an `image_tag`. Batch and ECR
aren't in the LocalStack license used here, so apply everything else with `-target`:

```sh
terraform apply -var image_tag=dev -var poller_dry_run=true \
  -target=aws_secretsmanager_secret.basespace -target=aws_iam_role_policy.job \
  -target=aws_iam_role.execution -target=aws_cloudwatch_log_group.transfer \
  -target=aws_security_group.transfer -target=aws_scheduler_schedule.poller \
  -target=aws_iam_role_policy.scheduler
```

## Switching targets (LocalStack ↔ AWS)

The provider target (`localstack_override.tf`) and the backend target (`init -backend-config`)
are chosen separately, and the backend choice is cached in `.terraform/`. If they disagree,
Terraform can create real AWS resources while recording them in LocalStack state, and lose
track of them on the next LocalStack restart. When switching, always:

```sh
rm -rf .terraform
terraform init -backend-config=../../../backends/<target>.s3.tfbackend
```

## Moving to real AWS

1. Set `name_prefix` (and the bucket name in `backends/*.s3.tfbackend`) to a final, globally
   unique value. Bucket names can't be changed later.
2. Delete every `localstack_override.tf`, and add `allowed_account_ids = ["<account id>"]` to
   each `providers.tf` so Terraform refuses to run against any other account.
3. Authenticate (`aws sso login` / `AWS_PROFILE`).
4. Apply `bootstrap/`. Wait ~15 minutes (AWS guidance after first enabling versioning)
   before migrating its state or running any stack against the new bucket.
5. For each stack: `rm -rf .terraform`, then
   `terraform init -backend-config=../../../backends/aws.s3.tfbackend`, then plan/apply.
6. Protect the state bucket on the AWS side (SCP or bucket policy denying `s3:DeleteBucket`,
   `s3:PutBucketVersioning`, `s3:DeleteBucketPolicy` except for a break-glass role).
   `prevent_destroy` only guards resources still in the code: deleting the module block from
   `bootstrap/` would let Terraform remove the bucket policy and suspend versioning before
   the (non-empty) bucket deletion fails.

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
