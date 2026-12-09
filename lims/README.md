# LIMS model (conceptual)

The LIMS entities and IDs that other systems depend on. There's no LIMS in this repo. These
files describe what a Benchling-style registry would hold, so transfers and pipelines can be
built against a stable contract. Only entities something here uses are defined. Field types
are descriptive (text, dropdown, date, entity link), not an export of a Benchling schema.

```
schemas/   entity schemas (registry prefix, fields, entity links)
fixtures/  basespace-trial.yaml: used only by the current transfer code; goes when the
           transfer is reworked (notes/ngs-raw-layout.md)
```

## Entities

| Entity | Registry ID | Schema |
|---|---|---|
| Sequencing Run | `NGSR` + number, e.g. `NGSR001` | `schemas/sequencing_run.yaml` |
| Biosample | `BSMP` + number, e.g. `BSMP001` | `schemas/biosample.yaml` |

- Each Biosample links to exactly one Sequencing Run (single-select on the Biosample).
  Sequencing a library again is a new Biosample with the same experimental sample.
- Each Biosample links to the experimental sample it came from (e.g. a Biopanning Sample or DMS
  Sample), one link for every experiment type.

## ID format

- Uppercase prefix followed by 3 or more digits: `^NGSR[0-9]{3,}$`, `^BSMP[0-9]{3,}$`.
- Benchling assigns the number at registration: 3 digits up to 999, then `NGSR1000` and so on.
  Plain lexical listings (S3, `ls`) sort `NGSR1000` before `NGSR101`.

## How the IDs leave the LIMS

The Samplesheet Generator workflow should produce sample sheets (and BaseSpace project names)
with these IDs from the LIMS, so operators don't type them: the NGSR ID at the start of the
project name, each Biosample ID as the sample sheet's `Sample_ID`.

How the BaseSpace transfer reads and checks these IDs, and where they end up in S3:
`notes/ngs-raw-layout.md` ("IDs and where they appear").
