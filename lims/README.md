# LIMS model (conceptual)

The LIMS entities and IDs that other systems depend on. There's no LIMS in this repo. These
files describe what a Benchling-style registry would hold, so transfers and pipelines can be
built against a stable contract. Only entities something here uses are defined. Field types
are descriptive (text, dropdown, date, entity link), not an export of a Benchling schema.

```
schemas/   entity schemas (registry prefix, fields, entity links)
fixtures/  basespace-trial.yaml: used only by the old poller; goes with the poller rework
           (notes/ngs-raw-layout.md)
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

The Samplesheet Generator workflow should put these IDs into the run setup from the LIMS, so
operators don't type them: each Biosample ID as the sample's ID (`Sample_ID`), and a BaseSpace
project name starting with the NGSR ID. For cloud runs that setup is BaseSpace Run Planning.
Previously the generator produced a single multi-column CSV with at least `Sample_ID`,
`Project_ID`, `Index_i7` and `Index_i5` (not the `SampleSheet.csv` format); which tool it was
imported into is to be confirmed. The transfer only relies on the result in BaseSpace: the
project name and the FASTQ names.

How the BaseSpace transfer reads and checks these IDs, and where they end up in S3:
`notes/ngs-raw-layout.md` ("IDs and where they appear").
