# BaseSpace Data Transfer

Design: see [ngs-raw-layout.md](ngs-raw-layout.md) (including "IDs and where they appear") and
[lims/README.md](../lims/README.md) (what the LIMS IDs are).

- Projects only: one Batch job per BaseSpace project, written under
  `<NGSR id>/bs-project-<id>/` (one folder per dataset, as `bs` downloads it). The NGSR ID is taken from the start of the
  project name. The job uses `bs download dataset` + `md5sum` + `aws s3 sync`, one dataset at a time.
- `bs` CLI 1.7.1 findings (Dec 2026, trial project):
  - `bs download dataset -i <id> -o <dir>` writes the dataset's files with their sub-paths,
    plus `<dataset name>_<dataset id>.json` metadata (`--no-metadata` skips it).
  - Re-running skips files that already exist with the same name and size.
  - No checksum or verify option, and no verification in its verbose log.
  - Takes the token from `BASESPACE_ACCESS_TOKEN` and the server from `BASESPACE_API_SERVER`
    (works in the job image, Dec 2026).
  - Prints a single JSON object instead of a one-item list (`bs list datasets`,
    `bs dataset content` with `-f json`); callers must handle both.
  - A dataset's `TotalSize` equals the sum of its files' `Size` (checked on two datasets).
  - The dataset listing includes each dataset's analysis (`AppSession`: `Id`, `Name`,
    `DateCreated`, `ExecutionStatus`, `Application.Name`), so one call shows which analysis made
    which dataset.
  - Illumina publishes Linux builds for amd64 and arm64 at a pinned-version URL
    (`https://launch.basespace.illumina.com/CLI/<version>/arm64-linux/bs`).
  - A FASTQ dataset uploaded with `bs upload dataset` is named after the sample (`BSMP001`); the
    trial project's older uploads are named `<sample>_L1`.
- FASTQ generation app: BCL Convert (DRAGEN-based, v2 sample sheets) for NextSeq 1000/2000 and
  NovaSeq X; the trial run is a NextSeq 2000 with a `[BCLConvert_Settings]` sheet. NextSeq
  1000/2000 runs must be requeued by launching BCL Convert with an edited v2 sheet; Status →
  Requeue returns an error for them (Illumina bulletin 2020/11, KB 6472).
- Requeueing FASTQ generation (edited sample sheet) adds new FASTQs to the project named in the
  sheet, or one named after the sheet's `RunName`, and marks earlier FASTQs "QC Failed" (Illumina
  KB 6472, KB 7009). Seen for a BCL Convert requeue (Dec 2026): only the sample datasets were
  marked, not the old `Undetermined`, logs or reports. Only the run owner can requeue, up to
  five times (KB 1321). The dataset
  listing includes `QcStatus`: the API accepts `Undefined`, `QcPassed` and `QcFailed` (others are
  rejected as invalid; checked Dec 2026). All trial datasets are `Undefined`. Users can also mark
  datasets QC Failed by hand (KB 7009).
- `aws s3 sync` (CLI 2.42.5) sends CRC64NVME by default (S3 verifies); after a re-download,
  plain `sync` re-uploads (newer timestamps), `--size-only` skips unchanged files.
- The job and poller use a dedicated read-only token (`READ GLOBAL,BROWSE GLOBAL`) in Secrets
  Manager. The `bs` CLI's default token also has write and move-to-trash scopes.
- Readiness: the v2 project dataset listing returns each dataset's `UploadStatus` and its app
  session's `ExecutionStatus` in one call (checked Dec 2026 on the trial project, where all 34
  datasets came from CLI uploads, each its own app session, all `Complete`). In a real BCL
  Convert run, datasets appeared 30 seconds to 6.5 minutes before the analysis was `Complete`,
  and none appeared after it ([ngs-basespace-requeue-test.md](ngs-basespace-requeue-test.md)).
  That was watched through the analysis's own status (`bs get appsession`); the copy of the
  status inside the dataset listing was only seen after the analysis had finished.
- Background (from the earlier streaming copier): in the trial (US) account, file content is
  served from Illumina's S3 bucket in us-east-1 (presigned URLs), the same region as ngs-raw.
- Each file has an `ETag`, Illumina's S3 multipart ETag. `bs dataset content` shows it with the
  `-N` part count (e.g. `…-73`, Dec 2026); an earlier check through the API saw it without the
  suffix, with the part count in the download's response header. Relevant only if downloads are
  ever checked against it (not done: the job checks sizes).
- No webhooks in the API reference; new runs/datasets are found by polling.

Trial account (Dec 2026): run 250990772 (NextSeq 2000 simulator, 12,807 files, 28.6 GB, 27.6 GB
of it BCLs under `Data/`), project 378853479 (34 datasets, 124 files, 30.7 GB). The project's
FASTQs were uploaded with the CLI, so BaseSpace has no biosamples and no link from them to the run.


Notes:
- Runs contain all run files uploaded from the instrument to BaseSpace. Files produced from demultiplexing, including FASTQs, are not included as a part of the run. FASTQs from runs demultiplexed locally will remain on the instrument, while FASTQs from runs demultiplexed on BaseSpace will be housed as a data set in the project associated with the FASTQ generation analysis. 
- Analyses, or app sessions, receive input data and process it to produce output data. The first analysis performed on most data uploaded to BaseSpace is FASTQ generation, which is usually performed automatically on runs uploaded to BaseSpace. Analyses output their data as data sets. These are stored into projects, and analyses do not store any data themselves. **When a run is uploaded to BaseSpace with a valid sample sheet, an automatic FASTQ generation analysis is triggered, outputting a FASTQ data set for each sample into their specified projects, or creating a new project to house them if no project(s) are specified.**
  - Not in our test: a run uploaded with `bs upload run` and a v2 sheet started no analysis; see
    [ngs-basespace-requeue-test.md](ngs-basespace-requeue-test.md).
- Biosamples are the primary unit for analysis beyond FASTQ generation on BaseSpace. Once a run is demultiplexed, the generated FASTQ data sets are associated with biosamples corresponding to the listed sample IDs provided on the sample sheet.
- Projects house the outputs of analyses, as well as other files the user uploads manually to them. They do not house any bcls or metrics files from runs. Projects can contain data from multiple analyses. 

Sources:
1. https://knowledge.illumina.com/software/cloud-software/software-cloud-software-reference_material-list/000007009
