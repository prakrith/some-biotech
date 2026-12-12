# ADR-0001: Use Terraform for infrastructure as code

- **Status:** Accepted
- **Date:** 2026-12-12

## Context

This repo is a reference implementation of a small biotech's research data platform. It needs one
infrastructure-as-code (IaC) tool before any infrastructure is written.

- **The only deployment target is LocalStack on the free Hobby plan.** On Hobby:
  - Athena, Glue and ECR are unavailable.
  - IAM policies are not enforced.
  - Nothing persists across restarts.
- **There is one maintainer, the author, who works mostly in Python.**
- The author knows CloudFormation and CDK, and has limited Terraform experience.

**In scope:** the IaC tool for AWS, and the baseline for state handling.

**Out of scope:** SaaS configuration (Seqera, GitHub), repo layout, CI/CD and Lambda builds.

## Decision drivers

1. Works on LocalStack Hobby, including deploying and updating Lambda code.
2. Maintainable by one Python-first engineer.
3. The author wants this repo to teach Terraform.

## Considered options

### AWS CDK (Python)

- Pros:
  - It is familiar, and it is Python.
  - It needs less code: 16 non-blank lines vs. Terraform's 45 for the same Lambda in our test.
  - It is Apache-2.0.
- Cons:
  - Every local deploy goes through LocalStack's emulated CloudFormation, which LocalStack
    documents as having limited update support.
  - It teaches nothing new.

### Terraform (HCL)

- Pros:
  - It calls service APIs directly, and it is LocalStack's main IaC path.
  - It teaches Terraform: managing state yourself (CloudFormation does this for you), working with
    AWS at the API level, and providers beyond AWS.
- Cons:
  - There is a learning curve, with no reviewer.
  - It needs more code, and IAM policies are written by hand.
  - There is no automatic rollback.
  - State has to be protected.
  - It is licensed under the BSL.

### Also considered

- **OpenTofu** is the open-source fork of Terraform and uses essentially the same code. Terraform
  has the larger user base. Staying compatible keeps OpenTofu available as a fallback.
- **Pulumi** lets you write Terraform-style IaC in Python. It has a smaller user base and less
  LocalStack integration.
- **CDK for Terraform** was deprecated and archived in December 2025.

**Local test (2026-12-12):** Terraform and CDK each deployed, updated and destroyed a Python Lambda
on LocalStack 2026.11.3 (Hobby). Both worked.

## Decision

We will use **Terraform (HCL)** as the only IaC tool in this repo.

- Pin Terraform ≥ 1.10, and commit `.terraform.lock.hcl`.
- Run locally with `lstk terraform`. `lstk` is LocalStack's CLI and adds the LocalStack endpoints
  at run time, so committed code contains nothing LocalStack-specific.
- Keep state in an S3 backend with `use_lockfile = true`, with no DynamoDB table.
- Stay OpenTofu-compatible: no HCP Terraform-only features.

## Rationale

Both tools work on LocalStack Hobby, so this is not a technical decision. Terraform was chosen
because the author wants to learn it, and choosing it costs nothing on LocalStack. It also avoids
depending on LocalStack's emulated CloudFormation. CDK would be the better pick if moving fast with
familiar tools mattered more.

## Consequences

### Positive

- The author learns Terraform.
- Local deploys don't depend on emulated CloudFormation.

### Negative

- Learning time comes first.
- There is more code than CDK would need.
- Lambda code needs its own build step.
- No automatic rollback.
- On Hobby, state is short-lived, so there's no long-lived state experience.

### Risks and mitigations

- **Losing track of the code again.** Build up gradually:
  - Start with one root module.
  - Read every plan.
  - The author writes, or reviews, every change.
- **Secrets in state.** Use an encrypted bucket, and pass secrets by reference (Secrets
  Manager/SSM).
- **LocalStack differs from AWS.** Apply to a real account before calling anything
  production-ready.

## Revisit when

- Before the first real AWS deployment that holds data. After that, switching tools means
  migrating live resources.
- Terraform's licensing changes in a way that affects this project. In that case, move to OpenTofu.
- SaaS configuration comes into scope.

## Related

- LocalStack: [Terraform](https://docs.localstack.cloud/aws/connecting/infrastructure-as-code/terraform/) ·
  [AWS CDK](https://docs.localstack.cloud/aws/connecting/infrastructure-as-code/aws-cdk/) ·
  [CloudFormation](https://docs.localstack.cloud/aws/services/cloudformation/) ·
  [Pricing](https://www.localstack.cloud/pricing)
- [CDKTF repository (archived)](https://github.com/hashicorp/terraform-cdk)
- [Terraform S3 backend (`use_lockfile`)](https://developer.hashicorp.com/terraform/language/backend/s3)
- [Firefly: State of IaC 2025](https://www.firefly.ai/state-of-iac-2025)
