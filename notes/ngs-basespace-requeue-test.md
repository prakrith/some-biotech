# BaseSpace requeue test (Dec 2026)

Goal: see how a real BCL Convert analysis fills a BaseSpace project, and what a requeue (a
second BCL Convert with a corrected sample sheet) does to the first FASTQs. The design depends
on both: [ngs-raw-layout.md](ngs-raw-layout.md). Times are UTC.

## Why a re-uploaded copy of the run

The trial data (NextSeq 2000 run 250990772, project 378853479) was imported into a personal
account from Illumina's demo data. It's owned by Illumina ("CoreApps Production"), and only a
run's owner can requeue it (KB 1321). Its FASTQs were also uploaded as finished files ("BaseSpace
CLI" app sessions, one per sample), not made by an analysis in this account. So the run was
copied into a run we own:

1. `bs download run` of run 250990772: 8,538 files, 27.94 GB (all BCLs, `InterOp/`, `Config/`,
   `Recipe/`, `RunInfo.xml`, `RunParameters.xml`, completion markers, sample sheet). `bs` left
   out `Logs/` and `InstrumentAnalyticsLogs/` (4,269 files) by default.
2. `SampleSheet.csv` replaced with a BSMP version: `RunName` `NGSR002`, `Sample_ID`s
   `BSMP001`–`BSMP032`, `[Cloud_Data] ProjectName` `NGSR002_requeue_test`. Barcodes and
   `IndexOrientation,Forward` copied from the run folder's sheet. The `bs` metadata JSON removed.
3. `bs upload run -n NGSR002 -t NextSeq2000 <folder>`: 59 minutes. New run 337810476, owned by us.

## What happened

| When (UTC) | Event |
|---|---|
| 12-09 22:41:20 | Upload finished. Project `NGSR002_requeue_test` (531725311) was created from the sheet's `ProjectName`, empty, and 32 biosamples `BSMP001`–`BSMP032` were created and linked to it. |
| after upload | No BCL Convert launched. Run status "Needs Attention". |
| 12-10 01:08 | BCL Convert 4.6.2000 launched in the web UI with input "Samples"; aborted by us (wrong choice, the run has biosamples). |
| 01:10:40 | BCL Convert launched in the web UI with input "Biosamples", using the run's own sheet (984634687). BaseSpace hands the work to Illumina's cloud pipeline service ("Core") and tracks it. |
| 01:39:53–01:40:07 | 38 datasets appeared in the project. |
| 01:40:37 | Analysis `Complete`. Run status `Complete`, `LaneAndQcStatus` `QcPassed`. |
| 01:46 | Corrected sheet uploaded to the project (`bs upload dataset -t common.files`). |
| 01:47 | BCL Convert launched in the web UI with the corrected sheet; cancelled by us. |
| 01:48:50 | BCL Convert launched with `bs launch application` (984730747): `run_folder` 337810476, `sample_sheet` = the uploaded sheet's file ID. |

## What the first analysis showed

- Almost all reads went to `Undetermined` (41 GB); 31 BSMP datasets were empty. Cause: the
  run folder's sheet wasn't the one Illumina used. Illumina's demux (bcl-convert 4.0.3,
  2022-10-26; its `Reports/SampleSheet.csv` is in the trial project's "Fastq Report" dataset)
  used `IndexOrientation,Reverse` with Index2 reverse-complemented, and a different Index2 for
  sample 15. The unmatched barcodes in our run were exactly the sheet's barcodes as written
  (31 of 32 pairs), and sample 15's reads carry Illumina's Index2. The corrected sheet uses
  Illumina's orientation and barcodes (all 32 rows identical).
- Dataset names are the `Sample_ID`s (`BSMP001`); FASTQs are `BSMP001_S1_L001_R1_001.fastq.gz`.
- Datasets appeared 30–45 seconds before the analysis was `Complete`.
- All datasets' `QcStatus` stayed `Undefined`.
- Besides the 32 BSMP datasets, the analysis added:
  - `Undetermined_from_NGSR002`: FASTQs `Undetermined_S0_L001_R1_001.fastq.gz` and `_R2_`,
    the reads whose barcodes matched no sample. Both BCL Convert analyses in this test produced
    one; the trial project had none (its FASTQs were uploaded sample by sample). Its name isn't a BSMP ID, so the design's
    BSMP check now allows `Undetermined`.
  - Five datasets with no FASTQs: `BCL Convert Logs`, `BCL Convert Reports`,
    `BCL Convert Reports for NGSR002_requeue_test`, `ICA Logs (…)` and `Extra Files (…)`. The
    transfer copies them; the BSMP check only looks at FASTQ names.
- Using a corrected sheet also leaves a file in the project: the override only picks files
  already in BaseSpace, so the sheet was uploaded into the project and sits there as a dataset
  named `SampleSheet.csv` (no FASTQs, so copied like a report). Any project whose sample sheet
  was fixed this way will contain one.

## Not covered

- Whether a real instrument run set up for cloud analysis starts BCL Convert by itself after
  upload. A plain `bs upload run` with a v2 sheet didn't. Its `[Cloud_Settings]` lacked the keys
  Illumina says trigger automatic analysis (`Cloud_Workflow`, `BCLConvert_Pipeline`), which is
  the likely reason; not tested further.
- How the project is set for a real instrument run. Here it came from the sheet's
  `[Cloud_Data] ProjectName` on a `bs upload run`; cloud runs are set up in BaseSpace Run
  Planning instead.
- The web form's "Override Sample Sheet" only picks a file already in BaseSpace; there's no
  upload. `bs launch application` has no Biosamples/Samples option.

## Requeue result

Analysis 984730747 (launched 01:48:50, `Complete` 02:29:47), same run, corrected sheet:

| When (UTC) | Event |
|---|---|
| 02:19:05 | All 32 first-run BSMP datasets set to `QcFailed`, at the same moment, before any new dataset appeared. |
| 02:19:57–02:23:13 | 38 new datasets appeared (project now 77). |
| 02:29:47 | Analysis `Complete`, 6.5 minutes after the last dataset appeared. |

- The reads now land in the samples: 32 new BSMP datasets, 0.4–1.9 GB each (32.5 GB in total),
  and `Undetermined` dropped from 41 GB to 5.7 GB.
- The new datasets have the same names as the old ones: the project has two `BSMP001`, one
  `QcFailed` (first run) and one `Undefined` (requeue). New datasets' `QcStatus` is `Undefined`.
- Only the BSMP datasets were marked `QcFailed`. The first run's `Undetermined_from_NGSR002`,
  `BCL Convert Logs`, `BCL Convert Reports` and `BCL Convert Reports for NGSR002_requeue_test`
  stayed `Undefined`, so those four names now appear twice with nothing to tell the copies apart
  except their dataset ID and app session. `ICA Logs (…)` and `Extra Files (…)` include the
  launch time in their names, so they don't clash.
- Run status stayed `Complete`, `QcPassed`.
- The requeue was launched from the command line:
  `bs launch application -i 19017999 -o "app-session-name:<name>" -o run_folder:<run id>
  -o sample_sheet:<file id of the uploaded sheet>` (19017999 = BCL Convert 4.6.2000).
