"""Phase-2 trigger (Lambda, on an EventBridge Scheduler schedule).

Finds BaseSpace runs and projects that are ready to copy and submits one Batch transfer job
per source unit. Safe to run repeatedly: a unit is skipped if its manifest exists or Batch
still lists a job with its (deterministic) name in any state, including FAILED (a person
resubmits those after fixing the cause).

    run unit      ready when BaseSpace has finished receiving the run
    project unit  ready when every dataset is Completed and every sample the sheet assigns to
                  the project has a FASTQ in it (FASTQ generation finished)

The NGSR ID comes from the sample sheet ([Header] RunName); projects from [Cloud_Data]
ProjectName, matched to BaseSpace projects by exact name. An override file (trial data)
supplies both instead.

Environment: NGS_RAW_BUCKET, BASESPACE_SECRET_ID, BASESPACE_API_SERVER, JOB_QUEUE,
JOB_DEFINITION, LOOKBACK_DAYS (14), OVERRIDES (path in the package, optional; the job gets
the same path under /app), DRY_RUN ("true": log what would be submitted, call no Batch APIs).

Imports nothing that needs awscrt, so the Lambda package stays small.
"""

from __future__ import annotations

import logging
import os
import posixpath
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import boto3
import requests
from botocore.config import Config
from botocore.exceptions import ClientError

from .basespace import BaseSpace, SourceFile
from .errors import PermanentError
from .ids import RUN_ID_RE, Overrides, fastq_sample_name
from .logs import redact, setup_logging
from .plan import (
    SampleSheet,
    check_dataset_ready,
    check_run_ready,
    manifest_key,
    parse_samplesheet,
    unit_prefix,
)

log = logging.getLogger(__name__)

@dataclass(frozen=True)
class Job:
    run_id: str
    unit: str
    source_id: str

    @property
    def name(self) -> str:
        return f"{self.run_id}-bs-{self.unit}-{self.source_id}"


@dataclass
class Result:
    submitted: list[str] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)
    errors: int = 0

    def as_dict(self) -> dict:
        return {"submitted": self.submitted, "skipped": dict(self.skipped), "errors": self.errors}


def _parse_date(value: str) -> datetime:
    # BaseSpace: 2023-01-13T23:56:28.0000000Z (7 fractional digits; Python takes 6).
    head, _, frac = value.rstrip("Z").partition(".")
    return datetime.fromisoformat(f"{head}.{(frac or '0')[:6]}").replace(tzinfo=UTC)


