from datetime import UTC, datetime

import pytest
from botocore.exceptions import ClientError

from ngs_transfer_basespace.basespace import SourceFile
from ngs_transfer_basespace.ids import Overrides
from ngs_transfer_basespace.plan import parse_samplesheet
from ngs_transfer_basespace.poller import Poller

NOW = datetime(2026, 12, 9, tzinfo=UTC)


def sheet(run_name="NGSR001", samples=("BSMP001", "BSMP002"), project="NGSR001"):
    rows = "\n".join(f"{s},ACGT,TTTT" for s in samples)
    cloud = "\n".join(f"{s},{project}," for s in samples)
    return (f"[Header],,\nFileFormatVersion,2,\nRunName,{run_name},\n,,\n"
            f"[BCLConvert_Data],,\nSample_ID,Index,Index2\n{rows}\n,,\n"
            f"[Cloud_Data],,\nSample_ID,ProjectName,\n{cloud}\n")


class FakeBS:
    def __init__(self, runs, sheets, projects, datasets):
        self.runs, self.sheets, self._projects, self.datasets = runs, sheets, projects, datasets
        self.dataset_calls = 0

    def recent_runs(self):
        return iter(self.runs)

    def run_root_files(self, run_id):
        if run_id in self.sheets:
            yield SourceFile(f"ss-{run_id}", "SampleSheet.csv", 1, None, None)
        yield SourceFile(f"ri-{run_id}", "RunInfo.xml", 1, None, None)

    def projects(self):
        return iter(self._projects)

    def project_datasets(self, pid):
        self.dataset_calls += 1
        return iter(self.datasets.get(pid, []))

    def dataset_files(self, ds_id):
        for d in self.datasets_flat():
            if d["Id"] == ds_id:
                return iter(SourceFile(f"{ds_id}-{n}", n, 1, None, None) for n in d["files"])
        return iter([])

    def datasets_flat(self):
        return [d for ds_list in self.datasets.values() for d in ds_list]


def run(rid, created="2026-12-08T10:00:00.0000000Z", status="Complete",
        uploaded="2026-12-08T12:00:00.0000000Z"):
    return {"Id": f"r.{rid}", "V1Pre3Id": rid, "DateCreated": created, "Status": status,
            "DateUploadCompleted": uploaded, "IsArchived": False}


def ds(samples=("BSMP001", "BSMP002"), status="Completed", extra=()):
    """One FASTQ dataset per sample, plus non-FASTQ datasets named in `extra`."""
    out = [{"Id": f"ds.{s}", "Name": f"{s}_L1", "UploadStatus": status,
            "files": [f"{s}_S1_L001_R1_001.fastq.gz", f"{s}_S1_L001_R2_001.fastq.gz"]}
           for s in samples]
    out += [{"Id": f"ds.{e}", "Name": e, "UploadStatus": status,
             "files": ["Reports/fastq_list.csv"]} for e in extra]
    return out


