# Basespace Data Transfer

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
  - Takes the token from `BASESPACE_ACCESS_TOKEN` and the server from `BASESPACE_API_SERVER`.
- FASTQ generation app: BCL Convert (DRAGEN-based, v2 sample sheets) for NextSeq 1000/2000 and
  NovaSeq X; the trial run is a NextSeq 2000 with a `[BCLConvert_Settings]` sheet. NextSeq
  1000/2000 runs must be requeued by launching BCL Convert with an edited v2 sheet; Status →
  Requeue returns an error for them (Illumina bulletin 2020/11, KB 6472).
- Requeueing FASTQ generation (edited sample sheet) adds new FASTQs to the project named in the
  sheet, or one named after the sheet's `RunName`, and marks earlier FASTQs "QC Failed" (Illumina
  KB 6472, KB 7009). Only the run owner can requeue, up to five times (KB 1321). The dataset
  listing includes `QcStatus`: the API accepts `Undefined`, `QcPassed` and `QcFailed` (others are
  rejected as invalid; checked Dec 2026). All trial datasets are `Undefined`. Users can also mark
  datasets QC Failed by hand (KB 7009).
- `aws s3 sync` (CLI 2.42.5) sends CRC64NVME by default (S3 verifies); after a re-download,
  plain `sync` re-uploads (newer timestamps), `--size-only` skips unchanged files.
- BaseSpace API (v2 for projects, datasets and files; v1pre3 for file content) via a
  dedicated read-only token (`READ GLOBAL,BROWSE GLOBAL`) in Secrets Manager. The `bs` CLI's
  default token also has write and move-to-trash scopes.
- Readiness: the v2 project dataset listing returns each dataset's `UploadStatus` and its app
  session's `ExecutionStatus` in one call (checked Dec 2026 on the trial project, where all 34
  datasets came from CLI uploads, each its own app session, all `Complete`). In a real BCL
  Convert run, datasets appeared 30 seconds to 6.5 minutes before the analysis was `Complete`
  ([basespace-requeue-test.md](basespace-requeue-test.md)).
- Trial account: the run's `ExperimentName` and the project's `Name` are identical, which
  suggests the project took its name from the run.
- In the trial (US) account, file content is served from Illumina's S3 bucket in us-east-1
  (presigned URLs), the same region as ngs-raw.
- File `ETag` = Illumina's S3 multipart ETag without the `-N` suffix (checked on two files);
  the GET response header keeps it, which gives the part count needed to recompute and verify it.
- No webhooks in the API reference; new runs/datasets are found by polling.

Trial account (Dec 2026): run 250990772 (NextSeq 2000 simulator, 12,807 files, 28.6 GB, 27.6 GB
of it BCLs under `Data/`), project 378853479 (34 datasets, 124 files, 30.7 GB). The project's
FASTQs were uploaded with the CLI, so BaseSpace has no biosamples and no link from them to the run.


Notes:
- Runs contain all run files uploaded from the instrument to BaseSpace. Files produced from demultiplexing, including FASTQs, are not included as a part of the run. FASTQs from runs demultiplexed locally will remain on the instrument, while FASTQs from runs demultiplexed on BaseSpace will be housed as a data set in the project associated with the FASTQ generation analysis. 
- Analyses, or app sessions, receive input data and process it to produce output data. The first analysis performed on most data uploaded to BaseSpace is FASTQ generation, which is usually performed automatically on runs uploaded to BaseSpace. Analyses output their data as data sets. These are stored into projects, and analyses do not store any data themselves. **When a run is uploaded to BaseSpace with a valid sample sheet, an automatic FASTQ generation analysis is triggered, outputting a FASTQ data set for each sample into their specified projects, or creating a new project to house them if no project(s) are specified.**
- Biosamples are the primary unit for analysis beyond FASTQ generation on BaseSpace. Once a run is demultiplexed, the generated FASTQ data sets are associated with biosamples corresponding to the listed sample IDs provided on the sample sheet.
- Projects house the outputs of analyses, as well as other files the user uploads manually to them. They do not house any bcls or metrics files from runs. Projects can contain data from multiple analyses. 

Sources:
1. https://knowledge.illumina.com/software/cloud-software/software-cloud-software-reference_material-list/000007009
