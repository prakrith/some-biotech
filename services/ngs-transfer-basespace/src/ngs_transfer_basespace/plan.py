"""Map a BaseSpace run or project to ngs-raw keys (notes/ngs-raw-layout.md).

    <NGSR id>/bs-run-<id>/<path in run>                 (Data/ only with include_bcl)
    <NGSR id>/bs-project-<id>/<fastq file>              biosample FASTQ datasets, flat
    <NGSR id>/bs-project-<id>/<dataset name>/<path>     any other dataset
    <NGSR id>/bs-<unit>-<id>/_transfer/manifest.json    written last
"""

from __future__ import annotations

import csv
import io
import posixpath
from collections import Counter
from dataclasses import dataclass, field

from .basespace import BaseSpace, SourceFile
from .errors import PermanentError
from .ids import Overrides, fastq_sample_name, require_run_id

MANIFEST_DIR = "_transfer"
BCL_PREFIX = "Data/"


def unit_prefix(run_id: str, unit: str, source_id: str) -> str:
    """<NGSR>/bs-<run|project>-<id>"""
    return f"{run_id}/bs-{unit}-{source_id}"


def manifest_key(prefix: str) -> str:
    return f"{prefix}/{MANIFEST_DIR}/manifest.json"


@dataclass(frozen=True)
class FileTask:
    source: SourceFile
    key: str
    biosample: str | None = None


