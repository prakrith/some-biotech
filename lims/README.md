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

| ID | Created by | Sample sheet / run setup | Source system | ngs-raw | Manifest |
|---|---|---|---|---|---|
| `NGSR###` | LIMS, when the run is registered | Illumina: `[Header] RunName` | the run's `SampleSheet.csv` in BaseSpace | first key segment | `run_id` |
| `BSMP###` | LIMS, when biosamples are registered | Illumina: `Sample_ID`; PacBio: Bio Sample Name | Illumina: BaseSpace biosample and FASTQ file name prefix; PacBio: BAM read group `SM` tag | Illumina: FASTQ file name | `biosamples` keys |
| BaseSpace run / project ID | BaseSpace | | | `bs-run-<id>`, `bs-project-<id>` | `source.id` |
| PacBio project ID | SMRT Link | | | defined with the PacBio transfer | `source.id` |

Sources: BaseSpace links FASTQ datasets to biosamples named by `Sample_ID` (Illumina, see
`notes/ngs-basespace-transfer.md`); bcl-convert names FASTQs `<Sample_ID>_S<n>_...`; lima
writes the Bio Sample name to the read group `SM` tag (lima.how/faq/biosample.html). Whether
PacBio output *file names* carry the Bio Sample name wasn't checked: lima's docs show barcode
pairs (`bc1002--bc1054`), not file names. The PacBio transfer has to settle this.

The Samplesheet Generator workflow should produce sample sheets with these IDs from the LIMS,
so operators don't type them.

## Trial data

The BaseSpace trial run doesn't follow the contract (`RunName` is `NEB_NS2K_P1_600c_1`, and
`Sample_ID`s are free text). `fixtures/basespace-trial.yaml` assigns fake NGSR/BSMP IDs so the
transfer can be tested; the transfer takes it as an override.
