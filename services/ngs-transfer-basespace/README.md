# ngs-transfer-basespace

Copies one BaseSpace **run** or **project** into `ngs-raw` under its LIMS Sequencing Run ID,
write-once and checksummed. Layout and rules: [notes/ngs-raw-layout.md](../../notes/ngs-raw-layout.md).
Infrastructure: [infrastructure/live/prod/ngs-transfer-basespace](../../infrastructure/live/prod/ngs-transfer-basespace).

```
NGSR001/bs-run-250990772/...            run files (BCLs under Data/ only with --include-bcl true)
NGSR001/bs-project-378853479/...        FASTQs (flat) + other datasets under <dataset name>/
NGSR001/bs-*/_transfer/manifest.json    written last = complete
```

## How it works

1. **Plan**: list the source files and map them to keys. Fails before writing anything if an
   ID is wrong or two files map to one key.
   - Run: the `NGSR` ID must match the sample sheet's `[Header] RunName`.
   - Project: each FASTQ dataset's sample name must be a `BSMP` ID.
   - `--overrides` (trial data only) supplies these IDs instead; see `lims/fixtures/`.
2. **Copy** files in parallel (`--concurrency`, default 8). Each file streams from BaseSpace's
   presigned S3 URL into S3: PutObject up to 16 MiB, multipart above. Nothing touches local disk.
   - Every write sends `If-None-Match: *` and a full-object CRC64NVME that S3 verifies.
   - MD5 is computed on the way through, and the source's S3 ETag is recomputed and checked.
   - A key that already exists is re-hashed from the source and compared, never overwritten.
3. **Manifest** (`_transfer/manifest.json`) is written last with per-file size, MD5, CRC64NVME,
   source IDs and biosample mapping. If it already exists, the job exits 0, unless it was
   written without BCLs and this job asks for them (exit 2: adding BCLs later isn't supported).

The job refuses (exit 2) runs BaseSpace hasn't finished receiving (status Running / Paused /
Uploading, or no upload-completed date) and projects with any dataset not `Completed`, so a
manifest never marks a partial copy as complete. Archived or deleted file data is refused too.

Exit codes: `0` done, `1` retryable (network, short reads), `2` permanent (IDs, conflicting
content). Batch retries only exit 1 / infrastructure failures.

## BaseSpace token

The job reads a **dedicated read-only token** from Secrets Manager (`ngs-transfer/basespace`).
Don't reuse the `bs` CLI's default token: it also has write and move-to-trash scopes.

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
uv run ruff check . && uv run pytest        # LocalStack tests skip if it isn't running

# Run against LocalStack (bootstrap, ngs-data and the transfer stack applied; token loaded)
export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1 \
  AWS_ENDPOINT_URL=http://localhost:4566 \
  NGS_RAW_BUCKET=somebiotech-prod-ngs-raw BASESPACE_SECRET_ID=ngs-transfer/basespace
uv run ngs-transfer-basespace --unit run --source-id 250990772 --run-id NGSR001 \
  --overrides ../../lims/fixtures/basespace-trial.yaml --dry-run
```

Image (build context is the repo root; see `.dockerignore`):

```sh
docker build -f services/ngs-transfer-basespace/Dockerfile -t ngs-transfer-basespace .
```

## Poller (Lambda)

`ngs_transfer_basespace.poller.handler` runs hourly (EventBridge Scheduler) and submits a Batch
job for each run/project that's ready and not yet transferred. Rules: notes/ngs-raw-layout.md.
It imports nothing that needs `awscrt`, so its package is small:

```sh
./scripts/build-poller.sh          # → dist/poller.zip (arm64, Python 3.13, reproducible)
```

Try it locally against real BaseSpace without submitting anything (`DRY_RUN=true`):

```sh
# with the LocalStack environment from above
JOB_QUEUE=ngs-transfer-basespace JOB_DEFINITION=ngs-transfer-basespace DRY_RUN=true \
  LOOKBACK_DAYS=2000 OVERRIDES=../../lims/fixtures/basespace-trial.yaml \
  uv run python -c 'from ngs_transfer_basespace.poller import handler; print(handler({}, None))'
```

`OVERRIDES` is a path inside the package (`fixtures/basespace-trial.yaml` when deployed); the
submitted job gets the same file under `/app/`.

## Running on AWS Batch

```sh
aws batch submit-job --job-queue ngs-transfer-basespace --job-definition ngs-transfer-basespace \
  --job-name NGSR001-bs-run-250990772 \
  --parameters unit=run,source_id=250990772,run_id=NGSR001
```

Trial data: add `overrides=/app/fixtures/basespace-trial.yaml` to `--parameters`.
