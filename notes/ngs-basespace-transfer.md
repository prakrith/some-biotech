# Basespace Data Transfer

Design: see [ngs-raw-layout.md](ngs-raw-layout.md) (keys, rules, manifest, runner, IAM) and
[lims/README.md](../lims/README.md) (NGSR/BSMP ID contract).

- One Batch job per BaseSpace unit: `bs-run-<id>` (run files; BCLs only with `--include-bcl`)
  or `bs-project-<id>` (FASTQ datasets), written under `<NGSR id>/`.
- BaseSpace API (v1pre3 for runs and file content, v2 for project datasets) via a dedicated
  read-only token (`READ GLOBAL,BROWSE GLOBAL`) in
  Secrets Manager. The `bs` CLI's default token also has write and move-to-trash scopes.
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