class Poller:
    def __init__(
        self,
        bs: BaseSpace,
        s3,
        batch,
        *,
        bucket: str,
        job_queue: str,
        job_definition: str,
        overrides: Overrides,
        job_overrides_path: str = "",
        lookback_days: int = 14,
        dry_run: bool = False,
        read_text: Callable[[SourceFile], str] | None = None,
        now: datetime | None = None,
    ) -> None:
        self.bs, self.s3, self.batch = bs, s3, batch
        self.bucket = bucket
        self.job_queue, self.job_definition = job_queue, job_definition
        self.overrides = overrides
        self.job_overrides_path = job_overrides_path
        self.since = (now or datetime.now(UTC)) - timedelta(days=lookback_days)
        self.dry_run = dry_run
        self.read_text = read_text or self._download_text
        self._projects_by_name: dict[str, list[str]] | None = None
        self.result = Result()

    # --- entry ---------------------------------------------------------------------------

    def poll(self) -> Result:
        for run in self.bs.recent_runs():
            if _parse_date(run["DateCreated"]) < self.since:
                break  # newest first: everything after this is older
            source_id = str(run.get("V1Pre3Id") or run["Id"])
            try:
                self._poll_run(source_id, run)
            # One bad run (API error, undecodable sheet, ...) mustn't stop the rest of the poll.
            except Exception as e:
                self.result.errors += 1
                log.error("run poll failed", extra={"source_id": source_id,
                                                    "error": f"{type(e).__name__}: {redact(e)}"})
        log.info("poll complete", extra=self.result.as_dict())
        return self.result

    # --- per run ---------------------------------------------------------------------------

    def _skip(self, reason: str, **extra) -> None:
        self.result.skipped[reason] += 1
        log.info("skip", extra={"reason": reason, **extra})

    def _poll_run(self, source_id: str, run: dict) -> None:
        try:
            check_run_ready({**run, "Id": source_id})
        except PermanentError as e:
            return self._skip("run_not_ready", source_id=source_id, detail=str(e))

        sheet_file = next(
            (f for f in self.bs.run_root_files(source_id) if f.path == "SampleSheet.csv"), None
        )
        if sheet_file is None:
            return self._skip("no_samplesheet", source_id=source_id)
        sheet = parse_samplesheet(self.read_text(sheet_file))

        run_id = self.overrides.run_by_basespace_run.get(source_id) or sheet.run_name or ""
        if not RUN_ID_RE.match(run_id):
            return self._skip("not_lims_run", source_id=source_id, run_name=sheet.run_name)

        self._consider(Job(run_id, "run", source_id))
        for project_id, expected in self._projects_for(run_id, sheet):
            self._poll_project(run_id, project_id, expected)

    def _projects_for(self, run_id: str, sheet: SampleSheet) -> list[tuple[str, set[str]]]:
        """(project ID, FASTQ sample names that must be in it)."""
        pinned = [p for p, r in self.overrides.run_by_basespace_project.items() if r == run_id]
        if pinned:
            # Trial data: the override's sample names are the FASTQ names in the project.
            expected = set(self.overrides.biosamples) or set(sheet.samples)
            return [(p, expected) for p in pinned]
        by_project: dict[str, set[str]] = {}
        for sample, project in sheet.projects.items():
            by_project.setdefault(project, set()).add(sample)
        out = []
        for name, samples in by_project.items():
            ids = self._project_ids(name)
            if not ids:
                self._skip("project_not_found", run_id=run_id, project=name)
            elif len(ids) > 1:
                self._skip("project_name_ambiguous", run_id=run_id, project=name, ids=ids)
            else:
                out.append((ids[0], samples))
        return out

    def _project_ids(self, name: str) -> list[str]:
        if self._projects_by_name is None:
            index: dict[str, list[str]] = {}
            for p in self.bs.projects():
                index.setdefault(p["Name"], []).append(str(p["Id"]))
            self._projects_by_name = index  # only once the whole listing succeeded
        return self._projects_by_name.get(name, [])

    def _poll_project(self, run_id: str, project_id: str, expected: set[str]) -> None:
        job = Job(run_id, "project", project_id)
        if self._manifest_exists(job):  # don't list datasets of finished projects
            return self._skip("complete", job=job.name)
        datasets = list(self.bs.project_datasets(project_id))
        try:
            for ds in datasets:
                check_dataset_ready(ds)
        except PermanentError as e:
            return self._skip("project_not_ready", job=job.name, detail=str(e))
        # Every expected sample needs a FASTQ in a Completed dataset; counting datasets isn't
        # enough (report datasets would stand in for missing samples).
        found = {
            fastq_sample_name(posixpath.basename(f.path))
            for ds in datasets
            for f in self.bs.dataset_files(ds["Id"])
        }
        missing = sorted(expected - found)
        if missing:
            return self._skip("project_incomplete", job=job.name, missing=len(missing),
                              e_g=missing[:3])
        self._consider(job)

    # --- submit ----------------------------------------------------------------------------

    def _manifest_exists(self, job: Job) -> bool:
        key = manifest_key(unit_prefix(job.run_id, job.unit, job.source_id))
        try:
            self.s3.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as e:
            if e.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                return False
            raise

    def _existing_job_status(self, name: str) -> str | None:
        """Status of a job with this exact name, in any state. With a JOB_NAME filter, ListJobs
        ignores jobStatus and returns every state (case-insensitive match)."""
        pages = self.batch.get_paginator("list_jobs").paginate(
            jobQueue=self.job_queue, filters=[{"name": "JOB_NAME", "values": [name]}]
        )
        for page in pages:
            for j in page["jobSummaryList"]:
                if j["jobName"].lower() == name.lower():
                    return j["status"]
        return None

    def _consider(self, job: Job) -> None:
        if job.unit == "run" and self._manifest_exists(job):
            return self._skip("complete", job=job.name)
        if self.dry_run:
            self.result.submitted.append(job.name)
            log.info("would submit (dry run)", extra={"job": job.name})
            return None
        status = self._existing_job_status(job.name)
        if status is not None:
            return self._skip("job_exists", job=job.name, status=status)
        self.batch.submit_job(
            jobName=job.name,
            jobQueue=self.job_queue,
            jobDefinition=self.job_definition,
            parameters={
                "unit": job.unit,
                "source_id": job.source_id,
                "run_id": job.run_id,
                "include_bcl": "false",
                "overrides": self.job_overrides_path,
            },
        )
        self.result.submitted.append(job.name)
        log.info("submitted", extra={"job": job.name})
        return None

    # --- io --------------------------------------------------------------------------------

    def _download_text(self, f: SourceFile) -> str:
        # Presigned S3 URL: no token is sent.
        r = requests.get(self.bs.content_url(f, refresh=True), timeout=60)
        r.raise_for_status()
        return r.content.decode("utf-8-sig")


def handler(event, context) -> dict:
    """Lambda entry point."""
    setup_logging()
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    cfg = Config(
        region_name=region,
        retries={"mode": "standard", "max_attempts": 5},
        s3={"addressing_style": "path"} if os.environ.get("AWS_ENDPOINT_URL") else {},
    )
    secrets = boto3.client("secretsmanager", config=cfg)
    token = secrets.get_secret_value(SecretId=os.environ["BASESPACE_SECRET_ID"])["SecretString"]
    overrides_path = os.environ.get("OVERRIDES", "")
    poller = Poller(
        BaseSpace(
            os.environ.get("BASESPACE_API_SERVER", "https://api.basespace.illumina.com"),
            token.strip(),
        ),
        boto3.client("s3", config=cfg),
        boto3.client("batch", config=cfg),
        bucket=os.environ["NGS_RAW_BUCKET"],
        job_queue=os.environ["JOB_QUEUE"],
        job_definition=os.environ["JOB_DEFINITION"],
        overrides=Overrides.load(overrides_path),
        job_overrides_path=f"/app/{overrides_path}" if overrides_path else "",
        lookback_days=int(os.environ.get("LOOKBACK_DAYS", "14")),
        dry_run=os.environ.get("DRY_RUN", "").lower() == "true",
    )
    return poller.poll().as_dict()
