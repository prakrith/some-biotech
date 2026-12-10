# ngs-transfer-basespace

Copies one BaseSpace **project** into `ngs-raw` under its LIMS Sequencing Run ID, using
Illumina's `bs` CLI, `md5sum` and the AWS CLI. Design (rules, statuses, layout):
[notes/ngs-raw-layout.md](../../notes/ngs-raw-layout.md). Infrastructure:
[infrastructure/live/prod/ngs-transfer-basespace](../../infrastructure/live/prod/ngs-transfer-basespace).

```
NGSR001/bs-project-401234567/<dataset name>/...        each dataset as bs downloads it
NGSR001/bs-project-401234567/_transfer/md5sums.txt     every file's MD5 (md5sum -c format)
NGSR001/bs-project-401234567/_transfer/transfer.json   what was copied and skipped
```

## How the job works

`src/ngs_transfer_basespace/job.py`, one AWS Batch (Fargate) job per project. Its row in the
`ngs-transfers` table must be `SUBMITTED`, with an `ngsr_id`.

1. **Claim** the row: `SUBMITTED` → `RUNNING` (or continue its own `RUNNING` row on a Batch
   retry). Any other state: the job exits without touching the row.
2. **Choose** what to copy (`bs list datasets`): skip datasets from older BCL Convert analyses
   (a requeue) and datasets marked QC Failed. Then, before downloading anything, stop if:
   - a FASTQ's sample name isn't a BSMP ID or `Undetermined` → row `UNMATCHED`;
   - two datasets share a name, a dataset isn't finished in BaseSpace, or one is larger than
     the disk allows (`MAX_DATASET_GIB`) → row `FAILED`.
3. **Copy** one dataset at a time into `/scratch`: `bs download dataset`, check every file
   against the size BaseSpace lists, `md5sum`, `aws s3 sync --size-only`, delete.
4. **Record** `_transfer/md5sums.txt` and `_transfer/transfer.json`.
5. Row → `COMPLETE` with `files`, `bytes` (BaseSpace's files) and `skipped`, or `FAILED`
   with the error.

Exit code 0 means `COMPLETE`; anything else, the row says why (or, if the job couldn't update
it, the poller's stuck-row cleanup marks it `FAILED`). Batch retries only failures to start the
container (`batch.tf`).

`--dry-run` does step 2 only and prints the plan. It needs only a BaseSpace token.

## BaseSpace token

The job reads a **dedicated read-only token**, passed by Batch from Secrets Manager
(`ngs-transfer/basespace`) as `BASESPACE_ACCESS_TOKEN`, the variable `bs` reads. Don't reuse
the `bs` CLI's default token: it also has write and move-to-trash scopes.

```sh
bs auth --config ngs-transfer --scopes "READ GLOBAL,BROWSE GLOBAL"   # approve in the browser
aws secretsmanager put-secret-value --secret-id ngs-transfer/basespace \
  --secret-string "$(bs whoami -c ngs-transfer -f csv -F AccessToken)" >/dev/null
```

For LocalStack, prefix the second command with
`AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1` and add
`--endpoint-url http://localhost:4566`.

## Development

```sh
cd services/ngs-transfer-basespace
uv sync
uv run ruff check . && uv run pytest
```

The selection rules are tested on a real project listing (`tests/data/ngsr002_datasets.json`:
BaseSpace project `NGSR002_requeue_test`, a BCL Convert run plus a requeue; user fields removed).

Image (arm64; build context is the repo root, see `.dockerignore`). `bs` and the AWS CLI are
pinned by version and SHA-256 in the `Dockerfile`:

```sh
docker build -f services/ngs-transfer-basespace/Dockerfile -t ngs-transfer-basespace:dev .
```

Run it against real BaseSpace and LocalStack (S3 and the status table), with the token from the
LocalStack secret. Never echo the token; `-e NAME` passes it without putting it on the command line:

```sh
export BASESPACE_ACCESS_TOKEN="$(AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test \
  AWS_DEFAULT_REGION=us-east-1 aws --endpoint-url http://localhost:4566 \
  secretsmanager get-secret-value --secret-id ngs-transfer/basespace --query SecretString --output text)"

# Plan only:
docker run --rm -e BASESPACE_ACCESS_TOKEN ngs-transfer-basespace:dev \
  --system basespace --project-id 531725311 --dry-run --ngsr-id NGSR002

# Real copy into LocalStack (the row must exist and be SUBMITTED):
docker run --rm --network host -e BASESPACE_ACCESS_TOKEN \
  -e AWS_ENDPOINT_URL=http://localhost:4566 -e AWS_ACCESS_KEY_ID=test -e AWS_SECRET_ACCESS_KEY=test \
  -e AWS_DEFAULT_REGION=us-east-1 -e NGS_RAW_BUCKET=somebiotech-prod-ngs-raw \
  -e AWS_BATCH_JOB_ID=local-1 ngs-transfer-basespace:dev --system basespace --project-id 531725311
```

## Running on AWS Batch

Normally the poller submits jobs. By hand: add (or edit) the project's row with `ngsr_id` and
`status = SUBMITTED`, then:

```sh
aws batch submit-job --job-queue ngs-transfer-basespace --job-definition ngs-transfer-basespace \
  --job-name basespace-401234567 --parameters project_id=401234567
```

## Poller (Lambda)

**Switched off** (`poller.tf`: schedule `DISABLED`) until it's reworked for the status table:
it still follows the earlier design (runs and projects, trial-data overrides) and would submit
jobs with inputs the job no longer takes. Its code (`poller.py`, `basespace.py`, `plan.py`,
`ids.py`, `lims/fixtures/`) goes with that rework.

```sh
./scripts/build-poller.sh          # → dist/poller.zip (arm64, Python 3.13, reproducible)
```
