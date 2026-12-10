# NGS transfer design: BaseSpace → ngs-raw

How sequencing data gets from Illumina BaseSpace into the `somebiotech-prod-ngs-raw` S3 bucket,
and the pattern the PacBio/SMRT Link transfer will follow. LIMS IDs: `lims/README.md`.

> **Status (Dec 2026).** This is the target design. Built and on main (applied to LocalStack
> only): the ngs-raw bucket and the `ngs-transfers` status table. The statuses (including
> `WAITING`) are values in a column, so they need no further infrastructure. Not yet built: the
> transfer job described here (PR #5) and the poller changes (next PR). The code on main still follows the
> earlier design (a custom Python streaming service; runs and projects; no status table) until
> those PRs land. Behaviour marked "seen" or "Dec 2026 test" was checked in BaseSpace
> (`notes/ngs-basespace-requeue-test.md`). Nothing has been applied to real AWS.

## Start here: the transfer status table

Everything in this design revolves around one table, `ngs-transfers` (DynamoDB). It has **one row
per BaseSpace project** we've seen, and its `status` column says where that project is. An example
of what it could look like on a given day:

| system | project_id | ngsr_id | project_name (in BaseSpace) | status | job_id | files | bytes | skipped | error | What it means |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `basespace` | `401234567` | `NGSR001` | `NGSR001 NEB P1 600c` | `COMPLETE` | `a1b2…` | 179 | 38.2 GB | 38 |   | Copied to `s3://…/NGSR001/bs-project-401234567/`. 38 datasets from an earlier, superseded BCL Convert run were left out. Done. |
| `basespace` | `401234890` | `NGSR002` | `NGSR002_P2` | `RUNNING` | `c3d4…` |   |   |   |   | The transfer job is copying it right now. |
| `basespace` | `401235111` | `NGSR003` | `NGSR003` | `SUBMITTED` | `e5f6…` |   |   |   |   | Claimed by the poller; the job is waiting to start. |
| `basespace` | `401235300` |   | `NGSR008 IGK panel` | `WAITING` |   |   |   |   |   | BaseSpace hasn't finished demultiplexing it yet (BCL Convert still running). If it's still here after 24 hours, an alert goes out. |
| `basespace` | `378853479` |   | `NextSeq 2000: New England Biolabs…` | `UNMATCHED` |   |   |   |   | project name doesn't start with an NGSR ID | Finished in BaseSpace, but we can't tell which run it is. Waits for someone to fill in the NGSR ID or ignore it. |
| `basespace` | `401235555` | `NGSR004` | `NGSR004 IGH panel` | `UNMATCHED` |   |   |   |   | FASTQ names aren't BSMP IDs, e.g. `Exp02-07-…` | Right run, wrong sample names. Fix the sample sheet in BaseSpace and requeue. |
| `basespace` | `401236000` | `NGSR005` | `NGSR005` | `FAILED` | `a7b8…` |   |   |   | dataset `BSMP120` (240 GiB) is larger than the job's disk allows (190 GiB) | Something went wrong. Waits for someone to look at it. |
| `basespace` | `401236200` | `NGSR006` | `NGSR006` | `RETRY` |   |   |   |   |   | Someone asked for it to be copied again; the next poll picks it up. |
| `basespace` | `401237000` | `NGSR007` | `Old run, re-sent by hand` | `PENDING` |   |   |   |   |   | Added by hand (e.g. the name lacked the NGSR ID); the next poll picks it up. |
| `basespace` | `399000001` |   | `Illumina demo data` | `IGNORED` |   |   |   |   |   | Not ours to transfer. Never looked at again. |

Columns, in short:

- **`system`** + **`project_id`**: which project the row is about: the system it lives in
  (`basespace` now, `pacbio` later) and that system's project ID. Together they are the table's key
  (DynamoDB's *partition key* + *sort key*): one row per project, never two, and BaseSpace and
  PacBio IDs can't clash.
- **`ngsr_id`**: our LIMS Sequencing Run ID. It becomes the first folder in S3 (`NGSR001/…`).
- **`project_name`**: the project's name in BaseSpace, where the `ngsr_id` normally comes from.
- **`status`**: where the project is. The rest of this document explains how it moves.
- **`job_id`**: the AWS Batch job doing (or that did) the copying.
- **`files`, `bytes`**: filled in when the copy finishes (BaseSpace's files; `md5sums.txt` also
  lists `bs`'s metadata files).
- **`skipped`**: how many datasets were left out, because they're marked QC Failed or come from
  an older BCL Convert analysis (each one listed in `transfer.json`).
- **`error`**: why a project is `UNMATCHED` or `FAILED`.
- Not shown: **`updated_at`**, when the row last changed.

## Step by step: one project's journey

Following the first project in the example table, `NGSR001 NEB P1 600c` (BaseSpace project
`401234567`). The row is shown as it changes.

**Step 0: before sequencing (people and the LIMS).** The run is registered in the LIMS as
`NGSR001` and its samples as `BSMP001`, `BSMP002`, …. The run is set up (BaseSpace Run Planning,
or a sample sheet) with the BSMP IDs as sample IDs and a project name starting with `NGSR001`.
Row: none yet.

**Step 1: BaseSpace makes the FASTQs.** The run uploads to BaseSpace, and BCL Convert
(demultiplexing) fills project `401234567` with one dataset per sample (FASTQs named
`BSMP001_S1_L001_R1_001.fastq.gz`, …), plus `Undetermined`, logs and reports. For a run set up
for cloud analysis, BCL Convert is expected to start by itself (not yet seen; "To verify"). If the poller looks while BCL Convert is still running, it records the project as
`WAITING` and checks again each hour (an alert goes out if it's still `WAITING` after 24 hours).

| system | project_id | ngsr_id | project_name | status |
|---|---|---|---|---|
| `basespace` | `401234567` |   | `NGSR001 NEB P1 600c` | `WAITING` |

**Step 2: the poller finds it finished (hourly).** The project is finished (every dataset
uploaded, and BCL Convert's own status is `Complete`) and its name starts with an NGSR ID. The poller fills in
`ngsr_id`, claims it and submits a transfer job. (A project that's already finished the first time
the poller sees it goes straight here, without a `WAITING` row.)

| system | project_id | ngsr_id | project_name | status | job_id |
|---|---|---|---|---|---|
| `basespace` | `401234567` | `NGSR001` | `NGSR001 NEB P1 600c` | `SUBMITTED` | `a1b2…` |

**Step 3: the job starts and checks.** It sets the row to `RUNNING`, re-checks the `ngsr_id`,
lists the project's datasets, and sets aside (but records) any marked `QcFailed` or made by an
older BCL Convert analysis. On the rest, before downloading anything, it checks that every FASTQ is named with a BSMP ID (or is BCL Convert's `Undetermined`), no two datasets share a name, and no dataset is
too big for its disk. Row: `RUNNING`.

**Step 4: the job copies, one dataset at a time.** For each dataset: download it with `bs`, check
the size, compute MD5s, upload with `aws s3 sync`, delete the local copy. Each dataset lands in
its own folder under `s3://somebiotech-prod-ngs-raw/NGSR001/bs-project-401234567/`. Row: still
`RUNNING`.

**Step 5: the job finishes.** It uploads `_transfer/md5sums.txt` and `_transfer/transfer.json`, and
marks the row done.

| system | project_id | ngsr_id | project_name | status | job_id | files | bytes | skipped |
|---|---|---|---|---|---|---|---|---|
| `basespace` | `401234567` | `NGSR001` | `NGSR001 NEB P1 600c` | `COMPLETE` | `a1b2…` | 179 | 38.2 GB | 38 |

### When it doesn't go to plan

| At step | What went wrong | Row becomes | What happens next |
|---|---|---|---|
| 1 | BCL Convert fails or never starts | stays `WAITING` | After 24 hours, the alert email. Fix it in BaseSpace (e.g. requeue); once BCL Convert is `Complete`, the poller picks it up → step 2. Nothing to edit in the table. |
| 2 | The project name doesn't start with an NGSR ID | `UNMATCHED` (set by the poller) | Fill in `ngsr_id`, set `PENDING` → back to step 2 |
| 3 | FASTQs aren't named with BSMP IDs | `UNMATCHED` (set by the job; nothing copied) | Fix the v2 sample sheet and requeue BCL Convert ("Manual actions"), set `PENDING` once it's finished → back to step 2 |
| 3 | A dataset is too big for the job's disk | `FAILED` | Someone decides (e.g. run it on the larger-disk fallback) |
| 4 | A download/upload keeps failing, or the job is killed | `FAILED` (by the job, or by the poller's stuck-row cleanup) | Read `error`, fix the cause, set `RETRY` → back to step 2 |
| any | It isn't our project | `IGNORED` (by hand) | Nothing more |
| after 5 | The project changed in BaseSpace (e.g. FASTQs regenerated) | stays `COMPLETE` | Set `RETRY` → back to step 2; unchanged files are skipped |

Whenever a row is `UNMATCHED` or `FAILED`, or has been `WAITING` for more than 24 hours, an
email alert goes out (see "Alerts"). The rest of
this document is the detail behind each step.

## Terms

| Term | Meaning here |
|---|---|
| **NGSR ID** | LIMS Sequencing Run registry ID, `NGSR` + digits (e.g. `NGSR001`). |
| **BaseSpace project** | Where BaseSpace puts the FASTQs from FASTQ generation (demultiplexing). What we transfer: one project at a time. |
| **Dataset** | A folder inside a project, usually one sample's FASTQs; reports are datasets too. |
| **FASTQ generation / BCL Convert** | Turning a run's BCL files into FASTQs (demultiplexing). In BaseSpace it's done by an app: **BCL Convert** (DRAGEN-based, v2 sample sheets) for NextSeq 1000/2000 and NovaSeq X, our instruments; the older **FASTQ Generation** app (v1 sheets) for MiSeq, NextSeq 500/550 and HiSeq. |
| **Requeue** | Running BCL Convert again on the same run, usually with a corrected sample sheet; the new datasets go into the same project. |
| **BaseSpace biosample** | BaseSpace's record for each sample ID. With BSMP IDs it has the same name as the LIMS Biosample; in the Dec 2026 test BaseSpace created one per BSMP ID at upload. |
| **App session** | BaseSpace's name for one analysis: an app (e.g. BCL Convert) run on some input (a run), producing datasets. Has an `ExecutionStatus` such as `Complete`. |
| **`bs`** | Illumina's BaseSpace command-line tool; it calls the same BaseSpace API our code would. |
| **Version (S3)** | S3 keeps every copy of a file; overwriting makes a new current version, the old one stays restorable. |

## What gets transferred

- **BaseSpace projects only:** every dataset in the project (FASTQs, plus reports and any other
  datasets). Run folders (BCLs, InterOp) are not transferred.
- **The NGSR ID comes from the project name**, read through the BaseSpace API. The name must
  **start with** the NGSR ID (uppercase `NGSR` + 3 or more digits), followed by the end of the
  name or a space, `_` or `-` and a description: `NGSR001`, `NGSR001 NEB P1 600c` and
  `NGSR001_rerun` all mean `NGSR001`. Starting with the ID (rather than containing it anywhere)
  means a name that merely mentions another run, like "Redo of NGSR001", isn't mis-filed.
  Details: "IDs and where they appear".
- **FASTQ files must be named with BSMP IDs.** The sample name in each FASTQ file name (the part
  before `_S<n>_`, which is the sample sheet's `Sample_ID`) must be a Biosample ID: uppercase
  `BSMP` + 3 or more digits. One exception: `Undetermined`, the file where BCL Convert puts reads
  whose barcodes matched no sample, is copied like the others. Datasets without FASTQs (BCL
  Convert reports and logs, an uploaded sample sheet) aren't checked.
- **Names are never fixed in S3.** If either rule fails, nothing is copied and the project is
  listed as `UNMATCHED` with the reason. A missing NGSR ID is filled in by hand in the status
  table; wrong FASTQ names are fixed in BaseSpace (correct the sample sheet and requeue BCL
  Convert). Then the transfer runs.
- **Datasets marked QC Failed are skipped, and recorded.** A dataset's QC status in BaseSpace is
  `Undefined`, `QcPassed` or `QcFailed` (the values the API accepts; checked Dec 2026). It
  becomes `QcFailed` in two ways (Illumina KB 7009):
  - **a requeue:** when FASTQ generation is re-run, Illumina adds the new FASTQs to the same
    project and marks the earlier ones QC Failed "so that only the results of the most recent
    requeue will be used". Seen for a BCL Convert requeue too (Dec 2026 test): BaseSpace marked
    all the old *sample* datasets QC Failed by itself, before the new ones appeared (not the old
    `Undetermined`, logs and reports; see the next rule);
  - **a person:** "Users can mark a data set, library, pool, or lane as QC Failed", e.g. a
    library the lab judged bad.

  The transfer copies only datasets that aren't `QcFailed`, so S3 holds the current,
  BSMP-named output. Nothing is dropped silently: every skipped dataset is listed in
  `transfer.json` (name, ID, reason), and the row's `skipped` column counts them. If the lab
  ever wants failed data archived too, it would go to a separate folder (not designed).
- **Only the newest BCL Convert analysis is copied.** Each dataset records the analysis (app
  session) that made it. If a project holds output from more than one BCL Convert analysis (a
  requeue), only the newest one's datasets are copied, plus any datasets BCL Convert didn't make
  (e.g. an uploaded sample sheet). The others are skipped and recorded the same way as QC Failed
  ones (reason "older BCL Convert analysis"). Seen in a requeue test (Dec 2026): BaseSpace marks
  the old *sample* datasets QC Failed, but not the old `Undetermined`, logs and reports, which
  keep the same names as the new ones. This rule assumes a project holds one run's output, which
  "one NGSR ID = one run" already means.

  A BCL Convert analysis is recognised by its app name **containing** "BCL Convert": a hand
  launch shows as "BCL Convert", and Run Planning calls the app "Illumina DRAGEN BCL Convert".
  The name an automatically started analysis gets hasn't been seen yet (see "To verify"). If it
  turns out to be something else, its datasets are treated as not made by BCL Convert, a requeue
  leaves two datasets with the same name (e.g. `Undetermined_from_NGSR001`), and the
  duplicate-name check stops the job before anything is copied.
- **Where the project name comes from:** the run's setup. In the Dec 2026 test (a
  `bs upload run`), the sheet's `[Cloud_Data] ProjectName` created the project when the upload
  finished. Cloud runs are set up in BaseSpace Run Planning, where the project is chosen; how the
  Samplesheet Generator's output feeds it is to be confirmed (`lims/README.md`). Without a
  project, Illumina uses the sheet's `RunName` (KB 6472; not tested).

## Where files land (key layout)

One folder per dataset, exactly as `bs download dataset` lays it out:

```
NGSR001/bs-project-<id>/<dataset name>/<files as in the dataset>
NGSR001/bs-project-<id>/<dataset name>/<dataset name>_<dataset id>.json   bs metadata (some punctuation dropped)
NGSR001/bs-project-<id>/_transfer/md5sums.txt                             checksum list
NGSR001/bs-project-<id>/_transfer/transfer.json                           transfer record
```

Example:

```
NGSR001/bs-project-401234567/BSMP001/BSMP001_S1_L001_R1_001.fastq.gz
NGSR001/bs-project-401234567/BSMP001/BSMP001_S1_L001_R2_001.fastq.gz
NGSR001/bs-project-401234567/BSMP001/BSMP001_ds.d0ce4d05….json
NGSR001/bs-project-401234567/Undetermined_from_NGSR001/Undetermined_S0_L001_R1_001.fastq.gz
NGSR001/bs-project-401234567/BCL Convert Reports/Demultiplex_Stats.csv
NGSR001/bs-project-401234567/ICA Logs (BCL_Convert_4-6-2-d23c4b 2026-12-10 01:48:50Z)/…
```

- **First segment: the NGSR ID**, the organisation's run ID, not a platform or vendor ID.
- **Second segment: `bs-project-<id>`**, BaseSpace's own project ID. Two different BaseSpace
  projects can never write to the same keys, even under the same NGSR ID. PacBio will use its
  own prefix (defined with that transfer).
- **Per-dataset folders** keep files exactly as `bs` downloads them, so the job needs no
  layout rules, and datasets can't overwrite each other (different datasets contain files with
  the same name, e.g. `SampleSheet.csv` in both `BCL Convert Reports/` and an uploaded sheet's
  dataset).
- **Folder names are BaseSpace's dataset names, unchanged:** samples are plain (`BSMP001`), but
  some BCL Convert log and report datasets have spaces and brackets
  (`ICA Logs (BCL_Convert_4-6-2-d23c4b 2026-12-10 01:48:50Z)`). S3 accepts them; they're left
  as they are so the job needs no renaming rules. (Names and counts in this document's examples
  come from a real BCL Convert requeue test, Dec 2026.)
- The **bs metadata JSON** records each dataset's app session, project and dates.
- The job stops before downloading if two of the datasets it would copy share a name (after
  setting aside skipped ones).
- **Next step (Nextflow):** the samplesheet (`sample,fastq_1,fastq_2`) uses full S3 paths, so the
  folder depth doesn't matter. It's built from `_transfer/md5sums.txt` (not by listing the
  folder, which can hold leftovers; see "Accepted trade-offs"), which lists every file:
  `sample` = the BSMP ID at the start of the FASTQ name, R1/R2 paired by file name, leaving out
  `Undetermined`.

## IDs and where they appear

The IDs come from the LIMS (`lims/README.md`: what they are and their format). This section is
how the transfer uses them.

| ID | Created by | How it gets into BaseSpace | Where it shows up in BaseSpace | In ngs-raw | In the transfer record |
|---|---|---|---|---|---|
| NGSR ID (`NGSR001`) | LIMS, when the run is registered | Set as the start of the project name in the run's setup (Run Planning or a sample sheet), by the Samplesheet Generator or an operator | Start of the project name (read via the API) | First folder: `NGSR001/` | `ngsr_id` in the status table and `transfer.json` |
| BSMP ID (`BSMP001`) | LIMS, when biosamples are registered | Sample ID (`Sample_ID`) in the run's setup | Start of each FASTQ file name (BCL Convert names FASTQs `<Sample_ID>_S<n>_…`); BaseSpace also names the biosample and the dataset after it | Dataset folder (`BSMP001/`) and the start of each FASTQ file name | File names in `md5sums.txt` |
| BaseSpace project ID (`401234567`) | BaseSpace | (BaseSpace's own number) | The project's ID | Second folder: `bs-project-401234567/` | `project_id` in the status table; `source.project_id` in `transfer.json` |

Both LIMS IDs are format-checked before anything is copied: the NGSR ID as below, and every
FASTQ's sample name must be a BSMP ID, apart from `Undetermined` ("What gets transferred").
Names are never fixed in S3.

### How the NGSR ID is checked

The NGSR ID becomes the first folder in S3, so it's checked at four points:

| Where | How | Catches |
|---|---|---|
| **Poller reads the project name** | The name must match uppercase `NGSR` + 3 or more digits at the very start, followed by the end of the name or a space, `_` or `-`. The matched part becomes the row's `ngsr_id`; anything else gives an `UNMATCHED` row. | No ID; lowercase (`ngsr001`); `NGSR001abc`; "Redo of NGSR001" |
| **`ngsr_id` typed in by hand** (`PENDING` rows) | Checked again when the poller claims the row; a bad value marks it `FAILED` with the reason | Typos like `NGSR1`, `NGRS001` |
| **Job, before writing** | Checks the row's `ngsr_id` against the same pattern, then builds the path `ngs-raw/<ngsr_id>/bs-project-<project_id>/` from it | A bad value in the table from any source |
| **IAM** | The job's role can only write keys matching `NGSR*/bs-*`, enforced by AWS | A bug writing anywhere else in the bucket |

Not checked yet: that the NGSR ID **exists in the LIMS** and is the **right run** (a well-formed
wrong number, `NGSR002` for `NGSR001`, gets through). Later: look it up in the LIMS, and since
each Biosample belongs to exactly one run, confirm the FASTQs' BSMP IDs all belong to that NGSR.

### Test data in BaseSpace

Three BaseSpace projects in the trial account (details: `notes/ngs-basespace-requeue-test.md`):

- **Illumina's demo project** (378853479, "NextSeq 2000: New England Biolabs NEBNext Immune
  Sequencing Kit on P1 600 cycles kit"): no NGSR ID in the name, and free-text FASTQ sample names
  (`Exp02-07-…`). Its FASTQs were uploaded sample by sample, not made by BCL Convert in this
  account, and the run is owned by Illumina, so it can't be requeued. In the target design it's
  `UNMATCHED` (no NGSR ID); with an NGSR ID filled in, the job stops at the BSMP name check.
  It's an example of a project that's set to `IGNORED`.
- **`NGSR002_requeue_test`** (531725311): our copy of the same run, uploaded as run NGSR002 with
  a BSMP sample sheet, demultiplexed by BCL Convert and then requeued with a corrected sheet. It
  follows the rules (NGSR ID, BSMP names, `Undetermined`, reports, an uploaded sheet, QC Failed
  and older-analysis datasets), so it's the realistic test input for the reworked transfer. It
  copies 38 GB, too much for a laptop run.
- **`NGSR003_e2e_small`** (531783252): two made-up samples (`BSMP001`, `BSMP002`, 1,000 reads
  each) and an uploaded `SampleSheet.csv`, about 230 KB. The quick end-to-end input for the job.
- The old poller on main still uses `lims/fixtures/basespace-trial.yaml` to map the demo
  project's names to fake IDs; it goes with the poller rework.

## How ngs-raw protects data

The standard raw-data setup from AWS's data-lake guidance (`live/prod/ngs-data`):

- **Versioning:** an overwrite or delete keeps the previous version, so it can be undone.
- **365-day undo window:** replaced or deleted versions are permanently removed after 365
  days (lifecycle rule).
- **Least privilege:** the transfer and poller roles cannot delete anything.
- **TLS only:** the bucket policy refuses unencrypted (non-HTTPS) requests. Access is granted
  on each IAM role, never in the bucket policy.
- Also: private, encrypted at rest (SSE-S3), Glacier Instant Retrieval after 90 days.

Accepted gaps: a person with admin access can overwrite or delete files (restorable for 365
days; nothing alerts on it) or permanently delete old versions. If the bucket ever
holds regulated data, add a backup in a separate account (AWS Backup or replication).

## Transfer status table

`ngs-transfers` (DynamoDB, in `live/prod/ngs-data/transfers.tf`). One row per project, shared with
PacBio. It answers "what's transferred, running or failed?" and is where people step in.

| Column | Example | Written by |
|---|---|---|
| `system` (partition key) | `basespace` | poller, or by hand |
| `project_id` (sort key) | `378853479` | poller, or by hand |
| `ngsr_id` | `NGSR001` (empty while `WAITING` or `UNMATCHED`) | poller (from the project name), or by hand |
| `project_name` | BaseSpace project name | poller |
| `status` | see below | everyone |
| `job_id` | Batch job ID | poller (at submit) and job (when it claims) |
| `files`, `bytes` | counts | job |
| `skipped` | number of datasets not copied (`QcFailed`, or from an older BCL Convert analysis) | job |
| `error` | short reason | job or poller |
| `updated_at` | timestamp | everyone |

```
new project ──► WAITING            (BaseSpace not finished; alert after 24 h)
                  │
                  │ BCL Convert Complete, name starts with NGSR
                  ▼
     WAITING or PENDING ──poller claims──► SUBMITTED ──job starts──► RUNNING ──► COMPLETE / FAILED
           ▲                                   ▲                                        │
           │                                   └─────────── RETRY (set by hand) ─────────┘
   ngsr_id filled in by hand
           │
       UNMATCHED ──by hand──► IGNORED      (finished, but names don't follow the rules)
```

| Status | Meaning | Set by |
|---|---|---|
| `WAITING` | Seen in BaseSpace, but BCL Convert hasn't finished (or failed, or never started). Checked every poll; alert if it lasts more than 24 hours | poller |
| `UNMATCHED` | Names don't follow the rules: the project name doesn't start with an NGSR ID, or FASTQs aren't named with BSMP IDs (reason in `error`) | poller or job |
| `IGNORED` | Not to be transferred (test upload, someone else's project); never revisited | by hand |
| `PENDING` | Ready to claim, with `ngsr_id` filled in by hand | by hand |
| `SUBMITTED` | Claimed; Batch job submitted | poller |
| `RUNNING` | Job is copying | job |
| `COMPLETE` | All datasets copied and the checksum list written | job |
| `FAILED` | Something went wrong; waits for someone to look at it | job or poller |
| `RETRY` | Run it again (uploads new or changed files; unchanged files are skipped) | by hand |

Rules:

1. **Claiming.** The poller moves a project to `SUBMITTED` with a conditional write: only if the
   row doesn't exist or is `WAITING`/`PENDING`/`RETRY`. DynamoDB guarantees only one claim
   succeeds, so a project is never submitted twice. `WAITING` and `UNMATCHED` rows are written
   the same way (only if there's no row, or it's still `WAITING`), so the poller never overwrites
   a manual edit.
2. **One job per project.** The job moves `SUBMITTED` → `RUNNING`, or continues a `RUNNING` row
   that carries its own job ID (a Batch retry of the same job). Any other job is refused.
3. **Failures wait for a person.** Once the job gives up, the row is `FAILED` until someone
   sets `RETRY`. (Automatic retries for infrastructure problems: see "Retries and failures".)
4. **Stuck rows.** Each poll checks Batch for `SUBMITTED`/`RUNNING` rows whose job has ended
   without updating the row (timeout, container killed) and marks them `FAILED`.

The table has point-in-time recovery (restore to any moment in the last 35 days) and deletion
protection. The poller reads the whole table each poll, which is fine for thousands of rows.

## The poller

A Lambda function run hourly by EventBridge Scheduler. It makes a few direct BaseSpace API
calls (list projects, list a project's datasets). Each poll:

1. **Clean up stuck rows** (rule 4 above).
2. **Find candidates:** BaseSpace projects created in the last 14 days with no row yet, plus
   rows that are `WAITING`, or set by hand to `PENDING` or `RETRY` (any age). Projects whose
   row is in any other status are left alone. The 14-day window keeps the first poll from
   sweeping up the account's whole history; older projects are added by hand as `PENDING` rows.
3. **Check the project is finished.** When a run reaches BaseSpace, BCL Convert
   (demultiplexing) fills the project with one dataset per sample, plus `Undetermined`, reports
   and logs. A BaseSpace project has no status of its own; BaseSpace records each analysis as an
   *app session* with a status (`Running`, then `Complete`). Copying while BCL Convert is still
   running would miss samples, so a project counts as finished when:
   - it has at least one dataset, and
   - every dataset's `UploadStatus` is `Completed`, and
   - every app session that created one of its datasets has `ExecutionStatus` `Complete`.

   One call lists the project's datasets, which shows which app sessions made them; the poller
   then asks each of those app sessions for its own status (usually 1–3 calls). That's the
   field watched going from `Running` to `Complete` in the test; the copy of the status inside
   the dataset listing was only seen after the analysis had finished.

   Seen in the requeue test (Dec 2026):
   - **The project exists before there's anything in it.** It's created, empty, the moment the
     run upload finishes (in the test, from the sheet's project name), long before BCL Convert
     runs. Hence
     "at least one dataset".
   - **Datasets appear before the analysis is done.** All of an analysis's datasets appeared
     within a few minutes, but 30 seconds to 6.5 minutes before the analysis was `Complete`.
     Seeing datasets isn't enough; the app session status says when it's done.
   - **Aborted analyses left no datasets.** A failed BCL Convert wasn't seen; it never reaches
     `Complete`, so the project never counts as finished.

   **Not finished:** a project with no row gets a `WAITING` row (its `updated_at` records when
   it started waiting); a `WAITING` row is left as it is. A row `WAITING` for more than 24 hours
   raises the "needs attention" alert ("Alerts"): BCL Convert failed or never started.
4. **Name check** (finished projects with no row, or a `WAITING` row): if the name starts with
   an NGSR ID, fill in `ngsr_id`, **claim** the project (rule 1) and **submit** a Batch job with
   its `system` and `project_id`; if not, set the row to `UNMATCHED`. `PENDING`/`RETRY` rows
   already have an `ngsr_id`, so they're claimed and submitted directly.

Every project the poller sees gets a row straight away, so the table shows everything, including
projects BaseSpace hasn't finished. `UNMATCHED` is only given to finished projects, which keeps
it to projects worth a look. Polling frequency only affects how soon new data is picked up;
duplicate jobs are prevented by the claim, not by timing.

## The transfer job

AWS Batch on Fargate (no servers to manage; nothing runs or is billed between jobs). A short
script around standard tools: `bs` (Illumina), `aws` (AWS CLI), `md5sum`. Input: the project's
`system` and `project_id`, e.g. `basespace` and `378853479`.

1. Read the project's row, check `ngsr_id` ("How the NGSR ID is checked"), and claim it as
   `RUNNING` (rule 2).
2. List the project's datasets and set aside (recording each in `transfer.json`) those whose
   `QcStatus` is `QcFailed` and those made by an older BCL Convert analysis than the newest one.
   List the remaining datasets' file names (one quick call per dataset). Before downloading
   anything:
   - **names:** every FASTQ's sample name must be a BSMP ID or `Undetermined`; if not, set the
     row to `UNMATCHED` with the reason (e.g. "FASTQ names aren't BSMP IDs: Exp02-07-…") and
     stop. The checks below set `FAILED`;
   - **something to copy:** at least one dataset is left;
   - **dataset names:** no two share a name (they'd share a folder), and none can't be a folder
     name (contains `/`, or is `_transfer`). After the step above duplicates shouldn't happen;
     if they do, something unexpected is in the project;
   - **finished:** every dataset is uploaded and its analysis `Complete` (a second check, for
     rows set to `PENDING` or `RETRY` by hand);
   - **size:** no dataset is larger than the job's disk allows (see "Size limit").
3. For each dataset, one at a time:
   1. `bs download dataset --id <id> --output /scratch/<dataset id>` (the ID, since names can
      contain odd characters)
   2. Check each file against the size BaseSpace lists for it (catches a cut-off or missing
      download); stop if any differs
   3. `md5sum` every file, appending to the project's checksum list
   4. `aws s3 sync /scratch/<dataset id> s3://…/NGSR001/bs-project-<id>/<dataset name>/ --size-only`
   5. delete `/scratch/<dataset id>`
4. Upload `_transfer/md5sums.txt` and `_transfer/transfer.json`.
5. Set the row to `COMPLETE` (with `files`, `bytes` and `skipped`), or `UNMATCHED` / `FAILED`
   with the reason.

Why one dataset at a time: because `bs` downloads to disk before upload, the datasets being
copied at once must fit on the job's disk (up to 200 GiB), and projects reach hundreds of GB and
sometimes a TB. The job copies one dataset at a time, the simplest option. Within a dataset, `bs`
and `aws s3 sync` already move files and parts in parallel. If that's too slow, the job can run
several datasets in parallel, up to what fits on the disk (see "Later improvements").

**Re-runs** (`RETRY`, or a Batch retry): each dataset is downloaded again; `sync --size-only`
uploads only files that are missing or whose size changed, so finished files aren't
re-uploaded. A re-run of a TB project therefore re-downloads it (time, not storage). A file
whose contents changed but kept the same size isn't re-uploaded; for regenerated `.fastq.gz`
files that is practically impossible.

### Size limit

A Fargate job's disk is 21–200 GiB, set in the job definition (AWS Batch API reference; the
ECS default is 20 GiB). The job gets 200 GiB (`job_disk_gib`), and accepts datasets up to
**190 GiB** (the disk minus room for the image and system). A larger dataset marks the row
`FAILED` ("dataset … is larger than the job's disk allows"). Cost: Fargate bills only disk above
the 20 GiB default, about $0.00011 per GB-hour in us-east-1 (x86 and ARM alike), so an extra
180 GiB for a 3-hour job is about $0.06 (Fargate pricing page, converted from its per-second
rate; Batch adds no charge of its own). Fallback if large datasets become common:
run the same script on **Batch with EC2 instances and a large EBS volume** (the pattern used in
the previous job), changing only the compute environment.

### Integrity checks

- **Download (BaseSpace → job):** HTTPS, plus the job's own size check (each downloaded file
  must match the size BaseSpace lists for it). `bs` has no checksum option and its logs
  show no verification, so it can't be assumed to verify contents. Optional extra for FASTQs:
  `gzip -t` checks each `.fastq.gz` file's built-in checksum.
- **Upload (job → S3):** the AWS CLI sends a CRC64NVME checksum on every upload by default and
  S3 rejects a mismatch (seen in CLI 2.42.5; AWS docs: CRC64NVME is the CLI v2 default).
- **Checksum list:** `md5sums.txt` in standard `md5sum` format, so anyone can verify a copy with
  `md5sum -c` (also what SRA and collaborators expect).

### Checksum list and transfer record

```
# _transfer/md5sums.txt (paths relative to the project folder)
3f2a…  BSMP001/BSMP001_S1_L001_R1_001.fastq.gz
9b41…  BSMP001/BSMP001_S1_L001_R2_001.fastq.gz
```

```json
// _transfer/transfer.json
{"ngsr_id": "NGSR001", "source": {"system": "basespace", "project_id": "401234567",
 "project_name": "NGSR001 ..."}, "job_id": "...", "started_at": "...", "completed_at": "...",
 "datasets": 39, "files": 179, "bytes": 38236193551, "bs_version": "1.7.1",
 "skipped": [{"dataset": "BSMP007", "dataset_id": "ds.9c1e…", "reason": "QcFailed"},
             {"dataset": "Undetermined_from_NGSR001", "dataset_id": "ds.7ae7…",
              "reason": "older BCL Convert analysis"}]}
```

## Retries and failures

| Problem | Handled by |
|---|---|
| A download drops | `bs` retries failed calls itself (always on in 1.7.1) |
| An upload or AWS API call fails transiently | AWS CLI default retries |
| The container never started properly (image pull, task start) | **Batch retries the job** (2 attempts, only for these reasons) |
| The container was stopped mid-run (AWS stopped the task, out of memory, timeout) | The row is left `RUNNING`; the poller marks it `FAILED` (rule 4) and a person sets `RETRY` |
| No capacity to run it yet | Not a failure: the job waits in the queue |
| The job gives up (bad credentials, dataset too large, a command keeps failing) | Row → `FAILED`; someone decides what to do |
| The job ended without updating its row | The poller marks it `FAILED` (rule 4) |

## Alerts

Projects that need a person (`UNMATCHED`, `FAILED`, or `WAITING` for more than 24 hours) only
get fixed if someone notices, so the design includes a minimal email alert, using standard AWS
pieces:

```
poller logs counts ──► CloudWatch metric filter ──► CloudWatch alarm ──► SNS topic ──► email
```

- At the end of every poll the poller logs how many rows are `UNMATCHED`, how many are
  `FAILED`, and how many have been `WAITING` for more than 24 hours (one log line). A
  CloudWatch *metric filter* turns that line into a number.
- **Alarm 1, "needs attention":** fires when any of those counts is above 0. It emails once
  when it goes into alarm, and again when everything is cleared; it doesn't repeat while
  something stays broken. A second project needing attention while the alarm is already on
  doesn't send another email; the table shows everything that's waiting.
- **Alarm 2, "poller broken":** fires when the poller Lambda reports errors, since nothing moves if
  the poller itself fails.
- Both alarms send to one SNS topic with an email subscription (the address is a Terraform
  variable; AWS emails a confirmation link that must be clicked once).

## Manual actions

The alert email points here. Edit rows in the DynamoDB console (Explore items) or with
`aws dynamodb update-item`.

| To... | Do this |
|---|---|
| See what's transferred / running / failed | Look at the table |
| Retry a failure, or redo a finished transfer (e.g. files regenerated in BaseSpace) | Set `status = RETRY` |
| `UNMATCHED`: project name lacks the NGSR ID | Fill in `ngsr_id` and set `status = PENDING` (renaming the project in BaseSpace doesn't help: the poller doesn't re-read `UNMATCHED` rows) |
| `UNMATCHED`: FASTQs not named with BSMP IDs | Requeue BCL Convert with a corrected sheet (only the run's owner can, KB 1321; use your own BaseSpace login, not the transfer's read-only token). 1. Correct the v2 sample sheet: `Sample_ID` = BSMP IDs, keep `[Cloud_Data] ProjectName` (in the test, the requeue's new FASTQs went to the project named there). 2. Upload it into the project, since the web form can only pick a file already in BaseSpace: `bs upload dataset -p <project id> -t common.files SampleSheet.csv`. 3. Launch BCL Convert on the run with that sheet: in the web UI (Run = the run, input Biosamples, Override Sample Sheet = the uploaded file), or `bs launch application -i <BCL Convert app id> -o "app-session-name:<name>" -o run_folder:<run id> -o sample_sheet:<file id>` (app ID 19017999 = BCL Convert 4.6.2000, Dec 2026). NextSeq 1000/2000 runs can't use Status → Requeue. BaseSpace marks the old sample datasets QC Failed itself. 4. Once BCL Convert is `Complete`, set `status = PENDING`. |
| `WAITING` for more than 24 hours | Look at the project's BCL Convert analysis in BaseSpace; fix the cause and requeue. Nothing to edit in the table: the poller picks it up once BCL Convert is `Complete`. If it will never be demultiplexed (e.g. a test upload), set `status = IGNORED` |
| A project that isn't ours to transfer | Set `status = IGNORED` |
| Transfer a project before the poller has seen it | Add a row: `system = basespace`, `project_id = <id>`, `ngsr_id = NGSR…`, `status = PENDING` |
| Undo an overwrite or delete in ngs-raw | Restore the previous version in S3 (within 365 days) |

## Permissions (IAM)

Each transfer stack owns its roles; grants live on roles, never in the bucket policy.

- **Job role:** write and read objects under `NGSR*/bs-*` in ngs-raw (no delete); list the
  bucket; update its own rows in `ngs-transfers` (BaseSpace rows only).
- **Execution role** (starts the container): pull the image, write logs, and read the BaseSpace
  token secret, which Batch passes to the container as `BASESPACE_ACCESS_TOKEN` (the variable
  `bs` reads).
- **Poller role:** read the token secret; read and write `ngs-transfers`; submit and look up
  Batch jobs. No access to ngs-raw objects.
- **BaseSpace token:** a dedicated read-only token (`READ GLOBAL`, `BROWSE GLOBAL`) in Secrets
  Manager. Terraform creates the secret without a value; a person loads the token.

## For the PacBio transfer

Reuse: the key layout (`NGSR…/<pacbio prefix>-<id>/…`), the bucket rules, the status table
(rows with `system = pacbio`), the checksum list and transfer record, the retry approach and the IAM
pattern. To decide in that work: what a PacBio project ID is, where its NGSR ID comes
from, and which tool downloads it (if from on-prem, IAM Roles Anywhere instead of Batch).

PacBio IDs: the Biosample ID would be set as SMRT Link's "Bio Sample Name", which lima writes to
the BAM read group `SM` tag (lima.how/faq/biosample.html). Whether PacBio output *file names*
carry it wasn't checked (lima's docs show barcode pairs like `bc1002--bc1054` in names); the
PacBio transfer has to settle this.

## Open items

### To verify

- **The automatically started analysis.** On a real run, check that BaseSpace starts BCL
  Convert by itself after upload, and what app name that analysis shows (it must contain "BCL
  Convert" for the newest-analysis rule). Illumina: auto-launch is driven by the sample sheet's
  `[Cloud_Settings]` (`Cloud_Workflow`, `BCLConvert_Pipeline`), normally written by Run Planning.
- **How a real run's project name and sample IDs are set.** Cloud runs are set up in BaseSpace
  Run Planning; confirm the format the Samplesheet Generator produces for it (previously a
  multi-column CSV with `Sample_ID`, `Project_ID`, `Index_i7`, `Index_i5`) and that the project
  name carries the NGSR ID.
- **Real AWS.** Nothing has been applied to a real account; Batch and ECR are checked only by
  Terraform validation (not in the LocalStack license used). Only real AWS can confirm the
  job's 200 GiB disk, the token handed to the container, and the start-up failure reasons
  Batch retries (AWS's documented examples for now).

### Accepted trade-offs

- **Rows for every project:** every new project in the BaseSpace account gets a row
  (`WAITING`, then claimed or `UNMATCHED`), including unrelated ones, until marked `IGNORED`.
  If the account fills with unrelated projects, log and alert instead of writing rows.
- **New datasets after `COMPLETE`** (e.g. BCL Convert requeued into the same project) aren't
  noticed automatically; someone sets `RETRY`. Files with the same names as before replace the
  old ones in S3 (the old versions stay restorable for 365 days). A sample the requeue dropped
  or renamed keeps its old folder in S3, because the job can't delete. So **`md5sums.txt` is
  the list of current files**; anything in the project folder that isn't on it is left over
  from an earlier copy.
- **A requeue started before the first copy:** while BCL Convert is being requeued, the project
  still looks finished with the old output for about 30 minutes (in the test: relaunched 01:48,
  nothing changed in the project until 02:19, when the old datasets were marked QC Failed). If
  the project has no row yet and a poll lands in that window, the old output is copied and the
  row becomes `COMPLETE` (or `UNMATCHED` if its names were wrong). Names-right-but-data-wrong,
  as in the test's first run, passes every check. Fix: after the requeue finishes, set `RETRY`;
  the newest-analysis rule then copies the new output.
- **`WAITING` alert noise:** a project that will never be finished (e.g. a test upload nobody
  demultiplexes) keeps the alert on until someone sets it to `IGNORED`.
- **Download contents aren't verified against a BaseSpace checksum** (`bs` offers none); size is
  checked, and the MD5 list records what was copied.
- **Admins can overwrite or delete files in ngs-raw** (restorable for 365 days; see "How ngs-raw
  protects data").

### Later improvements

- **Filling in `ngsr_id` from the LIMS.** Each Biosample links to exactly one Sequencing Run, so
  if FASTQ sample names are `BSMP` IDs, a LIMS lookup could work out the NGSR ID for an
  `UNMATCHED` project (all samples → one run), and catch typos in project names.
- **Automatic retry after a requeue.** An `UNMATCHED` project with wrong FASTQ names now needs a
  person to set `PENDING` once the requeue has finished. The poller could do it: when a newer
  BCL Convert analysis in an `UNMATCHED` project is `Complete`, retry the project.
- **Missing samples.** The transfer only checks the names of the FASTQs that exist; it can't
  tell that an expected sample has no FASTQ at all (e.g. zero reads). With a LIMS API, compare
  the BSMPs registered to the NGSR with the FASTQs present, and decide then whether a gap stops
  the transfer or is recorded in `transfer.json`.
- **Warn on a large `Undetermined`.** Record the share of FASTQ bytes in `Undetermined` in
  `transfer.json` and alert when it's large (e.g. over 50%), a sign of a wrong sample sheet.
  The test's first run (barcodes reversed) had 41 GB `Undetermined` and near-empty samples, and
  every transfer check passed.
- **Check downloads against BaseSpace's fingerprint.** Each file has an `ETag` (Illumina's S3
  multipart ETag). Main's old streaming code (`hashing.py`) recomputed and compared it; doing the
  same after `bs download` would turn the size check into a content check.
- **Parallel datasets.** If one dataset at a time proves too slow, copy several at once (as many as
  fit on the disk together, e.g. four when the largest is 40 GB), or download the next dataset
  while the current one uploads.
- **Detecting human overwrites/deletes** in ngs-raw (CloudTrail data events or an EventBridge
  rule on writes by anyone other than a transfer role).
