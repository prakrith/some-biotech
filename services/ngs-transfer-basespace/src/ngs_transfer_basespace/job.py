"""Transfer job: copy one BaseSpace project into ngs-raw.

Design: notes/ngs-raw-layout.md ("The transfer job"). Runs in AWS Batch, one job per project.
Illumina's `bs` CLI downloads, `md5sum` records checksums and the AWS CLI uploads; boto3 is
used only for the status table and the two small `_transfer/` files.

    ngs-transfer-basespace --system basespace --project-id 531725311 [--dry-run [--ngsr-id ID]]

1. Claim the project's row in the status table: SUBMITTED -> RUNNING (rule 2).
2. List the project's datasets; set aside QC Failed ones and those from older BCL Convert
   analyses; check FASTQ names, dataset names, readiness and sizes before downloading anything.
3. Per dataset: bs download -> check every file's size -> md5sum -> aws s3 sync -> delete.
4. Write _transfer/md5sums.txt and _transfer/transfer.json.
5. Row -> COMPLETE (files, bytes, skipped), or UNMATCHED / FAILED with the reason.

--dry-run does step 2 only and prints what would be copied and skipped. It needs only the
BaseSpace token (no AWS access) and writes nothing.

Environment: BASESPACE_ACCESS_TOKEN and BASESPACE_API_SERVER (read by bs), NGS_RAW_BUCKET,
TRANSFERS_TABLE (default ngs-transfers), AWS_BATCH_JOB_ID (set by Batch), SCRATCH (default
/scratch), MAX_DATASET_GIB (default 190: the job's disk minus room for the image).

Exit codes: 0 done (row COMPLETE, or nothing to do in a dry run); 1 the row was set to
UNMATCHED or FAILED, or the row couldn't be claimed or updated. Batch retries only
infrastructure failures (batch.tf), never these.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import boto3
from botocore.exceptions import ClientError

from .ids import BIOSAMPLE_ID_RE, RUN_ID_RE, fastq_sample_name
from .logs import redact, setup_logging

log = logging.getLogger("ngs_transfer_basespace.job")

PROJECT_ID_RE = re.compile(r"^[0-9]+$")
UNDETERMINED = "Undetermined"
BCL_CONVERT = "BCL Convert"  # matched as a substring of the app name (design doc)
GIB = 1024**3


class Stop(Exception):
    """The job stops before or during copying; `status` is what the row becomes."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


# --- Choosing what to copy (pure functions; tested on a real project listing) ------------


@dataclass
class Selection:
    copy: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)  # {"dataset", "dataset_id", "reason"}


def _app_name(ds: dict) -> str:
    return ((ds.get("AppSession") or {}).get("Application") or {}).get("Name") or ""


def _is_bcl_convert(ds: dict) -> bool:
    return BCL_CONVERT in _app_name(ds)


def select_datasets(datasets: list[dict]) -> Selection:
    """Keep the newest BCL Convert analysis's datasets plus any BCL Convert didn't make;
    skip older BCL Convert analyses' datasets and anything marked QC Failed."""
    sessions = {
        (ds["AppSession"].get("DateCreated", ""), str(ds["AppSession"].get("Id")))
        for ds in datasets
        if _is_bcl_convert(ds)
    }
    newest = max(sessions)[1] if sessions else None
    sel = Selection()
    for ds in sorted(datasets, key=lambda d: (d.get("Name", ""), d.get("Id", ""))):
        reason = None
        if _is_bcl_convert(ds) and str(ds["AppSession"].get("Id")) != newest:
            reason = "older BCL Convert analysis"
        elif ds.get("QcStatus") == "QcFailed":
            reason = "QcFailed"
        if reason:
            sel.skipped.append({"dataset": ds["Name"], "dataset_id": ds["Id"], "reason": reason})
        else:
            sel.copy.append(ds)
    return sel


