# LIMS model (conceptual)

The LIMS entities and IDs that other systems depend on. There's no LIMS in this repo. These
files describe what a Benchling-style registry would hold, so transfers and pipelines can be
built against a stable contract. Only entities something here uses are defined.

```
schemas/   entity schemas (Benchling-style: registry prefix, fields, entity links)
fixtures/  fake registry records for tests and the BaseSpace trial data
```

## Entities

| Entity | Registry ID | Schema |
|---|---|---|
| Sequencing Run | `NGSR` + 3 or more digits, e.g. `NGSR001` | `schemas/sequencing_run.yaml` |
| Biosample | `BSMP` + 3 or more digits, e.g. `BSMP001` | `schemas/biosample.yaml` |

A Sequencing Run links to the Biosamples it sequenced. A Biosample can be on many runs.

IDs are zero-padded to 3 digits, but validation accepts more (`^NGSR\d{3,}$`). BSMP will pass
999 quickly (one NextSeq run here has 90+ samples). I'm not sure whether Benchling widens the
padding or just appends digits; check before relying on lexical sort order.

## ID contract

Where each ID appears, and who puts it there.

| ID | Created by | Sample sheet | Source system | ngs-raw key | Manifest |
|---|---|---|---|---|---|
| `NGSR###` | LIMS, when the run is registered | `[Header] RunName` (operator) | BaseSpace run name | first segment | `run_id` |
| `BSMP###` | LIMS, when biosamples are registered | `Sample_ID` (operator) | BaseSpace biosample name, FASTQ file prefix | FASTQ file name | `biosamples` keys |
| BaseSpace run / project ID | BaseSpace | | | `bs-run-<id>`, `bs-project-<id>` | `source.id` |
| PacBio project ID | SMRT Link | | | (PacBio session to define) | `source.id` |

The Samplesheet Generator workflow should produce sample sheets with these IDs from the LIMS,
so operators don't type them.

## Trial data

The BaseSpace trial run doesn't follow the contract (`RunName` is `NEB_NS2K_P1_600c_1`, and
`Sample_ID`s are free text). `fixtures/basespace-trial.yaml` assigns fake NGSR/BSMP IDs so the
transfer can be tested; the transfer takes it as an override.
