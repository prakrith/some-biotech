# LIMS model (conceptual)

The LIMS entities and IDs that other systems depend on. There's no LIMS in this repo. These
files describe what a Benchling-style registry would hold, so transfers and pipelines can be
built against a stable contract. Only entities something here uses are defined. Field types
are descriptive (text, dropdown, date, entity link), not an export of a Benchling schema.

```
schemas/   entity schemas (registry prefix, fields, entity links)
fixtures/  fake registry records for tests and the BaseSpace trial data
```

## Entities

| Entity | Registry ID | Schema |
|---|---|---|
| Sequencing Run | `NGSR` + number, e.g. `NGSR001` | `schemas/sequencing_run.yaml` |
| Biosample | `BSMP` + number, e.g. `BSMP001` | `schemas/biosample.yaml` |

- Each Biosample links to exactly one Sequencing Run (single-select on the Biosample).
  Sequencing a library again is a new Biosample with the same experimental sample.
- Benchling assigns the number at registration: 3 digits up to 999, then `NGSR1000` and so on.
  Validation accepts 3 or more digits (`^NGSR[0-9]{3,}$`). Plain lexical listings (S3, `ls`)
  sort `NGSR1000` before `NGSR101`.

## ID contract

Where each ID appears, and who puts it there.

| ID | Created by | How it reaches the source system | Source system | ngs-raw | Transfer record |
|---|---|---|---|---|---|
| `NGSR###` | LIMS, when the run is registered | Operator (or the Samplesheet Generator) puts it at the **start of the BaseSpace project name** | start of the BaseSpace project name, read via the API | first key segment | `ngsr_id` (`transfer.json`, status table) |
| `BSMP###` | LIMS, when biosamples are registered | Illumina: sample sheet `Sample_ID`; PacBio: Bio Sample Name | Illumina: FASTQ file name prefix; PacBio: BAM read group `SM` tag | Illumina: start of each FASTQ file name | file names in `md5sums.txt` |
| BaseSpace project ID | BaseSpace | | | `bs-project-<id>` | `transfer.json` `source.project_id` |
| PacBio project ID | SMRT Link | | | defined with the PacBio transfer | `transfer.json` |

The transfer checks the **format** of both IDs before copying (uppercase `NGSR`/`BSMP` + 3 or
more digits; NGSR at the start of the project name, BSMP as each FASTQ's sample name). Names that
fail are never fixed in S3: a missing NGSR ID is filled in by hand in the status table, and wrong
FASTQ names are fixed in BaseSpace (correct the sample sheet and requeue FASTQ generation with the BCL Convert app). Checking that the IDs exist in the LIMS, and that a run's BSMPs belong
to that NGSR, needs a LIMS API (later).

Sources: BaseSpace links FASTQ datasets to biosamples named by `Sample_ID` (Illumina, see
`notes/ngs-basespace-transfer.md`); bcl-convert names FASTQs `<Sample_ID>_S<n>_...`; lima
writes the Bio Sample name to the read group `SM` tag (lima.how/faq/biosample.html). Whether
PacBio output *file names* carry the Bio Sample name wasn't checked: lima's docs show barcode
pairs (`bc1002--bc1054`), not file names. The PacBio transfer has to settle this.

The Samplesheet Generator workflow should produce sample sheets (and project names) with these
IDs from the LIMS, so operators don't type them.

## Trial data

The BaseSpace trial data doesn't follow the contract: the project is named "NextSeq 2000: New
England Biolabs NEBNext Immune Sequencing Kit on P1 600 cycles kit" (no NGSR ID) and sample
names are free text. In the target design it shows up as `UNMATCHED` in the status table and
is queued by hand with a `PENDING` row (`notes/ngs-raw-layout.md`, "Manual actions"). The code currently on
main uses `fixtures/basespace-trial.yaml` as an override instead; that goes when the transfer
is reworked.