def check_datasets(datasets: list[dict], files: dict[str, list[dict]], max_bytes: int) -> None:
    """Raise Stop if the datasets to copy break a rule. `files` maps dataset ID -> its files."""
    if not datasets:
        raise Stop("FAILED", "no datasets to copy")
    bad = sorted(
        PurePosixPath(f["Path"]).name
        for ds in datasets
        for f in files[ds["Id"]]
        if f["Path"].endswith(".fastq.gz")
        and not _sample_name_ok(fastq_sample_name(PurePosixPath(f["Path"]).name))
    )
    if bad:
        more = f" (+{len(bad) - 3} more)" if len(bad) > 3 else ""
        raise Stop("UNMATCHED", f"FASTQ names aren't BSMP IDs: {', '.join(bad[:3])}{more}")
    names = [ds["Name"] for ds in datasets]
    for name in names:
        if names.count(name) > 1:
            raise Stop("FAILED", f"two datasets are named {name!r}")
        if "/" in name or name in ("", ".", "..", "_transfer"):
            raise Stop("FAILED", f"dataset name {name!r} can't be used as a folder name")
    for ds in datasets:
        session = ds.get("AppSession") or {}
        if ds.get("UploadStatus") != "Completed" or session.get("ExecutionStatus") != "Complete":
            raise Stop("FAILED", f"dataset {ds['Name']!r} isn't finished in BaseSpace")
        if ds.get("TotalSize", 0) > max_bytes:
            raise Stop(
                "FAILED",
                f"dataset {ds['Name']!r} ({ds['TotalSize'] / GIB:.0f} GiB) is larger than the "
                f"job's disk allows ({max_bytes / GIB:.0f} GiB)",
            )


def _sample_name_ok(sample: str | None) -> bool:
    return sample is not None and (sample == UNDETERMINED or bool(BIOSAMPLE_ID_RE.match(sample)))


# --- Tools: bs, md5sum and the AWS CLI ------------------------------------------------------


def run(cmd: list[str], cwd: Path | None = None) -> str:
    """Run a command; on failure raise with its (redacted) error output."""
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)  # noqa: S603 S607
    if p.returncode != 0:
        lines = (p.stderr or p.stdout).strip().splitlines()
        detail = redact(lines[-1] if lines else "no output")
        raise RuntimeError(f"{cmd[0]} {cmd[1]} failed (exit {p.returncode}): {detail}")
    return p.stdout


def as_list(value: dict | list) -> list[dict]:
    """bs prints a single object instead of a one-item list."""
    return [value] if isinstance(value, dict) else value


class BaseSpaceCli:
    def project_name(self, project_id: str) -> str:
        return json.loads(run(["bs", "get", "project", "--id", project_id, "-f", "json"]))["Name"]

    def datasets(self, project_id: str) -> list[dict]:
        out = run(["bs", "list", "datasets", "--project-id", project_id, "-f", "json"])
        return as_list(json.loads(out))

    def files(self, dataset_id: str) -> list[dict]:
        out = run(["bs", "dataset", "content", "--id", dataset_id, "-f", "json"])
        return as_list(json.loads(out))

    def download(self, dataset_id: str, out: Path) -> None:
        run(["bs", "download", "dataset", "--id", dataset_id, "--output", str(out),
             "--no-progress-bars"])

    def version(self) -> str:
        m = re.search(r"\d+\.\d+\.\d+", run(["bs", "--version"]))
        return m.group(0) if m else "unknown"


def md5sums(folder: Path) -> list[tuple[str, str]]:
    """(md5, path relative to folder) for every file under folder, via md5sum."""
    paths = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())
    out = run(["md5sum", "--", *paths], cwd=folder) if paths else ""
    # md5sum prefixes a line with "\\" when it had to escape the file name (rare).
    return [(line.lstrip("\\")[:32], line.lstrip("\\")[34:]) for line in out.splitlines()]


def s3_sync(folder: Path, bucket: str, prefix: str) -> None:
    run(["aws", "s3", "sync", str(folder), f"s3://{bucket}/{prefix}/", "--size-only",
         "--only-show-errors"])


