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
  new project, PacBio cells/projects). Each is transferred and verified independently.
- **Biosamples**: the lab sets the sample sheet `Sample_ID` to the LIMS Biosample registry ID
  (`BSMP###`), so demultiplexed FASTQ names start with it. The manifest maps biosample → files.
  A biosample sequenced on several runs is found through the LIMS links, not the key path.
- **BCLs** (`bs-run-*/Data/`) are copied only when the job is asked to (`--include-bcl`).
  They're most of a run's size and are only needed to demultiplex again.
- Platform-specific notes: BaseSpace FASTQ datasets whose files are FASTQs are written flat;
  everything else in a project keeps `<dataset name>/` in front. The job fails before writing
  anything if two source files map to the same key.

## Rules every transfer follows

1. **Keys are write-once.** ngs-raw's bucket policy (see `live/prod/ngs-data`) denies:
   - object creation (`PutObject`, `CompleteMultipartUpload`, `CopyObject`) without
     `If-None-Match: *`;
   - `DeleteObject`/`DeleteObjectVersion` for everyone except a break-glass role.

   A correction is a new source unit (e.g. re-demux → new project → new folder), or a
   break-glass delete followed by a re-transfer. Lifecycle rules are not affected.
2. **Uploader requirements.** Every PUT and CompleteMultipartUpload sends `If-None-Match: *`.
   boto3's managed transfers (`upload_file`/`upload_fileobj`), `aws s3 cp` and `aws s3 sync`
   don't (s3transfer 0.19 has no `IfNoneMatch` in its allowed upload args), so they can't write
   to ngs-raw. `CopyObject` into the bucket stops working too (AWS docs). Check DataSync and
   SMRT Link's own S3 export before relying on them.
3. **Idempotent resume.** On `412 Precondition Failed` (key exists), or when a HEAD finds the
   key, the job re-hashes the source and compares with the stored object: same checksum = skip,
   different = fail loudly. Nothing is ever overwritten.
4. **Checksums**, three layers:
   - S3 full-object **CRC64NVME**, sent with the upload and verified by S3 (S3 supports
     full-object checksums on multipart uploads only for CRC algorithms). Readable later via
     `HeadObject` with checksum mode.
   - **MD5** computed by the job while streaming and stored in the manifest (what `md5sum -c`,
     SRA and collaborators use).
   - **Source checksum**, checked when the source exposes one. BaseSpace's file `ETag` is
     Illumina's S3 multipart ETag with the `-N` suffix stripped (checked: `RunInfo.xml` =
     md5 of its md5; an 839 MB FASTQ matched with 5 MiB parts). The job recomputes it.
5. **Manifest last.** `_transfer/manifest.json` is written after every file is verified. Its
   presence means the source unit is complete; consumers should key off it (EventBridge rule
   on `Object Created` with key suffix `_transfer/manifest.json`), never off individual files.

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
part size couldn't be determined, never omitted.

## What runs a transfer

**AWS Batch on Fargate**, one job per source unit. The container streams each file from the
source into an S3 multipart upload (no local disk), several files at a time.

- Runs range from tens of GB (this NextSeq run: 28.6 GB, 12.8k files) to multiple TB
  (NovaSeq X). Lambda's 15-minute limit rules it out for whole units.
- Batch gives a queue, retries, per-job parameters and logs, and costs nothing when idle.
- Rejected: Lambda + Step Functions Distributed Map per file (works, more moving parts),
  ECS scheduled task (no queue/retries), always-on EC2.
- Networking: shared `live/prod/network` VPC, public subnets with no inbound access, an S3
  gateway endpoint, no NAT. BaseSpace serves files from Illumina's S3 bucket in us-east-1, so
  bulk traffic goes through the gateway endpoint; API calls go out via the task's public IP.

Trigger: phase 1 is a manual `aws batch submit-job`. Phase 2: EventBridge Scheduler → a small
Lambda that lists completed BaseSpace runs, reads the `NGSR` ID from the run name, skips units
whose manifest exists, and submits jobs. (I found no BaseSpace webhook to use instead; unverified.)

PacBio (SMRT Link usually runs on-prem): same keys, rules and manifest. If the uploader runs
on-prem, it assumes its role through IAM Roles Anywhere instead of running in Batch.

## IAM pattern

Each transfer stack (`live/prod/ngs-transfer-<source>/`) owns its roles. Grants live on the
role, not the bucket; ngs-raw's bucket policy only holds denies (TLS, write-once, deletes).

- **Job role** (trusted by `ecs-tasks.amazonaws.com`, with `aws:SourceAccount`):
  - `s3:PutObject`, `s3:GetObject`, `s3:AbortMultipartUpload`, `s3:ListMultipartUploadParts`
    on `ngs-raw/NGSR*/<system>-*` (e.g. `NGSR*/bs-*`), so each source can only write its own
    source units.
  - `s3:ListBucket` on the bucket (needed for HEAD to return 404 rather than 403).
  - `secretsmanager:GetSecretValue` on its own source credential.
  - No deletes, retention, legal-hold or governance-bypass permissions.
- **Execution role**: pull the image from ECR, write CloudWatch logs.
- **Source credentials** live in Secrets Manager (`ngs-transfer/<source>`). Terraform creates
  the secret without a value; a person loads a dedicated, read-only credential out of band so
  it never appears in state.

## Open / deferred

- Event-driven trigger (phase 2 poller).
- LIMS lookup: the job currently trusts the IDs in the sample sheet (format-checked). Later,
  confirm NGSR/BSMP against Benchling and write the S3 location back to the run entity.
- Re-demux handling beyond "new source unit".
- LocalStack doesn't fully evaluate bucket-policy conditions, so write-once enforcement is
  only proven on real AWS (unverified there: nothing has been applied).