@dataclass
class Plan:
    run_id: str
    unit: str  # "run" | "project"
    source_id: str
    source_name: str
    prefix: str  # <NGSR>/bs-<unit>-<id>
    tasks: list[FileTask] = field(default_factory=list)
    excluded: int = 0  # files skipped by options (BCLs)

    @property
    def manifest_key(self) -> str:
        return manifest_key(self.prefix)

    def biosamples(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for t in self.tasks:
            if t.biosample:
                out.setdefault(t.biosample, []).append(t.key.removeprefix(self.prefix + "/"))
        return {k: sorted(v) for k, v in sorted(out.items())}


def safe_relpath(path: str) -> str:
    """Reject paths that would escape the source-unit folder or hit reserved names."""
    norm = posixpath.normpath(path)
    if (
        not path
        or path.startswith("/")
        or norm != path
        or norm.startswith("../")
        or norm == ".."
        or norm.split("/")[0] == MANIFEST_DIR
    ):
        raise PermanentError(f"unsafe or reserved source path: {path!r}")
    return norm


def _check_unique(tasks: list[FileTask]) -> None:
    dupes = [k for k, n in Counter(t.key for t in tasks).items() if n > 1]
    if dupes:
        raise PermanentError(f"{len(dupes)} source files map to the same key, e.g. {dupes[0]!r}")


@dataclass
class SampleSheet:
    run_name: str | None
    samples: list[str]  # unique Sample_IDs, in order
    projects: dict[str, str]  # Sample_ID -> BaseSpace project name (may be empty)


# Sections holding one row per sample: v2 BCL Convert / cloud, v1 [Data].
_SAMPLE_SECTIONS = {"bclconvert_data", "cloud_data", "data"}
_PROJECT_COLUMNS = ("projectname", "sample_project")


def parse_samplesheet(text: str) -> SampleSheet:
    """Run name, samples and sample -> project from a v1 or v2 Illumina sample sheet.

    v2: [Header] RunName, [BCLConvert_Data] Sample_ID, [Cloud_Data] Sample_ID,ProjectName.
    v1: [Header] Experiment Name, [Data] Sample_ID,...,Sample_Project.
    """
    run_name = None
    samples: dict[str, None] = {}
    projects: dict[str, str] = {}
    section, header = None, None
    for row in csv.reader(io.StringIO(text)):
        cells = [c.strip() for c in row]
        if not any(cells):
            continue
        first = cells[0]
        if first.startswith("[") and first.endswith("]"):
            section, header = first[1:-1].lower(), None
            continue
        if section == "header" and first.lower() in ("runname", "experiment name"):
            run_name = (cells[1] if len(cells) > 1 else "") or None
        elif section in _SAMPLE_SECTIONS:
            if header is None:
                header = [c.lower() for c in cells]
                continue
            rec = dict(zip(header, cells, strict=False))
            sid = rec.get("sample_id")
            if not sid:
                continue
            samples[sid] = None
            project = next((rec[c] for c in _PROJECT_COLUMNS if rec.get(c)), None)
            if project:
                projects[sid] = project
    return SampleSheet(run_name, list(samples), projects)


def parse_samplesheet_run_name(text: str) -> str | None:
    return parse_samplesheet(text).run_name


# Run statuses that mean files may still be arriving (BaseSpace API reference, runs).
RUN_NOT_READY = {"running", "paused", "uploading"}


def _unset(date: str | None) -> bool:
    return not date or date.startswith("0001-01-01")


def check_run_ready(meta: dict) -> None:
    """The manifest means "complete", so only transfer runs BaseSpace has finished receiving."""
    rid = meta.get("Id")
    if meta.get("IsArchived") or meta.get("IsFileDataDeleted"):
        raise PermanentError(f"run {rid}: file data is archived or deleted in BaseSpace")
    status = str(meta.get("Status", "")).replace(" ", "").lower()
    if status in RUN_NOT_READY or _unset(meta.get("DateUploadCompleted")):
        raise PermanentError(
            f"run {rid} hasn't finished uploading (status {meta.get('Status')!r}); "
            "submit again once BaseSpace shows the upload complete"
        )


def check_dataset_ready(ds: dict) -> None:
    if ds.get("IsFileDataDeleted") or ds.get("IsArchived"):
        raise PermanentError(f"dataset {ds.get('Name')!r}: file data is archived or deleted")
    if ds.get("UploadStatus") != "Completed":
        raise PermanentError(
            f"dataset {ds.get('Name')!r} upload status is {ds.get('UploadStatus')!r}, "
            "not Completed; submit again once FASTQ generation has finished"
        )


def plan_run(
    bs: BaseSpace,
    source_id: str,
    run_id: str,
    overrides: Overrides,
    include_bcl: bool,
    read_text,  # (SourceFile) -> str, used to read SampleSheet.csv
) -> Plan:
    require_run_id(run_id)
    meta = bs.run(source_id)
    check_run_ready(meta)
    files = list(bs.run_files(source_id))

    expected = overrides.run_by_basespace_run.get(source_id)
    if expected is None:
        sheet = next((f for f in files if f.path == "SampleSheet.csv"), None)
        if sheet is None:
            raise PermanentError(f"run {source_id} has no SampleSheet.csv to read the NGSR ID from")
        expected = parse_samplesheet_run_name(read_text(sheet))
    if expected != run_id:
        raise PermanentError(
            f"run {source_id} belongs to {expected!r} (sample sheet RunName / override), "
            f"not {run_id!r}"
        )

    prefix = unit_prefix(run_id, "run", source_id)
    plan = Plan(run_id, "run", source_id, meta.get("Name", ""), prefix)
    for f in files:
        rel = safe_relpath(f.path)
        if rel.startswith(BCL_PREFIX) and not include_bcl:
            plan.excluded += 1
            continue
        plan.tasks.append(FileTask(f, f"{plan.prefix}/{rel}"))
    _check_unique(plan.tasks)
    return plan


def plan_project(bs: BaseSpace, source_id: str, run_id: str, overrides: Overrides) -> Plan:
    require_run_id(run_id)
    expected = overrides.run_by_basespace_project.get(source_id)
    if expected is not None and expected != run_id:
        raise PermanentError(f"project {source_id} belongs to {expected!r}, not {run_id!r}")

    meta = bs.project(source_id)
    prefix = unit_prefix(run_id, "project", source_id)
    plan = Plan(run_id, "project", source_id, meta.get("Name", ""), prefix)
    datasets = list(bs.project_datasets(source_id))
    for ds in datasets:  # check all before listing any files
        check_dataset_ready(ds)
    for ds in datasets:
        files = list(bs.dataset_files(ds["Id"]))
        samples = {fastq_sample_name(posixpath.basename(f.path)) for f in files}
        is_biosample = bool(files) and None not in samples and len(samples) == 1
        for f in files:
            rel = safe_relpath(f.path)
            if is_biosample:
                sample = fastq_sample_name(posixpath.basename(rel))
                bsmp = overrides.biosample_for(sample)
                plan.tasks.append(FileTask(f, f"{plan.prefix}/{posixpath.basename(rel)}", bsmp))
            else:
                folder = safe_relpath(ds["Name"].replace("/", "_"))
                plan.tasks.append(FileTask(f, f"{plan.prefix}/{folder}/{rel}"))
    _check_unique(plan.tasks)
    return plan
