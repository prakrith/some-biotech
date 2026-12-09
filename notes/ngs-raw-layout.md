# ngs-raw: layout and transfer pattern

How sequencing data lands in `somebiotech-prod-ngs-raw`, and the contract every transfer
(BaseSpace now, PacBio/SMRT Link next) follows. IDs come from the LIMS; see `lims/README.md`.

## Keys

```
<run-id>/<source-unit>/<path at source>
<run-id>/<source-unit>/_transfer/manifest.json
```

| Segment | What | Example |
|---|---|---|
| `<run-id>` | LIMS Sequencing Run registry ID: `NGSR` + at least 3 digits | `NGSR001` |
| `<source-unit>` | `<system>-<type>-<id>`: the thing copied from the source system, with that system's ID | `bs-run-250990772`, `bs-project-378853479` |
| `<path at source>` | Relative path as the source system shows it. Never renamed. | `InterOp/TileMetricsOut.bin` |

BaseSpace example:

```
NGSR001/bs-run-250990772/RunInfo.xml                       run files (BCLs under Data/ only on request)
NGSR001/bs-run-250990772/InterOp/...
NGSR001/bs-run-250990772/_transfer/manifest.json
NGSR001/bs-project-378853479/BSMP001_S1_L001_R1_001.fastq.gz   biosample FASTQs, flat
NGSR001/bs-project-378853479/Fastq Report/Reports/...          any other dataset: <dataset name>/<path>
NGSR001/bs-project-378853479/_transfer/manifest.json
```

- **No platform at the top.** The run ID is the org's ID and works for every platform. The
  platform is in the LIMS record, the source-unit prefix and the manifest.
- **One run can have several source units** (run folder + FASTQ project, a re-demux into a
  new project; PacBio units are defined with the PacBio transfer). Each is transferred and
  verified independently.
- **Biosamples**: the lab sets the sample sheet `Sample_ID` to the LIMS Biosample registry ID
  (`BSMP###`), so demultiplexed FASTQ names start with it. The manifest maps biosample → files.
  Each Biosample belongs to one run; re-sequencing a library is a new Biosample linked to the
  same experimental sample (`lims/README.md`).
- **BCLs** (`bs-run-*/Data/`) are copied only when the job is asked to (`--include-bcl`).
  Decide before the first transfer: the manifest is write-once, so adding BCLs to an
  already-transferred run isn't supported yet (the job refuses rather than claiming success).
  In the trial run they're 27.6 of 28.6 GB, and they're only needed to regenerate FASTQs
  (e.g. re-demultiplexing with a corrected sample sheet).
- Platform-specific notes: BaseSpace FASTQ datasets whose files are FASTQs are written flat;
  everything else in a project keeps `<dataset name>/` in front. The job fails before writing
  anything if two source files map to the same key.

## Rules every transfer follows