# --- The status table ------------------------------------------------------------------------


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Row:
    """The project's row in ngs-transfers. Every write is conditional on this job owning it."""

    def __init__(self, table, system: str, project_id: str, job_id: str):
        self.table, self.job_id = table, job_id
        self.key = {"system": system, "project_id": project_id}

    def claim(self) -> dict:
        """SUBMITTED -> RUNNING, or continue our own RUNNING row (a Batch retry)."""
        try:
            r = self.table.update_item(
                Key=self.key,
                UpdateExpression="SET #s = :running, job_id = :me, updated_at = :t REMOVE #e",
                ConditionExpression="#s = :submitted OR (#s = :running AND job_id = :me)",
                ExpressionAttributeNames={"#s": "status", "#e": "error"},
                ExpressionAttributeValues={
                    ":running": "RUNNING", ":submitted": "SUBMITTED", ":me": self.job_id,
                    ":t": now(),
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise RuntimeError(
                    "row is not SUBMITTED (or RUNNING by this job); not claimed"
                ) from e
            raise
        return r["Attributes"]

    def finish(self, status: str, **fields) -> None:
        names = {"#s": "status", "#e": "error"}
        values = {":status": status, ":me": self.job_id, ":running": "RUNNING", ":t": now()}
        sets = ["#s = :status", "updated_at = :t"]
        for k, v in fields.items():
            names[f"#{k}"], values[f":{k}"] = k, v
            sets.append(f"#{k} = :{k}")
        expr = "SET " + ", ".join(sets) + ("" if "error" in fields else " REMOVE #e")
        if "error" in fields:
            del names["#e"]
        self.table.update_item(
            Key=self.key,
            UpdateExpression=expr,
            ConditionExpression="#s = :running AND job_id = :me",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )


# --- The job -------------------------------------------------------------------------------


@dataclass
class Plan:
    ngsr_id: str
    project_id: str
    project_name: str
    selection: Selection
    files: dict[str, list[dict]]

    @property
    def prefix(self) -> str:
        return f"{self.ngsr_id}/bs-project-{self.project_id}"


def make_plan(bs: BaseSpaceCli, ngsr_id: str, project_id: str, max_bytes: int) -> Plan:
    selection = select_datasets(bs.datasets(project_id))
    files = {ds["Id"]: bs.files(ds["Id"]) for ds in selection.copy}
    plan = Plan(ngsr_id, project_id, bs.project_name(project_id), selection, files)
    check_datasets(selection.copy, files, max_bytes)
    return plan


def copy_dataset(bs: BaseSpaceCli, ds: dict, files: list[dict], scratch: Path, bucket: str,
                 prefix: str) -> list[tuple[str, str]]:
    """Download, check, checksum and upload one dataset. Returns its md5sums lines."""
    local = scratch / ds["Id"]  # BaseSpace's name is used in S3 only
    shutil.rmtree(local, ignore_errors=True)
    try:
        bs.download(ds["Id"], local)
        for f in files:  # every file BaseSpace lists, at its size (catches cut-off downloads)
            p = local / f["Path"]
            size = p.stat().st_size if p.is_file() else None
            if size != f["Size"]:
                raise RuntimeError(
                    f"{ds['Name']}/{f['Path']}: downloaded {size} bytes, "
                    f"BaseSpace lists {f['Size']}"
                )
        sums = [(md5, f"{ds['Name']}/{path}") for md5, path in md5sums(local)]
        s3_sync(local, bucket, f"{prefix}/{ds['Name']}")
        return sums
    finally:
        shutil.rmtree(local, ignore_errors=True)


def transfer(plan: Plan, bs: BaseSpaceCli, s3, bucket: str, scratch: Path, job_id: str,
             started_at: str) -> dict:
    sums: list[tuple[str, str]] = []
    for ds in plan.selection.copy:
        log.info("copying dataset", extra={"dataset": ds["Name"], "dataset_id": ds["Id"]})
        sums += copy_dataset(bs, ds, plan.files[ds["Id"]], scratch, bucket, plan.prefix)
    files = [f for ds in plan.selection.copy for f in plan.files[ds["Id"]]]
    record = {
        "ngsr_id": plan.ngsr_id,
        "source": {"system": "basespace", "project_id": plan.project_id,
                   "project_name": plan.project_name},
        "job_id": job_id,
        "started_at": started_at,
        "completed_at": now(),
        "datasets": len(plan.selection.copy),
        "files": len(files),  # BaseSpace's files; md5sums.txt also lists bs's metadata JSONs
        "bytes": sum(f["Size"] for f in files),
        "bs_version": bs.version(),
        "skipped": plan.selection.skipped,
    }
    body = "".join(f"{md5}  {path}\n" for md5, path in sums)
    s3.put_object(Bucket=bucket, Key=f"{plan.prefix}/_transfer/md5sums.txt", Body=body.encode())
    s3.put_object(Bucket=bucket, Key=f"{plan.prefix}/_transfer/transfer.json",
                  Body=json.dumps(record, indent=1).encode())
    return record


def print_dry_run(plan: Plan) -> None:
    print(f"would copy {len(plan.selection.copy)} datasets to {plan.prefix}/")
    for ds in plan.selection.copy:
        n = len(plan.files[ds["Id"]])
        print(f"  copy  {ds['Name']}/  ({n} files, {ds.get('TotalSize', 0):,} bytes)")
    for s in plan.selection.skipped:
        print(f"  skip  {s['dataset']} ({s['dataset_id']}): {s['reason']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ngs-transfer-basespace", description=__doc__.splitlines()[0])
    ap.add_argument("--system", required=True, choices=["basespace"])
    ap.add_argument("--project-id", required=True)
    ap.add_argument("--dry-run", action="store_true", help="print the plan; write nothing")
    ap.add_argument("--ngsr-id", default="<ngsr_id>", help="dry run only: shown in the paths")
    args = ap.parse_args(argv)
    setup_logging()
    if not PROJECT_ID_RE.match(args.project_id):
        log.error("project ID must be a BaseSpace project number", extra={"id": args.project_id})
        return 1
    max_bytes = int(os.environ.get("MAX_DATASET_GIB", "190")) * GIB
    bs = BaseSpaceCli()

    if args.dry_run:
        try:
            print_dry_run(make_plan(bs, args.ngsr_id, args.project_id, max_bytes))
        except Stop as e:
            print(f"would stop: row -> {e.status}: {e.reason}")
        return 0

    job_id = os.environ.get("AWS_BATCH_JOB_ID", "local")
    table = boto3.resource("dynamodb").Table(os.environ.get("TRANSFERS_TABLE", "ngs-transfers"))
    row = Row(table, args.system, args.project_id, job_id)
    try:
        item = row.claim()
    except Exception as e:
        log.error("could not claim the row", extra={"error": redact(e)})
        return 1  # the row is someone else's (or unreachable): leave it alone
    started_at = now()
    log.info("claimed", extra={"project_id": args.project_id, "job_id": job_id})

    try:
        ngsr_id = str(item.get("ngsr_id", ""))
        if not RUN_ID_RE.match(ngsr_id):
            raise Stop("FAILED", f"ngsr_id {ngsr_id!r} is not an NGSR ID (NGSR + 3 or more digits)")
        plan = make_plan(bs, ngsr_id, args.project_id, max_bytes)
        scratch = Path(os.environ.get("SCRATCH", "/scratch"))
        scratch.mkdir(parents=True, exist_ok=True)
        record = transfer(plan, bs, boto3.client("s3"), os.environ["NGS_RAW_BUCKET"], scratch,
                          job_id, started_at)
    except Stop as e:
        log.warning("stopped", extra={"status": e.status, "reason": e.reason})
        _finish(row, e.status, error=e.reason[:500])
        return 1
    except Exception as e:
        log.exception("transfer failed")
        _finish(row, "FAILED", error=redact(e)[:500])
        return 1
    log.info("complete", extra={k: record[k] for k in ("datasets", "files", "bytes")})
    ok = _finish(row, "COMPLETE", files=record["files"], bytes=record["bytes"],
                 skipped=len(record["skipped"]))
    return 0 if ok else 1


def _finish(row: Row, status: str, **fields) -> bool:
    try:
        row.finish(status, **fields)
        return True
    except Exception as e:  # the poller's stuck-row cleanup marks it FAILED (rule 4)
        log.error("could not update the row", extra={"status": status, "error": redact(e)})
        return False