class FakeS3:
    def __init__(self, keys=()):
        self.keys = set(keys)

    def head_object(self, Bucket, Key):
        if Key in self.keys:
            return {}
        raise ClientError({"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                          "HeadObject")


class FakeBatch:
    """ListJobs with a JOB_NAME filter: every status, case-insensitive (AWS API reference)."""

    def __init__(self, existing=()):
        self.existing = list(existing)
        self.submitted = []

    def get_paginator(self, name):
        batch = self

        class P:
            def paginate(self, jobQueue, filters):
                (f,) = filters
                assert f["name"] == "JOB_NAME"
                want = f["values"][0].lower()
                yield {"jobSummaryList": [{"jobName": n, "status": s} for n, s in batch.existing
                                          if n.lower() == want]}
        return P()

    def submit_job(self, **kw):
        self.submitted.append(kw)


def make(bs, s3=None, batch=None, overrides=None, dry_run=False):
    return Poller(bs, s3 or FakeS3(), batch or FakeBatch(), bucket="b", job_queue="q",
                  job_definition="jd", overrides=overrides or Overrides(), dry_run=dry_run,
                  read_text=lambda f: bs.sheets[f.id.removeprefix("ss-")], now=NOW)


def standard_bs(**kw):
    defaults = dict(runs=[run("100")], sheets={"100": sheet()},
                    projects=[{"Id": "900", "Name": "NGSR001"}], datasets={"900": ds()})
    defaults.update(kw)
    return FakeBS(**defaults)


def test_parse_samplesheet_projects():
    s = parse_samplesheet(sheet())
    assert s.run_name == "NGSR001"
    assert s.samples == ["BSMP001", "BSMP002"]
    assert s.projects == {"BSMP001": "NGSR001", "BSMP002": "NGSR001"}


def test_ready_run_and_project_are_submitted():
    batch = FakeBatch()
    r = make(standard_bs(), batch=batch).poll()
    assert r.submitted == ["NGSR001-bs-run-100", "NGSR001-bs-project-900"]
    assert batch.submitted[0]["parameters"] == {
        "unit": "run", "source_id": "100", "run_id": "NGSR001", "include_bcl": "false",
        "overrides": ""}
    assert batch.submitted[1]["jobDefinition"] == "jd"


@pytest.mark.parametrize("kw,reason", [
    (dict(status="Uploading"), "run_not_ready"),
    (dict(uploaded="0001-01-01T00:00:00.0000000Z"), "run_not_ready"),
])
def test_run_not_ready(kw, reason):
    r = make(standard_bs(runs=[run("100", **kw)])).poll()
    assert r.submitted == [] and r.skipped[reason] == 1


def test_non_lims_run_skipped():
    r = make(standard_bs(sheets={"100": sheet(run_name="NEB_trial")})).poll()
    assert r.submitted == [] and r.skipped["not_lims_run"] == 1


def test_missing_samplesheet_skipped():
    r = make(standard_bs(sheets={})).poll()
    assert r.skipped["no_samplesheet"] == 1


def test_project_waits_for_all_samples_and_completed_datasets():
    r = make(standard_bs(datasets={"900": ds(["BSMP001"])})).poll()
    assert r.submitted == ["NGSR001-bs-run-100"] and r.skipped["project_incomplete"] == 1
    r = make(standard_bs(datasets={"900": ds(status="Pending")})).poll()
    assert r.skipped["project_not_ready"] == 1


def test_report_dataset_does_not_stand_in_for_a_missing_sample():
    # Codex P1: 2 datasets for 2 samples, but one is a report; BSMP002 isn't there yet.
    r = make(standard_bs(datasets={"900": ds(["BSMP001"], extra=["Fastq Report"])})).poll()
    assert r.submitted == ["NGSR001-bs-run-100"] and r.skipped["project_incomplete"] == 1


def test_project_not_found_or_ambiguous():
    r = make(standard_bs(projects=[])).poll()
    assert r.skipped["project_not_found"] == 1
    r = make(standard_bs(projects=[{"Id": "1", "Name": "NGSR001"},
                                   {"Id": "2", "Name": "NGSR001"}])).poll()
    assert r.skipped["project_name_ambiguous"] == 1


def test_completed_units_skip_without_listing_datasets():
    bs = standard_bs()
    s3 = FakeS3({"NGSR001/bs-run-100/_transfer/manifest.json",
                 "NGSR001/bs-project-900/_transfer/manifest.json"})
    r = make(bs, s3=s3).poll()
    assert r.submitted == [] and r.skipped["complete"] == 2
    assert bs.dataset_calls == 0


def test_existing_job_in_any_state_is_not_resubmitted():
    batch = FakeBatch(existing=[("ngsr001-bs-run-100", "RUNNABLE"),  # case-insensitive
                                ("NGSR001-bs-project-900", "FAILED")])
    r = make(standard_bs(), batch=batch).poll()
    assert r.submitted == [] and r.skipped["job_exists"] == 2 and batch.submitted == []


def test_dry_run_calls_no_batch_api():
    class NoBatch:
        def __getattr__(self, name):
            raise AssertionError(f"batch.{name} called in dry run")

    r = make(standard_bs(), batch=NoBatch(), dry_run=True).poll()
    assert r.submitted == ["NGSR001-bs-run-100", "NGSR001-bs-project-900"]


def test_lookback_stops_at_older_runs():
    bs = standard_bs(runs=[run("100"), run("50", created="2026-10-01T00:00:00.0000000Z"),
                           run("60")])  # 60 is never reached: list is newest-first
    r = make(bs).poll()
    assert r.submitted == ["NGSR001-bs-run-100", "NGSR001-bs-project-900"]


def test_overrides_supply_run_and_project_ids():
    o = Overrides(run_by_basespace_run={"100": "NGSR001"},
                  run_by_basespace_project={"378853479": "NGSR001"})
    bs = standard_bs(sheets={"100": sheet(run_name="NEB_trial", project="whatever")},
                     projects=[], datasets={"378853479": ds()})
    r = make(bs, overrides=o).poll()
    assert r.submitted == ["NGSR001-bs-run-100", "NGSR001-bs-project-378853479"]


def test_one_bad_run_does_not_stop_the_poll():
    from ngs_transfer_basespace.errors import TransientError

    bs = standard_bs(runs=[run("1"), run("100")])
    orig = bs.run_root_files

    def flaky(rid):
        if rid == "1":
            raise TransientError("boom")
        return orig(rid)

    bs.run_root_files = flaky
    r = make(bs).poll()
    assert r.errors == 1 and "NGSR001-bs-run-100" in r.submitted


def test_undecodable_samplesheet_only_fails_that_run():
    bs = standard_bs(runs=[run("1"), run("100")], sheets={"1": "x", "100": sheet()})
    poller = make(bs)

    def read_text(f):
        if f.id == "ss-1":
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
        return bs.sheets["100"]

    poller.read_text = read_text
    r = poller.poll()
    assert r.errors == 1 and "NGSR001-bs-run-100" in r.submitted


def test_errors_are_logged_without_presigned_queries(caplog):
    import requests

    bs = standard_bs()
    poller = make(bs)

    def read_text(f):
        raise requests.ConnectionError(
            "Max retries exceeded with url: /SampleSheet.csv?X-Amz-Signature=secret")

    poller.read_text = read_text
    poller.poll()
    # Check the structured field itself (caplog.text renders it only under the JSON formatter).
    (rec,) = [r for r in caplog.records if r.getMessage() == "run poll failed"]
    assert "X-Amz-Signature" not in rec.error and "?<redacted>" in rec.error


def test_failed_project_listing_is_not_cached():
    calls = {"n": 0}
    bs = standard_bs(runs=[run("1"), run("100")], sheets={"1": sheet(), "100": sheet()})
    real = bs.projects

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            yield {"Id": "900", "Name": "NGSR001"}
            raise RuntimeError("page 2 failed")
        yield from real()

    bs.projects = flaky
    r = make(bs).poll()
    # The second run re-lists instead of using a partial index.
    assert r.errors == 1 and calls["n"] == 2