1. **How ngs-raw protects data** (`live/prod/ngs-data`; the standard raw-layer setup in AWS's
   data-lake guidance):
   - **Versioning:** an overwrite or delete keeps the previous version, so it can be undone.
   - **365-day undo window:** a lifecycle rule permanently removes replaced/deleted versions
     after 365 days, so a mistake must be noticed and reverted within a year.
   - **Least privilege:** transfer roles have no delete permissions; people with admin access
     can still overwrite or delete (recoverable for 365 days, not prevented).
   - No Object Lock and no custom write-once bucket policy (considered and removed: in
     GOVERNANCE mode Object Lock adds little on top of this, and the write-once policy was a
     non-standard control that LocalStack couldn't test).
2. **Transfers don't overwrite.** The job sends `If-None-Match: *` on each write so S3 refuses
   to replace an existing key; this is the job's own behaviour, not a bucket requirement.
3. **Idempotent resume.** On `412 Precondition Failed` (key exists), or when a HEAD finds the
   key, the job re-hashes the source and compares with the stored object: same checksum = skip,
   different = fail loudly. Nothing is ever overwritten.
4. **Checksums**, three layers:
   - S3 full-object **CRC64NVME**, sent with the upload and verified by S3 (S3 supports
     full-object checksums on multipart uploads only for CRC algorithms). Readable later via
     `HeadObject` with checksum mode.
   - **MD5** computed by the job while streaming and stored in the manifest (what `md5sum -c`,
     SRA and collaborators use).
   - **Source checksum**, checked when the source exposes one. In the trial account,
     BaseSpace's file `ETag` is Illumina's S3 multipart ETag with the `-N` suffix stripped
     (checked on two files: `RunInfo.xml` = md5 of its md5; an 839 MB FASTQ matched with
     5 MiB parts). The job recomputes it.
5. **Manifest last.** `_transfer/manifest.json` is written after every file is verified. Its
   presence means the source unit is complete; consumers should key off it, never off
   individual files. Planned trigger: an EventBridge rule on `Object Created` with a key
   `suffix` filter (EventBridge supports suffix matching). Needs EventBridge enabled on
   ngs-raw (not done yet); check the pattern against a real event.

### Manifest (v1)

```json
{
  "schema_version": 1,
  "run_id": "NGSR001",
  "source": {"system": "basespace", "type": "project", "id": "378853479", "name": "..."},
  "transfer": {"tool": "ngs-transfer-basespace", "version": "0.1.0", "job_id": "...",
               "started_at": "...", "completed_at": "...", "options": {"include_bcl": false}},
  "biosamples": {"BSMP001": ["BSMP001_S1_L001_R1_001.fastq.gz", "BSMP001_S1_L001_R2_001.fastq.gz"]},
  "files": [
    {"key": "NGSR001/bs-project-378853479/BSMP001_S1_L001_R1_001.fastq.gz",
     "size": 696136943, "md5": "...", "crc64nvme": "<base64>",
     "source": {"id": "30266717237", "path": "...", "etag": "...", "etag_verified": true},
     "status": "uploaded"}
  ]
}
```

`status` is `uploaded` or `already_present` (resume). `etag_verified` is `false` when the
job couldn't check it (no source ETag, or the part size couldn't be determined); a definite
mismatch fails the file instead. Never omitted.

## Transfer status table

`ngs-transfers` (DynamoDB, in `live/prod/ngs-data`): one row per transfer unit, shared by every
transfer (BaseSpace now, PacBio later). It answers "what's transferred, running or failed?" and
is where an engineer intervenes. The manifest in S3 stays as the file list with checksums for
whoever uses the data. (The BaseSpace poller and job don't use the table yet; until they do,
they rely on manifests and Batch job lookups.)

| Column | Example | Written by |
|---|---|---|
| `unit` (partition key) | `basespace#project#378853479` (`<source>#<type>#<id>`) | poller or engineer |
| `run_id` | `NGSR001` | poller (from the project name) or engineer |
| `source_name` | BaseSpace project name | poller |
| `status` | see below | everyone |
| `replace` | `true` or absent | engineer |
| `job_id` | Batch job ID | poller |
| `files`, `bytes`, `manifest_key` | counts and S3 key of the manifest | job |
| `error` | short reason | job or poller |
| `updated_at` | ISO timestamp | everyone |

Statuses:

```
(no row) or PENDING ──poller claims──► SUBMITTED ──job starts──► RUNNING ──► COMPLETE / FAILED
                                           ▲                                        │
                                           └──────── engineer sets RETRY ───────────┘
```

- `PENDING`: created by an engineer, e.g. for a project not named with an NGSR ID.
- `RETRY`: set by an engineer on a `FAILED` or `COMPLETE` row; with `replace = true` the job may
  overwrite files whose contents differ (previous versions stay restorable for 365 days).

Rules:

1. **Claiming.** The poller moves a unit to `SUBMITTED` with a conditional write (only if the row
   doesn't exist or is `PENDING`/`RETRY`), so a unit is never submitted twice.
2. **No automatic retries.** `FAILED` stays `FAILED` until an engineer sets `RETRY`.
3. **Stuck rows.** Each poll checks Batch for `SUBMITTED`/`RUNNING` rows and marks `FAILED` any
   whose job died without updating its row (timeout, container killed).

Engineers edit rows in the DynamoDB console (Explore items) or with `aws dynamodb update-item`.
The table has point-in-time recovery (restore to any moment in the last 35 days) and deletion
protection. The poller reads the whole table each poll (a scan), which is fine for thousands of
rows; add an index on `status` beyond that.

## What runs a transfer

**AWS Batch on Fargate**, one job per source unit. The container streams each file from the
source into S3 (PutObject up to 16 MiB, multipart above; no local disk), several files at a time.

- The trial NextSeq run is 28.6 GB in 12.8k files; higher-output instruments produce larger
  runs. A unit can take hours to copy, and Lambda stops at 15 minutes.
- Batch gives a queue, retries, per-job parameters and logs, and costs nothing when idle.
- Rejected: Lambda + Step Functions Distributed Map per file (works, more moving parts),
  ECS scheduled task (no job queue), always-on EC2.
- Networking: shared `live/prod/network` VPC, public subnets with no inbound access, an S3
  gateway endpoint, no NAT. In the trial (US) account, file URLs point to Illumina's S3 bucket
  in us-east-1, so bulk traffic goes through the gateway endpoint; API calls go out via the
  task's public IP.

Trigger: EventBridge Scheduler runs a poller Lambda hourly (`poller.tf`); manual
`aws batch submit-job` still works. The BaseSpace API reference documents no webhooks, so
polling is the only option. Each poll:

- lists runs created in the last 14 days and skips runs BaseSpace is still receiving;
- reads the run's `SampleSheet.csv`: `RunName` must be an `NGSR` ID (else "not a LIMS run");
- run unit: submitted unless its manifest exists or Batch lists a job with the same name
  (`NGSR001-bs-run-<id>`) in any state (one `ListJobs` lookup by name);
- project units: from `[Cloud_Data] ProjectName`, matched to BaseSpace projects by exact name,
  submitted once every dataset is `Completed` and every `Sample_ID` the sheet assigns to the
  project has a FASTQ there. This "FASTQ generation finished" test is checked only against
  the trial data (CLI-uploaded datasets), not a real BaseSpace FASTQ generation run.
- FAILED jobs aren't resubmitted automatically; resubmit by hand after fixing the cause.

The poller can only read the token, HEAD manifests, and submit/list jobs; it can't write to
ngs-raw.

PacBio: same keys, rules and manifest. If its uploader runs outside AWS (e.g. next to an
on-prem SMRT Link server), it can assume its role through IAM Roles Anywhere instead of
running in Batch.

## IAM pattern

Each transfer stack (`live/prod/ngs-transfer-<source>/`) owns its roles. Grants live on the
role, not the bucket; ngs-raw's bucket policy only denies non-TLS requests.

- **Job role** (trusted by `ecs-tasks.amazonaws.com`, with `aws:SourceAccount`):
  - `s3:PutObject`, `s3:GetObject`, `s3:AbortMultipartUpload`, `s3:ListMultipartUploadParts`
    on `ngs-raw/NGSR*/<system>-*` (e.g. `NGSR*/bs-*`), so each source can only write its own
    source units.
  - `s3:ListBucket` on the bucket: without it, HEAD on a missing key returns 403, not 404
    (HeadObject API docs).
  - `secretsmanager:GetSecretValue` on its own source credential.
  - No deletes, retention, legal-hold or governance-bypass permissions.
- **Execution role**: pull the image from ECR, write CloudWatch logs.
- **Source credentials** live in Secrets Manager (`ngs-transfer/<source>`). Terraform creates
  the secret without a value; a person loads a dedicated, read-only credential out of band so
  it never appears in state.

## Open / deferred

- Alerting on failed jobs and runs stuck "not ready" for days (EventBridge rule on Batch job
  state change → SNS).
- Choosing BCLs per run (e.g. a LIMS field) instead of always off in the poller.
- LIMS lookup: the job currently trusts the IDs in the sample sheet (format-checked). Later,
  confirm NGSR/BSMP against Benchling and write the S3 location back to the run entity.
- Re-demux handling beyond "new source unit".
- Detecting human overwrites/deletes in ngs-raw (e.g. CloudTrail data events or an
  EventBridge rule on writes by anyone other than a transfer role). Not set up.
